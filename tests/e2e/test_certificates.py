# Copyright 2022 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import pathlib
import subprocess
import textwrap

import pytest

from tests.e2e import run_app, run_cmd


def _generate_self_signed_cert(
    cert_path: pathlib.Path, key_path: pathlib.Path, common_name: str
) -> None:
    cnf_path = cert_path.with_suffix(".cnf")
    cnf_path.write_text(textwrap.dedent(f"""\
            [req]
            distinguished_name = req_dn
            x509_extensions = v3_ca
            prompt = no

            [req_dn]
            CN = {common_name}

            [v3_ca]
            subjectKeyIdentifier = hash
            authorityKeyIdentifier = keyid:always,issuer
            basicConstraints = critical,CA:TRUE
            keyUsage = critical,digitalSignature,keyEncipherment,keyCertSign,cRLSign
            subjectAltName = DNS:localhost,IP:127.0.0.1
            """))
    try:
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key_path),
                "-out",
                str(cert_path),
                "-days",
                "1",
                "-config",
                str(cnf_path),
                "-extensions",
                "v3_ca",
            ],
            check=True,
            capture_output=True,
        )
    finally:
        cnf_path.unlink(missing_ok=True)
    key_path.chmod(0o644)
    cert_path.chmod(0o644)


@pytest.mark.e2e
def test_custom_ca_certificates(
    composer_image_version, valid_project_id, env_name
):
    work_dir = pathlib.Path.cwd()

    run_app(
        f"create --from-image-version {composer_image_version} "
        f"--project {valid_project_id} "
        f"{env_name}"
    )

    env_dir = work_dir / "composer" / env_name
    certs_dir = env_dir / "certificates"
    certs_dir.mkdir()
    data_dir = env_dir / "data"

    # Generate three certificates (.crt, .pem, .cer)
    cert_crt = certs_dir / "corp_crt.crt"
    cert_pem = certs_dir / "corp_pem.pem"
    cert_cer = certs_dir / "corp_cer.cer"
    key_path = data_dir / "server_key.pem"

    _generate_self_signed_cert(cert_crt, key_path, "localhost")
    _generate_self_signed_cert(cert_pem, data_dir / "pem_key.pem", "pem.local")
    _generate_self_signed_cert(cert_cer, data_dir / "cer_key.pem", "cer.local")

    # Introduce Windows CRLF line endings in corp_crt.crt to verify dos2unix on start
    cert_crt_bytes = cert_crt.read_bytes().replace(b"\n", b"\r\n")
    cert_crt.write_bytes(cert_crt_bytes)
    assert b"\r\n" in cert_crt.read_bytes()

    # Keep a copy of corp_crt.crt in data_dir for the test HTTPS server inside container
    (data_dir / "server_cert.pem").write_bytes(
        cert_crt_bytes.replace(b"\r\n", b"\n")
    )

    # Sanity-check scripts to ensure `docker exec` propagates both Python
    # assertion failures and failing child subprocesses.
    (data_dir / "fail_assert.py").write_text(
        "assert False, 'expected assertion failure'\n"
    )
    (data_dir / "fail_subprocess.py").write_text(
        "import subprocess\nsubprocess.run(['false'], check=True)\n"
    )

    verify_script = data_dir / "verify_certs.py"
    verify_script.write_text(textwrap.dedent("""\
            import asyncio
            import http.server
            import os
            import pathlib
            import ssl
            import subprocess
            import threading

            import aiohttp
            import certifi
            import google.auth.transport.requests
            import google.auth.transport.urllib3
            import httpx
            import requests
            import urllib3


            def run_subprocess_step(step_name: str, cmd: list[str], env=None) -> None:
                print(f"Running step: {step_name}", flush=True)
                res = subprocess.run(cmd, env=env, capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError(
                        f"Step '{step_name}' failed with exit code {res.returncode}\\n"
                        f"STDOUT:\\n{res.stdout}\\nSTDERR:\\n{res.stderr}"
                    )


            def main():
                # 1. Verify .crt, .pem, and .cer were normalized to .crt in /usr/local/share/ca-certificates/
                print("Running step: check /usr/local/share/ca-certificates", flush=True)
                ca_dir = pathlib.Path("/usr/local/share/ca-certificates")
                expected_names = ("corp_crt.crt", "corp_pem.pem.crt", "corp_cer.cer.crt")
                for expected_name in expected_names:
                    installed_cert = ca_dir / expected_name
                    assert installed_cert.is_file(), f"Missing {installed_cert}"

                # 2. Verify system CA bundle, certifi bundle, and CA bundle env vars
                print("Running step: check system CA bundle and certifi bundle", flush=True)
                system_bundle_path = "/etc/ssl/certs/ca-certificates.crt"
                for env_var in (
                    "REQUESTS_CA_BUNDLE",
                    "SSL_CERT_FILE",
                    "CURL_CA_BUNDLE",
                    "PIP_CERT",
                    "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE",
                    "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
                ):
                    assert os.environ.get(env_var) == system_bundle_path, (
                        f"Expected {env_var}={system_bundle_path}, got {os.environ.get(env_var)!r}"
                    )
                system_bundle = pathlib.Path(system_bundle_path).read_text()
                certifi_bundle = pathlib.Path(certifi.where()).read_text()
                for expected_name in expected_names:
                    cert_text = (ca_dir / expected_name).read_text().strip()
                    assert cert_text in system_bundle, f"{expected_name} not in system CA bundle"
                    assert cert_text in certifi_bundle, f"{expected_name} not in certifi bundle"

                # 3. Start local HTTPS server using the custom CA certificate
                requested_paths: list[str] = []
                lock = threading.Lock()

                class Handler(http.server.BaseHTTPRequestHandler):
                    def do_GET(self):
                        with lock:
                            requested_paths.append(self.path)
                        if self.path == "/simple/dummy-cert-pkg/":
                            self.send_response(200)
                            self.send_header("Content-Type", "text/html")
                            self.end_headers()
                            self.wfile.write(
                                b"<html><body>"
                                b'<a href="dummy_cert_pkg-0.1.0-py3-none-any.whl">'
                                b"dummy_cert_pkg-0.1.0-py3-none-any.whl</a>"
                                b"</body></html>"
                            )
                        elif self.path.startswith("/storage/"):
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json")
                            self.end_headers()
                            self.wfile.write(b'{"items": []}')
                        else:
                            self.send_response(200)
                            self.send_header("Content-Type", "text/html")
                            self.end_headers()
                            self.wfile.write(b"<html><body>ok</body></html>")

                    def log_message(self, format, *args):
                        pass

                server = http.server.HTTPServer(("localhost", 8443), Handler)
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(
                    certfile="/home/airflow/gcs/data/server_cert.pem",
                    keyfile="/home/airflow/gcs/data/server_key.pem",
                )
                server.socket = ctx.wrap_socket(server.socket, server_side=True)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()

                url = "https://localhost:8443"

                # 4. Verify requests
                print("Running step: verify requests", flush=True)
                r = requests.get(f"{url}/check-requests")
                assert r.status_code == 200

                # 5. Verify urllib3
                print("Running step: verify urllib3", flush=True)
                http_pool = urllib3.PoolManager()
                r = http_pool.request("GET", f"{url}/check-urllib3")
                assert r.status == 200

                # 6. Verify httpx
                print("Running step: verify httpx", flush=True)
                r = httpx.get(f"{url}/check-httpx")
                assert r.status_code == 200

                # 7. Verify aiohttp
                print("Running step: verify aiohttp", flush=True)

                async def check_aiohttp():
                    async with aiohttp.ClientSession() as session:
                        async with session.get(f"{url}/check-aiohttp") as resp:
                            assert resp.status == 200

                asyncio.run(check_aiohttp())

                # 8. Verify google-auth (requests and urllib3 transports)
                print("Running step: verify google-auth", flush=True)
                req_transport = google.auth.transport.requests.Request()
                resp = req_transport(url=f"{url}/check-google-auth-requests", method="GET")
                assert resp.status == 200

                u3_transport = google.auth.transport.urllib3.Request(http_pool)
                resp = u3_transport(url=f"{url}/check-google-auth-urllib3", method="GET")
                assert resp.status == 200

                # 9. Verify pip3 index versions against the HTTPS server
                run_subprocess_step(
                    "verify pip3 index versions",
                    [
                        "pip3",
                        "index",
                        "versions",
                        "dummy-cert-pkg",
                        "--index-url",
                        f"{url}/simple/",
                    ],
                )

                # 10. Verify gcloud CLI against the HTTPS server
                run_subprocess_step(
                    "verify gcloud storage ls",
                    [
                        "gcloud",
                        "storage",
                        "ls",
                        "gs://test-bucket",
                        "--project=test-proj",
                    ],
                    env={
                        **os.environ,
                        "CLOUDSDK_AUTH_DISABLE_CREDENTIALS": "True",
                        "CLOUDSDK_API_ENDPOINT_OVERRIDES_STORAGE": f"{url}/",
                    },
                )

                server.shutdown()

                # 11. Verify that the HTTPS server actually received every expected request
                print("Running step: verify recorded HTTPS server requests", flush=True)
                expected_paths = (
                    "/check-requests",
                    "/check-urllib3",
                    "/check-httpx",
                    "/check-aiohttp",
                    "/check-google-auth-requests",
                    "/check-google-auth-urllib3",
                    "/simple/dummy-cert-pkg/",
                )
                for expected_path in expected_paths:
                    assert expected_path in requested_paths, (
                        f"Expected HTTPS request to {expected_path}, got: {requested_paths}"
                    )
                assert any(p.startswith("/storage/") for p in requested_paths), (
                    f"Expected gcloud storage HTTPS request, got: {requested_paths}"
                )
                print("ALL_CERT_CHECKS_PASSED", flush=True)


            if __name__ == "__main__":
                main()
            """))

    run_app(f"start {env_name}")

    # Verify CRLF line endings were converted to LF on host during start
    assert b"\r\n" not in cert_crt.read_bytes()

    # Verify container startup logs confirm installation of all 3 certificates
    logs_result = run_cmd(f"docker logs composer-local-dev-{env_name}")
    combined_logs = logs_result.stdout + logs_result.stderr
    for expected_log in (
        "Installing certificate: corp_crt.crt -> /usr/local/share/ca-certificates/corp_crt.crt",
        "Installing certificate: corp_pem.pem -> /usr/local/share/ca-certificates/corp_pem.pem.crt",
        "Installing certificate: corp_cer.cer -> /usr/local/share/ca-certificates/corp_cer.cer.crt",
    ):
        assert (
            expected_log in combined_logs
        ), f"Missing expected certificate log line: {expected_log}"

    # Verify that `docker exec` surfaces both direct Python assertion failures
    # and failing child subprocesses rather than swallowing them.
    fail_assert_result = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} "
        "python3 /home/airflow/gcs/data/fail_assert.py"
    )
    assert fail_assert_result.returncode != 0
    assert "expected assertion failure" in fail_assert_result.stderr

    fail_subproc_result = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} "
        "python3 /home/airflow/gcs/data/fail_subprocess.py"
    )
    assert fail_subproc_result.returncode != 0
    assert "CalledProcessError" in fail_subproc_result.stderr

    exec_result = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} "
        "python3 /home/airflow/gcs/data/verify_certs.py"
    )
    assert exec_result.returncode == 0, (
        "In-container certificate verification failed "
        f"(exit code {exec_result.returncode}).\n"
        f"--- STDOUT ---\n{exec_result.stdout}\n"
        f"--- STDERR ---\n{exec_result.stderr}"
    )
    assert "ALL_CERT_CHECKS_PASSED" in exec_result.stdout

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
