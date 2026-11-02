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

import pathlib

import pytest

from tests.e2e import run_app, run_cmd


def _installed_version(env_name: str, package: str) -> str:
    result = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} "
        f"pip3 show {package}"
    )
    assert result.returncode == 0
    for line in result.stdout.splitlines():
        if line.startswith("Version:"):
            return line.split(":", maxsplit=1)[1].strip()
    raise AssertionError(f"Version of {package} not found in pip3 output")


@pytest.mark.e2e
def test_constraints_pin_requirements_and_editable_deps(
    composer_image_version, valid_project_id, env_name
):
    work_dir = pathlib.Path.cwd()

    pkg_dir = work_dir / "my_local_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "pyproject.toml").write_text(
        "[build-system]\n"
        "requires = ['flit_core']\n"
        "build-backend = 'flit_core.buildapi'\n"
        "\n"
        "[project]\n"
        "name = 'my_local_pkg'\n"
        "version = '0.1.0'\n"
        "description = 'Test editable package'\n"
        "dependencies = ['pretend']\n"
    )
    (pkg_dir / "my_local_pkg").mkdir()
    (pkg_dir / "my_local_pkg" / "__init__.py").write_text("")

    run_app(
        f"create --from-image-version {composer_image_version} "
        f"--project {valid_project_id} "
        f"--editable-dependencies {pkg_dir} "
        f"{env_name}"
    )

    env_dir = work_dir / "composer" / env_name
    constraints_file = env_dir / "constraints.txt"
    assert constraints_file.is_file()
    assert constraints_file.read_text() == ""

    # Leave requirements unpinned; pin older versions in constraints.txt and
    # include an extra constraint (`first`) that is not requested anywhere.
    (env_dir / "requirements.txt").write_text("cowsay\n")
    constraints_file.write_text("cowsay==5.0\npretend==1.0.8\nfirst==2.0.2\n")

    run_app(f"start {env_name}")

    assert _installed_version(env_name, "cowsay") == "5.0"
    assert _installed_version(env_name, "pretend") == "1.0.8"
    not_installed = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} pip3 show first"
    )
    assert not_installed.returncode != 0

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
