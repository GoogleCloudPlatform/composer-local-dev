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

import json
import pathlib

import pytest

from composer_local_dev.environment import Environment
from tests.e2e import run_app, run_cmd


@pytest.mark.e2e
def test_create_and_start_environment_with_editable_dependencies(
    composer_image_version, valid_project_id, env_name
):
    work_dir = pathlib.Path.cwd()

    # Create dummy editable package directory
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
    )
    (pkg_dir / "my_local_pkg").mkdir()
    (pkg_dir / "my_local_pkg" / "__init__.py").write_text(
        "def hello():\n    return 'hello_from_editable_pkg'\n"
    )

    run_app(
        f"create --from-image-version {composer_image_version} "
        f"--project {valid_project_id} "
        f"--editable-dependencies {pkg_dir} "
        f"{env_name}"
    )

    config_file_path = work_dir / "composer" / env_name / "config.json"
    assert config_file_path.is_file()

    with open(config_file_path) as f:
        config = json.load(f)

    assert config["editable_dependencies"] == [str(pkg_dir)]

    # Load environment to check default environment variables are set correctly
    env = Environment.load_from_config(
        work_dir / "composer" / env_name, None, None
    )
    default_vars = env.get_default_environment_variables({})

    assert "COMPOSER_EDITABLE_DEPENDENCIES" in default_vars
    expected_deps_val = "/home/airflow/editable_deps/0_my_local_pkg"
    assert default_vars["COMPOSER_EDITABLE_DEPENDENCIES"] == expected_deps_val

    run_app(f"start {env_name}")
    # run_cmd splits the command string using str.split(), so the -c expression
    # must not contain spaces.
    exec_result = run_cmd(
        f"docker exec -u airflow composer-local-dev-{env_name} "
        "python3 -c print(__import__('my_local_pkg').hello())"
    )
    assert exec_result.returncode == 0
    assert "hello_from_editable_pkg" in exec_result.stdout

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
