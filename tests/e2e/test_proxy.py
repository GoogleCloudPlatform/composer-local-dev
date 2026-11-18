# Copyright 2026 Google LLC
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

"""End-to-end test for running composer-dev behind a TLS-inspecting proxy.

Components and flow:
1. Starts a mitmproxy container on the host network with a custom addon that
   logs all proxied HTTP/HTTPS/CONNECT flows to a JSONL file and returns
   synthetic 200 responses for the dummy host ``proxy-verify.internal``.
2. Builds a host CA bundle combining ``certifi`` public roots with mitmproxy's
   generated CA, and runs host ``composer-dev`` CLI commands (``list-available-
   versions``, ``create``, ``start``, ``run-airflow-cmd``, ``stop``, ``remove``)
   with only uppercase ``HTTP_PROXY``/``HTTPS_PROXY`` and ``SSL_CERT_FILE`` set.
3. Installs mitmproxy's CA in the environment's ``certificates/`` directory,
   configures container proxy variables in ``variables.env``, and starts an
   Airflow 3 environment (exercising ``pip install`` from PyPI through proxy).
4. Triggers a DAG (``proxy_dag``) that performs HTTPS calls via ``requests``,
   ``httpx``, ``urllib3``, ``curl``, and ``gcloud storage`` through mitmproxy
   and verifies internal Airflow/DB endpoints bypass the proxy.
5. Inspects mitmproxy's flow log to assert that host gRPC, PyPI, and DAG
   traffic went through the proxy while local/DB traffic did not leak.
"""

import base64
import contextlib
import json
import os
import pathlib
import socket
import subprocess
import sys
import textwrap
import time
from typing import Dict, Iterator, List, Tuple

import certifi
import pytest

from tests.e2e import run_cmd

MITMPROXY_IMAGE = "mitmproxy/mitmproxy:11"

MITMPROXY_ADDON = """\
import json
import pathlib
from mitmproxy import http

LOG_FILE = pathlib.Path("/tmp/proxied_requests.jsonl")


def request(flow: http.HTTPFlow) -> None:
    if flow.request.pretty_host == "proxy-verify.internal":
        if flow.request.path.startswith("/storage/"):
            flow.response = http.Response.make(
                200,
                b'{"items": []}',
                {"Content-Type": "application/json"},
            )
        else:
            flow.response = http.Response.make(
                200,
                b"proxied-ok",
                {"Content-Type": "text/plain"},
            )


def _log_flow(flow: http.HTTPFlow, status_code=None) -> None:
    record = {
        "method": flow.request.method,
        "scheme": flow.request.scheme,
        "host": flow.request.pretty_host,
        "path": flow.request.path,
        "status_code": status_code,
    }
    with LOG_FILE.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record) + "\\n")


def http_connect(flow: http.HTTPFlow) -> None:
    _log_flow(flow)


def response(flow: http.HTTPFlow) -> None:
    _log_flow(flow, flow.response.status_code)


def error(flow: http.HTTPFlow) -> None:
    _log_flow(flow)
"""


def _candidate_proxy_hosts() -> List[str]:
    """Return candidate host IPs to reach a port bound on the Docker host."""
    candidates = ["127.0.0.1"]
    route_file = pathlib.Path("/proc/net/route")
    if route_file.is_file():
        for line in route_file.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.strip().split()
            if len(fields) >= 3 and fields[1] == "00000000":
                gw_ip = socket.inet_ntoa(
                    int(fields[2], 16).to_bytes(4, "little")
                )
                if gw_ip not in candidates:
                    candidates.append(gw_ip)

    bridge_gw = subprocess.run(
        [
            "docker",
            "network",
            "inspect",
            "bridge",
            "-f",
            '{{range .IPAM.Config}}{{.Gateway}}{{"\\n"}}{{end}}',
        ],
        capture_output=True,
        text=True,
    )
    for line in bridge_gw.stdout.splitlines():
        gw = line.strip()
        if gw and gw not in candidates:
            candidates.append(gw)
    return candidates


