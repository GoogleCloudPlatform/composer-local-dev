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

import base64
import hashlib
import pathlib
import zipfile

import pytest

from tests.e2e import run_app, run_cmd

# The package isn't available on PyPI, so it can be installed only from the
# repository configured in pip.conf.
PACKAGE_NAME = "pip-conf-e2e-pkg"
PACKAGE_VERSION = "0.1.0"
SECRET = "e2e-pip-conf-secret"


def _build_wheel(wheels_dir: pathlib.Path) -> None:
    """Builds a minimal wheel of the test package."""
    module = PACKAGE_NAME.replace("-", "_")
    dist_info = f"{module}-{PACKAGE_VERSION}.dist-info"
    files = {
        f"{module}/__init__.py": b"",
        f"{dist_info}/METADATA": (
            f"Metadata-Version: 2.1\n"
            f"Name: {PACKAGE_NAME}\n"
            f"Version: {PACKAGE_VERSION}\n"
        ).encode(),
        f"{dist_info}/WHEEL": (
            b"Wheel-Version: 1.0\n"
            b"Generator: composer-local-dev-e2e\n"
            b"Root-Is-Purelib: true\n"
            b"Tag: py3-none-any\n"
        ),
    }
    record = ""
    for path, content in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest())
        record += (
            f"{path},sha256={digest.rstrip(b'=').decode()},{len(content)}\n"
        )
    record += f"{dist_info}/RECORD,,\n"
    files[f"{dist_info}/RECORD"] = record.encode()

    wheels_dir.mkdir(parents=True)
    wheel_path = wheels_dir / f"{module}-{PACKAGE_VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w") as wheel:
        for path, content in files.items():
            wheel.writestr(path, content)


@pytest.mark.e2e
def test_pip_config_installs_package_from_configured_repository(
    composer_image_version, valid_project_id, env_name
):
    work_dir = pathlib.Path.cwd()

    run_app(
        f"create --from-image-version {composer_image_version} "
        f"--project {valid_project_id} "
        f"{env_name}"
    )

    env_dir = work_dir / "composer" / env_name
    # The data directory is mounted at /home/airflow/gcs/data, so the wheels
    # directory works as a local repository in the container.
    _build_wheel(env_dir / "data" / "wheels")
    pip_config = env_dir / "pip.conf"
    # Use a UTF-8 BOM and Windows line endings, which some Windows editors add,
    # and a comment that must not be printed in the logs.
    pip_config.write_bytes(
        b"\xef\xbb\xbf[global]\r\n"
        b"find-links = /home/airflow/gcs/data/wheels\r\n"
        b"no-index = true\r\n"
        b"# " + SECRET.encode() + b"\r\n"
    )
    # pip.conf can contain credentials, so it's often readable only by its
    # owner.
    pip_config.chmod(0o600)
    (env_dir / "requirements.txt").write_text(
        f"{PACKAGE_NAME}=={PACKAGE_VERSION}\n"
    )

    run_app(f"start {env_name}")

    container_name = f"composer-local-dev-{env_name}"
    show_result = run_cmd(
        f"docker exec -u airflow {container_name} pip3 show {PACKAGE_NAME}"
    )
    assert show_result.returncode == 0
    assert f"Version: {PACKAGE_VERSION}" in show_result.stdout

    # pip run as the airflow user uses the same configuration.
    config_result = run_cmd(
        f"docker exec -u airflow {container_name} pip3 config list"
    )
    assert config_result.returncode == 0
    assert "global.no-index='true'" in config_result.stdout

    logs_result = run_cmd(f"docker logs {container_name}")
    combined_logs = logs_result.stdout + logs_result.stderr
    assert "Installing pip configuration from pip.conf" in combined_logs
    assert SECRET not in combined_logs

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
