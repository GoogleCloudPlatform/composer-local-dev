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
import json
import pathlib
from unittest import mock

import pytest

from tests.e2e import run_app, run_cmd


@pytest.mark.e2e
def test_create_from_source_environment(
    composer_image_version, valid_project_id, env_name
):
    """
    Creating an environment with --from-source-environment should fetch software
    config from the Composer API, populate config.json, requirements.txt,
    constraints.txt (from packages installed in the environment), and
    commented-out keys in variables.env, and allow starting the environment.
    """
    software_config = mock.Mock()
    software_config.image_version = composer_image_version
    software_config.pypi_packages = {
        "apache-airflow-providers-google": "==10.22.0"
    }
    software_config.env_variables = {
        "TEST_ENV_VAR": "secret_value",
        "AIRFLOW_HOME": "/ignored",
    }
    software_config.airflow_config_overrides = {
        "core-dags_are_paused_at_creation": "True"
    }
    installed_packages = [
        "apache-airflow-providers-google==10.22.0",
        "requests==2.32.0",
    ]

    with (
        mock.patch(
            "composer_local_dev.environment.get_software_config_from_environment",
            return_value=software_config,
        ) as mock_get_software_config,
        mock.patch(
            "composer_local_dev.environment.get_installed_packages_from_environment",
            return_value=installed_packages,
        ) as mock_get_installed_packages,
    ):
        run_app(
            f"create --from-source-environment source-env-name "
            f"-p {valid_project_id} --location us-central1 {env_name}"
        )
        mock_get_software_config.assert_called_once_with(
            valid_project_id, "us-central1", "source-env-name"
        )
        mock_get_installed_packages.assert_called_once_with(
            valid_project_id, "us-central1", "source-env-name"
        )

    env_dir = pathlib.Path("composer") / env_name
    config_path = env_dir / "config.json"
    requirements_path = env_dir / "requirements.txt"
    constraints_path = env_dir / "constraints.txt"
    variables_path = env_dir / "variables.env"

    with open(config_path) as f:
        config = json.load(f)
    assert config["composer_image_version"] == composer_image_version
    assert config["composer_project_id"] == valid_project_id
    assert config["composer_location"] == "us-central1"

    assert (
        requirements_path.read_text()
        == "apache-airflow-providers-google==10.22.0"
    )
    assert constraints_path.read_text().splitlines() == installed_packages

    variables_content = variables_path.read_text()
    variables_lines = variables_content.splitlines()
    assert "# AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=" in variables_lines
    assert "# TEST_ENV_VAR=" in variables_lines
    assert "secret_value" not in variables_content
    assert "AIRFLOW_HOME" not in variables_content

    # Clear requirements.txt to avoid slow pip install during container start,
    # and uncomment TEST_ENV_VAR to verify variables.env is passed to container.
    requirements_path.write_text("")
    variables_path.write_text("TEST_ENV_VAR=local_test_value\n")

    run_app(f"start {env_name}")
    exec_result = run_cmd(
        f"docker exec composer-local-dev-{env_name} printenv TEST_ENV_VAR"
    )
    assert exec_result.returncode == 0
    assert exec_result.stdout.strip() == "local_test_value"

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