def _find_free_port() -> int:
    """Return an unused TCP port on the host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("0.0.0.0", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def _running_mitmproxy(
    container_name: str, work_dir: pathlib.Path
) -> Iterator[Tuple[str, str, pathlib.Path]]:
    """Start mitmproxy and yield (host_proxy_url, container_proxy_url, ca_cert_path)."""
    addon_b64 = base64.b64encode(MITMPROXY_ADDON.encode("utf-8")).decode(
        "ascii"
    )
    use_host_network = sys.platform == "linux"
    listen_port = _find_free_port() if use_host_network else 8080
    network_args = (
        ["--network", "host"] if use_host_network else ["-p", "0:8080"]
    )
    start_cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        container_name,
        "-e",
        "PYTHONUNBUFFERED=1",
        *network_args,
        "--entrypoint",
        "sh",
        MITMPROXY_IMAGE,
        "-c",
        (
            f"echo '{addon_b64}' | base64 -d > /tmp/addon.py && "
            f"exec mitmdump --listen-port {listen_port} "
            "--set flow_detail=0 --set confdir=/tmp/mitmconf "
            "--set connection_strategy=lazy -s /tmp/addon.py"
        ),
    ]
    subprocess.run(start_cmd, check=True, capture_output=True, text=True)
    try:
        if use_host_network:
            host_port = listen_port
        else:
            port_res = subprocess.run(
                ["docker", "port", container_name, "8080/tcp"],
                check=True,
                capture_output=True,
                text=True,
            )
            host_port = int(
                port_res.stdout.strip().splitlines()[0].rsplit(":", 1)[1]
            )

        # Wait for mitmdump to generate its root CA certificate first
        ca_cert_text = ""
        for _ in range(60):
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    container_name,
                    "cat",
                    "/tmp/mitmconf/mitmproxy-ca-cert.pem",
                ],
                capture_output=True,
                text=True,
            )
            if (
                "BEGIN CERTIFICATE" in probe.stdout
                and "END CERTIFICATE" in probe.stdout
            ):
                ca_cert_text = probe.stdout
                break
            if probe.returncode != 0 and "is not running" in probe.stderr:
                break
            time.sleep(0.5)
        if not ca_cert_text:
            logs = run_cmd(f"docker logs {container_name}")
            raise RuntimeError(
                "Failed to read mitmproxy CA certificate:\n"
                f"{logs.stdout}\n{logs.stderr}"
            )

        # Probe candidate host IPs (127.0.0.1 locally; host gateway IP in
        # Kokoro RBE sibling containers) until mitmdump accepts TCP connections.
        candidates = _candidate_proxy_hosts()
        reachable_host = None
        for _ in range(40):
            for candidate in candidates:
                try:
                    with socket.create_connection(
                        (candidate, host_port), timeout=0.5
                    ):
                        reachable_host = candidate
                        break
                except OSError:
                    continue
            if reachable_host is not None:
                break
            time.sleep(0.5)

        if reachable_host is None:
            logs = run_cmd(f"docker logs {container_name}")
            raise RuntimeError(
                f"mitmproxy not reachable on {candidates}:{host_port}:\n"
                f"{logs.stdout}\n{logs.stderr}"
            )

        ca_cert_path = work_dir / "mitmproxy-ca-cert.pem"
        ca_cert_path.write_text(ca_cert_text, encoding="utf-8")
        yield (
            f"http://{reachable_host}:{host_port}",
            f"http://host.docker.internal:{host_port}",
            ca_cert_path,
        )
    finally:
        run_cmd(f"docker rm -f {container_name}")


def _read_proxied_flows(container_name: str) -> List[Dict]:
    res = subprocess.run(
        [
            "docker",
            "exec",
            container_name,
            "sh",
            "-c",
            "cat /tmp/proxied_requests.jsonl 2>/dev/null || true",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return [
        json.loads(line) for line in res.stdout.splitlines() if line.strip()
    ]


def _run_cli_via_proxy(
    args: List[str],
    proxy_url: str,
    host_ca_bundle: pathlib.Path,
    check: bool = True,
) -> subprocess.CompletedProcess:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "NO_PROXY",
            "no_proxy",
            "REQUESTS_CA_BUNDLE",
            "SSL_CERT_FILE",
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
            "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE",
        )
    }
    # Intentionally set only uppercase HTTP_PROXY/HTTPS_PROXY and SSL_CERT_FILE
    # to verify that the CLI propagates lowercase proxy vars, NO_PROXY, and
    # gRPC/requests CA bundle variables automatically.
    env["HTTP_PROXY"] = proxy_url
    env["HTTPS_PROXY"] = proxy_url
    env["SSL_CERT_FILE"] = str(host_ca_bundle)

    cmd = [sys.executable, "-m", "composer_local_dev", *args]
    print(f"Running host CLI via proxy: {' '.join(cmd)}")
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise AssertionError(
            f"CLI command {args} failed with exit code {res.returncode}\n"
            f"--- STDOUT ---\n{res.stdout}\n"
            f"--- STDERR ---\n{res.stderr}"
        )
    return res


@pytest.mark.e2e
def test_corporate_inspection_proxy(
    composer_image_version_airflow_3, valid_project_id, env_name
):
    work_dir = pathlib.Path.cwd()
    proxy_container_name = f"mitmproxy-{env_name}"
    dags_dir = work_dir / "dags"
    dags_dir.mkdir()

    with _running_mitmproxy(proxy_container_name, work_dir) as (
        host_proxy_url,
        container_proxy_url,
        mitm_ca_cert,
    ):

        # Combine standard root CAs with mitmproxy CA for host CLI calls.
        host_ca_bundle = work_dir / "host-ca-bundle.pem"
        host_ca_bundle.write_text(
            pathlib.Path(certifi.where()).read_text(encoding="utf-8")
            + "\n"
            + mitm_ca_cert.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        # 1. Verify host CLI call (`list-available-versions`) routes through proxy.
        # Presubmit CI uses a placeholder project without Composer API access,
        # which still exercises OAuth2 + gRPC TLS inspection to
        # composer.googleapis.com before returning 403 Permission denied.
        versions_res = _run_cli_via_proxy(
            ["list-available-versions", "--project", valid_project_id],
            host_proxy_url,
            host_ca_bundle,
            check=False,
        )
        if versions_res.returncode == 0:
            assert "composer-" in versions_res.stdout
        else:
            assert (
                "Permission denied on resource project" in versions_res.stdout
                and "composer.googleapis.com" in versions_res.stdout
            ), (
                "Expected Composer API response via proxy, got:\n"
                f"--- STDOUT ---\n{versions_res.stdout}\n"
                f"--- STDERR ---\n{versions_res.stderr}"
            )

        # 2. Create Airflow 3 environment via host CLI through proxy
        _run_cli_via_proxy(
            [
                "create",
                "--from-image-version",
                composer_image_version_airflow_3,
                "--project",
                valid_project_id,
                "--dags-path",
                str(dags_dir),
                env_name,
            ],
            host_proxy_url,
            host_ca_bundle,
        )

        env_dir = work_dir / "composer" / env_name

        # 3. Install mitmproxy CA certificate into the environment's certificates dir
        certs_dir = env_dir / "certificates"
        certs_dir.mkdir()
        (certs_dir / "mitmproxy-ca.pem").write_text(
            mitm_ca_cert.read_text(encoding="utf-8"), encoding="utf-8"
        )

        # 4. Configure only HTTP_PROXY and HTTPS_PROXY in variables.env (without
        # NO_PROXY or lowercase vars) to verify automatic container proxy setup.
        (env_dir / "variables.env").write_text(
            f"HTTP_PROXY={container_proxy_url}\n"
            f"HTTPS_PROXY={container_proxy_url}\n",
            encoding="utf-8",
        )

        # 5. Add a lightweight PyPI requirement so container startup `pip3 install`
        # is also verified through the inspection proxy.
        (env_dir / "requirements.txt").write_text(
            "cowsay==5.0\n", encoding="utf-8"
        )

        # 6. Author a verification script and an Airflow 3 DAG (with deferrable
        # sensor + task runner execution) that sends outbound HTTPS traffic.
        data_dir = env_dir / "data"
        (data_dir / "dag_verify_proxy.py").write_text(
            textwrap.dedent("""\
                import os
                import pathlib
                import subprocess
                import tempfile
                import traceback

                import httpx
                import requests
                import urllib3


                def run_step(name: str, cmd: list[str], env=None) -> None:
                    res = subprocess.run(
                        cmd, env=env, capture_output=True, text=True
                    )
                    if res.returncode != 0:
                        raise RuntimeError(
                            f"Step {name} failed ({res.returncode}):\\n"
                            f"STDOUT:\\n{res.stdout}\\nSTDERR:\\n{res.stderr}"
                        )


                def main() -> None:
                    # Verify local Airflow 3 Execution API bypasses the proxy
                    local_resp = requests.get("http://localhost:8081/", timeout=10)
                    assert local_resp.status_code < 500

                    # Verify outbound HTTPS calls are inspected and trusted
                    r_req = requests.get(
                        "https://proxy-verify.internal/dag-requests", timeout=10
                    )
                    assert r_req.status_code == 200
                    assert r_req.text == "proxied-ok"

                    r_httpx = httpx.get(
                        "https://proxy-verify.internal/dag-httpx", timeout=10
                    )
                    assert r_httpx.status_code == 200
                    assert r_httpx.text == "proxied-ok"

                    proxy_mgr = urllib3.ProxyManager(os.environ["HTTPS_PROXY"])
                    r_u3 = proxy_mgr.request(
                        "GET", "https://proxy-verify.internal/dag-urllib3"
                    )
                    assert r_u3.status == 200

                    run_step(
                        "curl",
                        [
                            "curl",
                            "-fsSL",
                            "https://proxy-verify.internal/dag-curl",
                        ],
                    )

                    with tempfile.TemporaryDirectory() as gcloud_cfg:
                        run_step(
                            "gcloud",
                            [
                                "gcloud",
                                "storage",
                                "ls",
                                "gs://proxy-bucket",
                                "--project=test-proj",
                            ],
                            env={
                                **os.environ,
                                "CLOUDSDK_CONFIG": gcloud_cfg,
                                "CLOUDSDK_AUTH_DISABLE_CREDENTIALS": "True",
                                "CLOUDSDK_API_ENDPOINT_OVERRIDES_STORAGE": (
                                    "https://proxy-verify.internal/"
                                ),
                            },
                        )

                    pathlib.Path("/tmp/dag_proxy_result.txt").write_text(
                        "DAG_PROXY_CHECKS_PASSED\\n", encoding="utf-8"
                    )


                if __name__ == "__main__":
                    try:
                        main()
                    except Exception:
                        pathlib.Path("/tmp/dag_proxy_error.txt").write_text(
                            traceback.format_exc(), encoding="utf-8"
                        )
                        raise
                """),
            encoding="utf-8",
        )

        (dags_dir / "proxy_dag.py").write_text(
            textwrap.dedent("""\
                from datetime import datetime, timedelta

                from airflow import DAG
                from airflow.providers.standard.operators.bash import BashOperator
                from airflow.providers.standard.sensors.time_delta import TimeDeltaSensor

                with DAG(
                    dag_id="proxy_dag",
                    schedule=None,
                    start_date=datetime(2021, 1, 1),
                ) as dag:
                    wait_deferrable = TimeDeltaSensor(
                        task_id="wait_deferrable",
                        delta=timedelta(seconds=3),
                        deferrable=True,
                    )
                    verify_proxy = BashOperator(
                        task_id="verify_proxy",
                        bash_command="python3 /home/airflow/gcs/data/dag_verify_proxy.py",
                    )
                    wait_deferrable >> verify_proxy
                """),
            encoding="utf-8",
        )

        # 7. Start the environment via host CLI through proxy
        _run_cli_via_proxy(
            ["start", "--start-timeout", "600", env_name],
            host_proxy_url,
            host_ca_bundle,
        )

        # 8. Wait for `proxy_dag` to be parsed, then unpause and trigger it
        for _ in range(60):
            list_dags = _run_cli_via_proxy(
                ["run-airflow-cmd", env_name, "dags", "list"],
                host_proxy_url,
                host_ca_bundle,
            )
            if "proxy_dag" in list_dags.stdout:
                break
            time.sleep(1)
        else:
            raise AssertionError("proxy_dag was not discovered by Airflow")

        _run_cli_via_proxy(
            ["run-airflow-cmd", env_name, "dags", "unpause", "proxy_dag"],
            host_proxy_url,
            host_ca_bundle,
        )
        _run_cli_via_proxy(
            ["run-airflow-cmd", env_name, "dags", "trigger", "proxy_dag"],
            host_proxy_url,
            host_ca_bundle,
        )

        # Wait for the DAG run to succeed (failing fast if the run fails).
        # Query JSON directly via docker exec to avoid run_as_user.sh xtrace
        # and rich console line wrapping in stdout.
        for _ in range(60):
            runs_res = run_cmd(
                f"docker exec -u airflow composer-local-dev-{env_name} "
                "airflow dags list-runs proxy_dag --output json"
            )
            runs = (
                json.loads(runs_res.stdout)
                if runs_res.returncode == 0 and runs_res.stdout.strip()
                else []
            )
            states = [
                run.get("state")
                for run in runs
                if run.get("dag_id") == "proxy_dag"
            ]
            if "success" in states:
                break
            if "failed" in states:
                dag_err = run_cmd(
                    f"docker exec -u airflow composer-local-dev-{env_name} "
                    "sh -c 'cat /tmp/dag_proxy_error.txt 2>/dev/null || true'"
                )
                raise AssertionError(
                    "proxy_dag failed during execution.\n"
                    f"--- DAG error ---\n{dag_err.stdout}\n"
                    f"--- list-runs ---\n{runs_res.stdout}"
                )
            time.sleep(2)
        else:
            logs = run_cmd(f"docker logs composer-local-dev-{env_name}")
            raise AssertionError(
                "proxy_dag did not finish in time.\n"
                f"--- Container logs ---\n{logs.stdout}\n{logs.stderr}"
            )

        dag_result = run_cmd(
            f"docker exec -u airflow composer-local-dev-{env_name} "
            "cat /tmp/dag_proxy_result.txt"
        )
        assert dag_result.stdout.strip() == "DAG_PROXY_CHECKS_PASSED"

        # 9. Verify mitmproxy inspected host CLI, pip install, and DAG traffic,
        # while local container traffic bypassed the proxy.
        flows = _read_proxied_flows(proxy_container_name)

        # gRPC over HTTP/2 always returns HTTP status 200 OK at the transport
        # layer even when the RPC itself fails (e.g. PERMISSION_DENIED on CI
        # placeholder projects), reporting the gRPC code in the grpc-status
        # HTTP/2 trailer instead.
        assert any(
            "ListImageVersions" in f["path"] and f["status_code"] == 200
            for f in flows
        ), f"Expected ListImageVersions gRPC call in proxy flows, got: {flows}"
        assert any(
            "artifactregistry" in f["host"] and f["status_code"] == 200
            for f in flows
        ), f"Expected Artifact Registry gRPC call in proxy flows, got: {flows}"
        assert any(
            "pypi.org" in f["host"] and f["status_code"] == 200 for f in flows
        ), f"Expected pip PyPI request in proxy flows, got: {flows}"

        for expected_dag_path in (
            "/dag-requests",
            "/dag-httpx",
            "/dag-urllib3",
            "/dag-curl",
        ):
            assert any(
                f["host"] == "proxy-verify.internal"
                and f["path"] == expected_dag_path
                and f["status_code"] == 200
                for f in flows
            ), f"Missing {expected_dag_path} in proxy flows: {flows}"
        assert any(
            f["host"] == "proxy-verify.internal"
            and f["path"].startswith("/storage/")
            and f["status_code"] == 200
            for f in flows
        ), f"Missing gcloud storage call in proxy flows: {flows}"

        bypassed_hosts = {
            "localhost",
            "127.0.0.1",
            "host.docker.internal",
            f"composer-local-dev-db-{env_name}",
        }
        leaked = [f for f in flows if f["host"] in bypassed_hosts]
        assert not leaked, f"Local traffic leaked through proxy: {leaked}"

        _run_cli_via_proxy(
            ["stop", env_name],
            host_proxy_url,
            host_ca_bundle,
        )
        _run_cli_via_proxy(
            ["remove", env_name, "--skip-confirmation"],
            host_proxy_url,
            host_ca_bundle,
        )
