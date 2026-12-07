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

import contextlib
import getpass
import json
import os
import pathlib
import platform
import re
from unittest import mock

import docker
import pytest
from docker import errors as docker_errors
from google.api_core import exceptions as api_exception
from google.auth import exceptions as auth_exception
from rich import console as rich_console

from composer_local_dev import constants, environment, errors

TEST_DATA_DIR = pathlib.Path(__file__).parent.parent / "test_data"


@pytest.fixture
@mock.patch("composer_local_dev.environment.docker.from_env")
@mock.patch("composer_local_dev.environment.files.resolve_dags_path")
@mock.patch("composer_local_dev.environment.files.resolve_plugins_path")
@mock.patch("composer_local_dev.environment.files.resolve_data_path")
def default_env(
    mocked_data, mocked_docker, mocked_dags, mocked_plugins, tmp_path
):
    env_dir_path = tmp_path / ".compose" / "my_env"
    env = environment.Environment(
        env_dir_path=env_dir_path,
        project_id="",
        image_version="composer-2.0.8-airflow-2.2.3",
        location="location",
        dags_path=str(pathlib.Path("path")),
        plugins_path=str(pathlib.Path("path")),
        dag_dir_list_interval=10,
    )
    return env


@pytest.fixture
@mock.patch("composer_local_dev.environment.docker.from_env")
@mock.patch("composer_local_dev.environment.files.resolve_dags_path")
@mock.patch("composer_local_dev.environment.files.resolve_plugins_path")
@mock.patch("composer_local_dev.environment.files.resolve_data_path")
def default_env_postgresql(
    mocked_data, mocked_docker, mocked_dags, mocked_plugins, tmp_path
):
    env_dir_path = tmp_path / ".compose" / "my_env"
    env = environment.Environment(
        env_dir_path=env_dir_path,
        project_id="",
        image_version="composer-2.0.8-airflow-2.2.3",
        location="location",
        db_port=25432,
        dags_path=str(pathlib.Path("path")),
        plugins_path=str(pathlib.Path("path")),
        dag_dir_list_interval=10,
        database_engine=constants.DatabaseEngine.postgresql,
    )
    return env


@contextlib.contextmanager
def working_directory(path):
    """Changes working directory and returns to previous on exit"""
    prev_cwd = pathlib.Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev_cwd)


class TestEnvironment:
    @staticmethod
    def compare_envs(expected_env, actual_env):
        expected_env.docker_client = None
        actual_env.docker_client = None
        assert (
            expected_env.database_extras == actual_env.database_extras
        )  # to be sure that this cached properties calculated
        assert actual_env.__dict__ == expected_env.__dict__

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_docker_client_error(self, mocked_docker, tmp_path):
        mocked_docker.side_effect = docker_errors.DockerException(
            "Connection aborted"
        )
        airflow_version = "2.2.5"
        composer_version = "2.0.3"
        exp_err = constants.DOCKER_NOT_AVAILABLE_ERROR.format(
            error="Connection aborted"
        )
        image_version = f"composer-{composer_version}-airflow-{airflow_version}"
        dags_path = str(pathlib.Path(tmp_path))
        with pytest.raises(
            errors.DockerNotAvailableError,
            match=exp_err,
        ):
            environment.Environment(
                image_version=image_version,
                project_id="",
                location="location",
                env_dir_path=pathlib.Path("env"),
                port=9000,
                dags_path=dags_path,
            )

    @pytest.mark.parametrize(
        "image_version, expected_image",
        [
            (
                "composer-2.0.8-airflow-2.2.3",
                (
                    "us-docker.pkg.dev/cloud-airflow-releaser/"
                    "airflow-worker-scheduler-2-2-3/airflow-worker-scheduler-2-2-3:"
                    "composer-2.0.8-airflow-2-2-3"
                ),
            ),
            (
                "composer-3-airflow-2.10.2-build.4",
                (
                    "us-docker.pkg.dev/cloud-airflow-releaser/"
                    "airflow-worker-scheduler-2-10-2/airflow-worker-scheduler-2-10-2:"
                    "composer-3-airflow-2.10.2-build.4"
                ),
            ),
        ],
    )
    def test_get_docker_image_tag_from_image_version(
        self, image_version, expected_image
    ):
        parsed_image = environment.get_docker_image_tag_from_image_version(
            image_version
        )
        assert expected_image == parsed_image

    def test_assert_image_is_not_supported(self):
        image_version = "composer-3-airflow-3.1.0-build.7"
        with pytest.raises(
            errors.ImageNotSupportedError,
            match=re.escape(
                constants.IMAGE_VERSION_IS_NOT_SUPPORTED_ERROR.format(
                    image_version=image_version
                )
            ),
        ):
            environment.assert_image_is_supported(image_version)

    @mock.patch("composer_local_dev.environment.artifactregistry_v1")
    def test_assert_image_exists_not_found(self, mocked_artifact):
        mock_client = mock.Mock()
        mock_client.get_tag.side_effect = api_exception.NotFound("")
        mocked_artifact.ArtifactRegistryClient.return_value = mock_client
        image_version = "composer-1.0.0-airflow-2.2.0"
        image_tag = "composer-1.0.0-airflow-2-2-0"
        with pytest.raises(
            errors.ImageNotFoundError,
            match=re.escape(
                constants.IMAGE_TAG_DOES_NOT_EXIST_ERROR.format(
                    image_tag=image_tag
                )
            ),
        ):
            environment.assert_image_exists(image_version)

    @mock.patch("composer_local_dev.environment.artifactregistry_v1")
    def test_assert_image_exists_permission_denied(self, mocked_artifact):
        mock_client = mock.Mock()
        mock_client.get_tag.side_effect = api_exception.PermissionDenied("")
        mocked_artifact.ArtifactRegistryClient.return_value = mock_client
        image_version = "composer-1.0.0-airflow-2.2.0"
        image_tag = "composer-1.0.0-airflow-2-2-0"
        warning = (
            f"Received permission denied when checking image existence "
            f"for {image_tag}"
        )
        with pytest.warns(UserWarning, match=warning):
            environment.assert_image_exists(image_version)

    @mock.patch("composer_local_dev.environment.artifactregistry_v1")
    def test_assert_image_exists_auth_error(self, mocked_artifact):
        mock_client = mock.Mock()
        error_msg = "Test error"
        exp_error = constants.AUTH_INVALID_ERROR.format(error=error_msg)
        mock_client.get_tag.side_effect = (
            auth_exception.DefaultCredentialsError(error_msg)
        )
        mocked_artifact.ArtifactRegistryClient.return_value = mock_client
        image_version = "composer-1.0.0-airflow-2.2.0"
        with pytest.raises(
            errors.InvalidAuthError,
            match=re.escape(exp_error),
        ):
            environment.assert_image_exists(image_version)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.files.resolve_dags_path")
    @mock.patch(
        "composer_local_dev.environment.get_constraints_from_source_environment",
        new=mock.Mock(return_value=[]),
    )
    @mock.patch(
        "composer_local_dev.environment.get_software_config_from_environment"
    )
    @pytest.mark.parametrize(
        "db_engine",
        constants.DatabaseEngine.choices(),
    )
    def test_from_source_with_empty_pypi_packages(
        self,
        mocked_fn,
        mocked_dags,
        mocked_docker,
        db_engine,
    ):
        image_version = "composer-2.0.8-airflow-2.2.3"
        mocked_sw = mock.Mock()
        mocked_sw.pypi_packages = {}
        mocked_sw.airflow_config_overrides = {}
        mocked_sw.env_variables = {}
        mocked_sw.image_version = "composer-2.0.8-airflow-2.2.3"
        mocked_fn.return_value = mocked_sw
        env = environment.Environment.from_source_environment(
            "test123",
            "project",
            "us-central1",
            pathlib.Path("composer", "env_dir"),
            8082,
            25432,
            str(pathlib.Path("dags")),
            str(pathlib.Path("plugins")),
            database_engine=db_engine,
        )
        expected_env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_dir"),
            project_id="project",
            image_version=image_version,
            location="us-central1",
            dags_path=str(pathlib.Path("dags")),
            plugins_path=str(pathlib.Path("plugins")),
            dag_dir_list_interval=10,
            port=8082,
            db_port=25432,
            database_engine=db_engine,
        )
        self.compare_envs(expected_env, env)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch(
        "composer_local_dev.environment.get_constraints_from_source_environment"
    )
    @mock.patch(
        "composer_local_dev.environment.get_software_config_from_environment"
    )
    def test_from_source_with_constraints(
        self, mocked_sw_config, mocked_constraints, mocked_docker
    ):
        image_version = "composer-2.0.8-airflow-2.2.3"
        constraints = ["apache-airflow==2.2.3+composer", "requests==2.32.0"]
        mocked_sw = mock.Mock()
        mocked_sw.pypi_packages = {}
        mocked_sw.airflow_config_overrides = {}
        mocked_sw.env_variables = {}
        mocked_sw.image_version = image_version
        mocked_sw_config.return_value = mocked_sw
        mocked_constraints.return_value = constraints

        env = environment.Environment.from_source_environment(
            "source_env",
            "project",
            "us-central1",
            pathlib.Path("composer", "env_name"),
            None,
            None,
            str(pathlib.Path("dags")),
            str(pathlib.Path("plugins")),
            database_engine=constants.DatabaseEngine.postgresql,
        )

        mocked_constraints.assert_called_once_with(
            "project", "us-central1", "source_env"
        )
        assert env.constraints == constraints

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.files.resolve_dags_path")
    @mock.patch(
        "composer_local_dev.environment.get_docker_image_tag_from_image_version"
    )
    @mock.patch(
        "composer_local_dev.environment.get_constraints_from_source_environment",
        new=mock.Mock(return_value=[]),
    )
    @mock.patch(
        "composer_local_dev.environment.get_software_config_from_environment"
    )
    @pytest.mark.parametrize(
        "db_engine",
        constants.DatabaseEngine.choices(),
    )
    def test_from_source_with_pypi_packages(
        self,
        mocked_sw_config,
        mocked_parse_image,
        mocked_dags,
        mocked_docker,
        db_engine,
    ):
        image_version = "composer-2.0.8-airflow-2.2.3"
        packages = {
            "requests": "",
            "black": "==21.0",
            "flake": "[toml]",
        }
        mocked_sw = mock.Mock()
        mocked_sw.pypi_packages = packages
        mocked_sw.airflow_config_overrides = {}
        mocked_sw.env_variables = {}
        mocked_sw.image_version = image_version
        mocked_sw_config.return_value = mocked_sw

        env = environment.Environment.from_source_environment(
            "env_name",
            "project_with_packages",
            "eu-west",
            pathlib.Path("composer", "env_name"),
            None,
            25432,
            str(pathlib.Path("dags", "folder")),
            str(pathlib.Path("plugins", "folder")),
            database_engine=db_engine,
        )
        expected_env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id="project_with_packages",
            image_version=image_version,
            location="eu-west",
            dags_path=str(pathlib.Path("dags", "folder")),
            plugins_path=str(pathlib.Path("plugins", "folder")),
            dag_dir_list_interval=10,
            port=8080,
            db_port=25432,
            pypi_packages=packages,
            database_engine=db_engine,
        )
        self.compare_envs(expected_env, env)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.files.resolve_dags_path")
    @mock.patch(
        "composer_local_dev.environment.get_docker_image_tag_from_image_version"
    )
    @mock.patch(
        "composer_local_dev.environment.get_constraints_from_source_environment",
        new=mock.Mock(return_value=[]),
    )
    @mock.patch(
        "composer_local_dev.environment.get_software_config_from_environment"
    )
    @pytest.mark.parametrize(
        "db_engine",
        constants.DatabaseEngine.choices(),
    )
    def test_from_source_with_env_variables(
        self,
        mocked_sw_config,
        mocked_parse_image,
        mocked_dags,
        mocked_docker,
        db_engine,
    ):
        image_version = "composer-2.0.8-airflow-2.2.3"
        airflow_overrides_from_api = {
            "section-key": "VALUE",
            "section-key2": "VALUE",
        }
        env_variables_from_api = {
            "ENV_VARIABLE": "VALUE",
            "OTHER_variable": "123",
        }
        env_variables_parsed = {
            "AIRFLOW__SECTION__KEY": "VALUE",
            "AIRFLOW__SECTION__KEY2": "VALUE",
            "ENV_VARIABLE": "",
            "OTHER_variable": "",
        }
        mocked_sw = mock.Mock()
        mocked_sw.pypi_packages = {}
        mocked_sw.airflow_config_overrides = airflow_overrides_from_api
        mocked_sw.env_variables = env_variables_from_api
        mocked_sw.image_version = image_version
        mocked_sw_config.return_value = mocked_sw

        env = environment.Environment.from_source_environment(
            "env_name",
            "project_with_packages",
            "eu-west",
            pathlib.Path("composer", "env_name"),
            None,
            25432,
            str(pathlib.Path("dags", "folder")),
            str(pathlib.Path("plugins", "folder")),
            database_engine=db_engine,
        )
        expected_env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id="project_with_packages",
            image_version=image_version,
            location="eu-west",
            dags_path=str(pathlib.Path("dags", "folder")),
            plugins_path=str(pathlib.Path("plugins", "folder")),
            dag_dir_list_interval=10,
            port=8080,
            db_port=25432,
            pypi_packages={},
            environment_vars=env_variables_parsed,
            database_engine=db_engine,
        )
        self.compare_envs(expected_env, env)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.files.resolve_dags_path")
    @mock.patch(
        "composer_local_dev.environment.get_docker_image_tag_from_image_version"
    )
    @mock.patch(
        "composer_local_dev.environment.get_constraints_from_source_environment",
        new=mock.Mock(return_value=[]),
    )
    @mock.patch(
        "composer_local_dev.environment.get_software_config_from_environment"
    )
    def test_from_source_with_block_listed_env_vars(
        self, mocked_sw_config, mocked_parse_image, mocked_dags, mocked_docker
    ):
        image_version = "composer-2.0.8-airflow-2.2.3"
        airflow_overrides_from_api = {
            "section-key": "VALUE",
            "core-executor": "Kubernetes",
        }
        env_variables_from_api = {
            "ENV_VARIABLE": "VALUE",
            "AIRFLOW_HOME": "123",
        }
        env_variables_parsed = {
            "AIRFLOW__SECTION__KEY": "VALUE",
            "ENV_VARIABLE": "",
        }
        mocked_sw = mock.Mock()
        mocked_sw.pypi_packages = {}
        mocked_sw.airflow_config_overrides = airflow_overrides_from_api
        mocked_sw.env_variables = env_variables_from_api
        mocked_sw.image_version = image_version
        mocked_sw_config.return_value = mocked_sw

        env = environment.Environment.from_source_environment(
            "env_name",
            "project_with_packages",
            "eu-west",
            pathlib.Path("composer", "env_name"),
            None,
            25432,
            str(pathlib.Path("dags", "folder")),
            str(pathlib.Path("plugins", "folder")),
            database_engine=constants.DatabaseEngine.sqlite3,
        )
        expected_env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id="project_with_packages",
            image_version=image_version,
            location="eu-west",
            dags_path=str(pathlib.Path("dags", "folder")),
            plugins_path=str(pathlib.Path("plugins", "folder")),
            dag_dir_list_interval=10,
            port=8080,
            db_port=25432,
            pypi_packages={},
            environment_vars=env_variables_parsed,
            database_engine=constants.DatabaseEngine.sqlite3,
        )
        self.compare_envs(expected_env, env)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @pytest.mark.parametrize(
        "composer_version, airflow_version",
        [
            (
                "2.0.3",
                "2.2.3",
            ),
            (
                "1.10.0",
                "3.0.0",
            ),
        ],
    )
    def test_from_image(
        self, mocked_docker, composer_version, airflow_version, tmp_path
    ):
        image_version = f"composer-{composer_version}-airflow-{airflow_version}"
        dags_path = str(pathlib.Path(tmp_path))
        env = environment.Environment(
            image_version=image_version,
            project_id="",
            location="location",
            env_dir_path=pathlib.Path("env"),
            port=9000,
            db_port=26432,
            dags_path=dags_path,
        )
        expected_env = environment.Environment(
            env_dir_path=pathlib.Path("env"),
            project_id="",
            image_version=image_version,
            location="location",
            dags_path=dags_path,
            dag_dir_list_interval=10,
            port=9000,
            db_port=26432,
            pypi_packages={},
        )
        self.compare_envs(expected_env, env)

    @pytest.mark.parametrize("test_db_port", [(None, 26432)])
    def test_without_db_parameter(self, tmp_path, test_db_port):
        config_file_path = str(pathlib.Path(tmp_path / "config.json"))

        data_without_db_port = {
            "composer_image_version": "composer-2.17.3-airflow-2.11.1",
            "composer_location": "location",
            "composer_project_id": "",
            "dags_path": "",
            "plugins_path": "",
            "dag_dir_list_interval": 10,
            "port": 9000,
            "database_engine": "postgresql",
            "memory_limit": None,
            "cpu_count": None,
        }

        with open(config_file_path, "w") as file:
            json.dump(data_without_db_port, file)

        expected_env = environment.EnvironmentConfig(
            tmp_path, None, test_db_port
        )

        if test_db_port is None:
            assert expected_env.db_port == int(constants.DEFAULT_DB_PORT)
        else:
            assert expected_env.db_port == test_db_port

    @pytest.mark.parametrize(
        "pypi_packages",
        [
            {
                "requests": "",
                "black": "==21.0",
                "flake": "[toml]",
            },
            {},
        ],
    )
    @pytest.mark.parametrize("port", [None, 8090])
    @pytest.mark.parametrize("db_port", [None, 25432])
    @pytest.mark.parametrize(
        "database_engine", constants.DatabaseEngine.choices()
    )
    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    def test_create_and_load_from_config(
        self,
        mocked_docker,
        mocked_assert,
        pypi_packages,
        database_engine,
        port,
        db_port,
        tmp_path,
    ):
        env_dir_path = tmp_path / ".compose" / "my_env"
        image_version = "composer-2.0.8-airflow-2.2.3"
        expected_env = environment.Environment(
            env_dir_path=env_dir_path,
            project_id="",
            image_version=image_version,
            location="location",
            dags_path=str(pathlib.Path(tmp_path)),
            dag_dir_list_interval=10,
            port=port,
            db_port=db_port,
            pypi_packages=pypi_packages,
            database_engine=database_engine,
        )
        expected_env.create()

        env = environment.Environment.load_from_config(
            env_dir_path, port, db_port
        )
        env.pypi_packages = (
            pypi_packages  # load_from_config does not load pypi packages
        )
        self.compare_envs(expected_env, env)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    def test_load_from_config_with_image_override(
        self,
        mocked_docker,
        mocked_assert,
        tmp_path,
    ):
        env_dir_path = tmp_path / ".compose" / "my_env"
        image_version = "composer-2.0.8-airflow-2.2.3"
        expected_env = environment.Environment(
            env_dir_path=env_dir_path,
            project_id="",
            image_version=image_version,
            location="location",
            dags_path=str(pathlib.Path(tmp_path)),
        )
        expected_env.create()

        custom_image = "custom-image:dev"
        env = environment.Environment.load_from_config(
            env_dir_path, None, None, image=custom_image
        )
        # Verify the overrides and original configs
        assert env.image_tag == custom_image
        assert env.image_version == image_version

    def test_missing_variables_env(self):
        env_dir = (TEST_DATA_DIR / "missing_composer").resolve()
        exp_error = (
            f"Environment variables file '{env_dir / 'variables.env'}' "
            f"not found."
        )
        with pytest.raises(errors.ComposerCliError) as err:
            environment.load_environment_variables(env_dir)
            assert str(err) == exp_error

    def test_load_environment_variables_filter_blocked_env_vars(self):
        env_dir = (TEST_DATA_DIR / "blocked_env_vars").resolve()
        expected_env_vars = {"RANDOM_NAME": "123"}
        env_vars = environment.load_environment_variables(env_dir)
        assert expected_env_vars == env_vars

    def test_load_environment_variables_commented(self):
        env_dir = (TEST_DATA_DIR / "commented_env_vars").resolve()
        expected_env_vars = {"ONLY_NAME": "abc"}
        env_vars = environment.load_environment_variables(env_dir)
        assert expected_env_vars == env_vars

    def test_load_invalid_value_for_env_vars(self):
        env_dir = (TEST_DATA_DIR / "invalid_value_for_env_vars").resolve()
        expected_env_vars = {
            "RANDOM_NAME": "123",
            "AIRFLOW__CORE__EXECUTOR": "LocalExecutor",
        }
        env_vars = environment.load_environment_variables(env_dir)
        assert expected_env_vars == env_vars

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    def test_environment_vars_to_env_file(
        self, mocked_docker, mock_assert_image, tmp_path
    ):
        environment_vars = {
            "AIRFLOW__CORE__MAX_ACTIVE_RUNS_PER_DAG": "",
            "MY_VALUE": "1",
        }
        env_dir_path = tmp_path / ".compose" / "my_env"
        env_dir_path.mkdir(parents=True)
        image_version = "composer-2.0.8-airflow-2.2.3"
        env = environment.Environment(
            env_dir_path=env_dir_path,
            project_id="",
            image_version=image_version,
            location="location",
            dags_path=str(pathlib.Path(tmp_path)),
            dag_dir_list_interval=10,
            environment_vars=environment_vars,
        )
        env.environment_vars_to_env_file()
        expected_vars = [
            "# AIRFLOW__CORE__MAX_ACTIVE_RUNS_PER_DAG=",
            "# MY_VALUE=",
        ]
        actual_vars = []
        with open(env_dir_path / "variables.env") as fp:
            for line in fp:
                actual_vars.append(line.strip())
        assert actual_vars == expected_vars

    def test_invalid_env_variables(self):
        env_dir = (TEST_DATA_DIR / "invalid_variables").resolve()
        env_file_path = str(env_dir / "variables.env")
        exp_error = constants.INVALID_ENV_VARIABLES_FILE_ERROR.format(
            env_file_path=env_file_path, line="AIRFLOW_KEYVALUE"
        )
        with pytest.raises(errors.FailedToParseVariablesError) as err:
            environment.load_environment_variables(env_dir)
            assert str(err) == exp_error

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch(
        "composer_local_dev.environment.get_docker_image_tag_from_image_version"
    )
    def test_missing_requirements(self, mocked_docker, mocked_tag, tmpdir):
        env_dir = pathlib.Path(tmpdir)
        requirement_file = str(env_dir / "requirements.txt")
        env = environment.Environment(
            env_dir_path=env_dir,
            project_id="",
            image_version="",
            location="location",
            dags_path=str(env_dir),
        )
        exp_error = f"Missing '{requirement_file}' file."
        with pytest.raises(errors.ComposerCliError) as err:
            env.assert_requirements_exist()
            assert str(err) == exp_error

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_container(self, mocked_docker, default_env):
        container = mock.Mock()
        default_env.docker_client.containers.get = mock.Mock(
            return_value=container
        )
        actual_container = default_env.get_container(default_env.container_name)
        assert actual_container == container

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_container_assert_running_passing(
        self, mocked_docker, default_env
    ):
        container = mock.Mock()
        container.status = constants.ContainerStatus.RUNNING
        default_env.docker_client.containers.get = mock.Mock(
            return_value=container
        )
        actual_container = default_env.get_container(
            default_env.container_name, assert_running=True
        )
        assert actual_container == container

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_container_assert_running_failing(
        self, mocked_docker, default_env
    ):
        container = mock.Mock()
        container.status = "other_status"
        default_env.docker_client.containers.get = mock.Mock(
            return_value=container
        )
        with pytest.raises(
            errors.EnvironmentNotRunningError, match=constants.ENV_NOT_RUNNING
        ):
            default_env.get_container(
                default_env.container_name, assert_running=True
            )

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_container_not_started(self, mocked_docker, default_env):
        default_env.docker_client.containers.get.side_effect = (
            docker_errors.NotFound("")
        )
        with pytest.raises(
            errors.ComposerCliError,
            match=constants.ENV_NOT_RUNNING,
        ):
            default_env.get_container(default_env.container_name)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_container_any_error(self, mocked_docker, default_env):
        default_env.docker_client.containers.get.side_effect = ValueError(
            "Mocked error"
        )
        with pytest.raises(
            ValueError,
            match="Mocked error",
        ):
            default_env.get_container(default_env.container_name)

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        default_env.docker_client.info.return_value = {"NCPU": 8}
        default_env.create_airflow_container()
        ports = {
            "8080/tcp": ("127.0.0.1", default_env.port),
        }
        environment = {
            "AIRFLOW__API__AUTH_BACKEND": "airflow.api.auth.backend.default",
            "AIRFLOW__CORE__DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW__CORE__DATA_FOLDER": "/home/airflow/gcs/data",
            "AIRFLOW__CORE__FERNET_KEY": "",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
            "AIRFLOW__CORE__PLUGINS_FOLDER": "/home/airflow/gcs/plugins",
            "AIRFLOW__SCHEDULER__DAG_DIR_LIST_INTERVAL": default_env.dag_dir_list_interval,
            "AIRFLOW__SCHEDULER__STANDALONE_DAG_PROCESSOR": "False",
            "AIRFLOW__WEBSERVER__EXPOSE_CONFIG": "true",
            "AIRFLOW__WEBSERVER__RELOAD_ON_PLUGIN_CHANGE": "True",
            "COMPOSER_LOCAL_DEV": "True",
            constants.DEPS_HASH_ENV_VAR: default_env.compute_dependencies_hash(),
            "COMPOSER_IMAGE_VERSION": default_env.image_version,
            "COMPOSER_PYTHON_VERSION": "3",
            "GCP_PROJECT": default_env.project_id,
            "GOOGLE_CLOUD_PROJECT": default_env.project_id,
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "True",
            "DAGS_FOLDER": "/home/airflow/gcs/dags",
            "COMPOSER_LOCATION": default_env.location,
            "COMPOSER_ENVIRONMENT": "my_env",
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": "False",
            "COMPOSER_HOST_USER_NAME": f"{getpass.getuser()}",
            "COMPOSER_HOST_USER_ID": f"{os.getuid() if platform.system() != 'Windows' else ''}",
            "AIRFLOW_HOME": "/home/airflow/airflow",
            "AIRFLOW_CONN_GOOGLE_CLOUD_DEFAULT": f"google-cloud-platform://?"
            f"extra__google_cloud_platform__project={default_env.project_id}&"
            f"extra__google_cloud_platform__scope="
            f"https://www.googleapis.com/auth/cloud-platform",
            "COMPOSER_EDITABLE_DEPENDENCIES": "",
            "REQUESTS_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "SSL_CERT_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "CURL_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "PIP_CERT": constants.SYSTEM_CA_BUNDLE_PATH,
            "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH": constants.SYSTEM_CA_BUNDLE_PATH,
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING": "True",
            "PGDATA": "/var/lib/postgresql/data/pgdata",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "airflow",
            "POSTGRES_DB": "airflow",
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": "postgresql+psycopg2://postgres:airflow@composer-local-dev-db-my_env:5432/airflow",
        }
        default_env.docker_client.containers.create.assert_called_with(
            image=default_env.image_tag,
            name="composer-local-dev-my_env",
            entrypoint="bash /home/airflow/entrypoint.sh",
            environment=environment,
            mounts=mocked_mounts(),
            ports=ports,
            mem_limit=constants.DOCKER_CONTAINER_MEMORY_LIMIT,
            nano_cpus=2_000_000_000,
            detach=True,
            extra_hosts={"host.docker.internal": "host-gateway"},
        )

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_gcloud_file_logging_can_be_enabled(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        default_env.environment_vars = {
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "False"
        }
        default_env.create_airflow_container()
        create_kwargs = (
            default_env.docker_client.containers.create.call_args.kwargs
        )
        environment = create_kwargs["environment"]
        assert environment["CLOUDSDK_CORE_DISABLE_FILE_LOGGING"] == "False"

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_with_custom_limits(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        custom_mem_limit = "16g"
        custom_cpu_count = 4
        default_env.container_memory_limit = custom_mem_limit
        default_env.container_cpu_count = custom_cpu_count
        default_env.docker_client.info.return_value = {"NCPU": 8}
        default_env.create_airflow_container()
        ports = {
            "8080/tcp": ("127.0.0.1", default_env.port),
        }
        environment = {
            "AIRFLOW__API__AUTH_BACKEND": "airflow.api.auth.backend.default",
            "AIRFLOW__CORE__DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW__CORE__DATA_FOLDER": "/home/airflow/gcs/data",
            "AIRFLOW__CORE__FERNET_KEY": "",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
            "AIRFLOW__CORE__PLUGINS_FOLDER": "/home/airflow/gcs/plugins",
            "AIRFLOW__SCHEDULER__DAG_DIR_LIST_INTERVAL": default_env.dag_dir_list_interval,
            "AIRFLOW__SCHEDULER__STANDALONE_DAG_PROCESSOR": "False",
            "AIRFLOW__WEBSERVER__EXPOSE_CONFIG": "true",
            "AIRFLOW__WEBSERVER__RELOAD_ON_PLUGIN_CHANGE": "True",
            "COMPOSER_LOCAL_DEV": "True",
            constants.DEPS_HASH_ENV_VAR: default_env.compute_dependencies_hash(),
            "COMPOSER_IMAGE_VERSION": default_env.image_version,
            "COMPOSER_PYTHON_VERSION": "3",
            "GCP_PROJECT": default_env.project_id,
            "GOOGLE_CLOUD_PROJECT": default_env.project_id,
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "True",
            "DAGS_FOLDER": "/home/airflow/gcs/dags",
            "COMPOSER_LOCATION": default_env.location,
            "COMPOSER_ENVIRONMENT": "my_env",
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": "False",
            "COMPOSER_HOST_USER_NAME": f"{getpass.getuser()}",
            "COMPOSER_HOST_USER_ID": f"{os.getuid() if platform.system() != 'Windows' else ''}",
            "AIRFLOW_HOME": "/home/airflow/airflow",
            "AIRFLOW_CONN_GOOGLE_CLOUD_DEFAULT": f"google-cloud-platform://?"
            f"extra__google_cloud_platform__project={default_env.project_id}&"
            f"extra__google_cloud_platform__scope="
            f"https://www.googleapis.com/auth/cloud-platform",
            "COMPOSER_EDITABLE_DEPENDENCIES": "",
            "REQUESTS_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "SSL_CERT_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "CURL_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "PIP_CERT": constants.SYSTEM_CA_BUNDLE_PATH,
            "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH": constants.SYSTEM_CA_BUNDLE_PATH,
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING": "True",
            "PGDATA": "/var/lib/postgresql/data/pgdata",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "airflow",
            "POSTGRES_DB": "airflow",
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": "postgresql+psycopg2://postgres:airflow@composer-local-dev-db-my_env:5432/airflow",
        }
        default_env.docker_client.containers.create.assert_called_with(
            image=default_env.image_tag,
            name="composer-local-dev-my_env",
            entrypoint="bash /home/airflow/entrypoint.sh",
            environment=environment,
            mounts=mocked_mounts(),
            ports=ports,
            mem_limit=custom_mem_limit,
            nano_cpus=4_000_000_000,
            detach=True,
            extra_hosts={"host.docker.internal": "host-gateway"},
        )

    @pytest.mark.parametrize(
        "cpu_count, engine_info, expected_nano_cpus",
        [
            (None, {"NCPU": 8}, 2_000_000_000),
            (4, {"NCPU": 8}, 4_000_000_000),
            (1.5, {"NCPU": 8}, 1_500_000_000),
            # 0 means no limit, it must not fall back to the default limit
            (0, {"NCPU": 8}, None),
            # Limit higher than the CPUs of the engine is lowered to fit
            (4, {"NCPU": 2}, 2_000_000_000),
            # The engine does not report the number of CPUs
            (4, {}, 4_000_000_000),
        ],
    )
    def test_get_container_nano_cpus(
        self, cpu_count, engine_info, expected_nano_cpus, default_env
    ):
        default_env.container_cpu_count = cpu_count
        default_env.docker_client.info.return_value = engine_info
        nano_cpus = default_env.get_container_nano_cpus()
        assert nano_cpus == expected_nano_cpus
        # The container engine API accepts only integers
        assert nano_cpus is None or type(nano_cpus) is int

    @pytest.mark.parametrize(
        "cpu_count, expected_warning",
        [
            (4.0, "The CPU limit of 4 CPUs is higher than the 2 CPUs"),
            (2.5, "The CPU limit of 2.5 CPUs is higher than the 2 CPUs"),
        ],
    )
    def test_get_container_nano_cpus_warns_when_limit_is_lowered(
        self, cpu_count, expected_warning, default_env, caplog
    ):
        default_env.container_cpu_count = cpu_count
        default_env.docker_client.info.return_value = {"NCPU": 2}
        with caplog.at_level("WARNING"):
            default_env.get_container_nano_cpus()
        assert expected_warning in caplog.text

    def test_get_container_nano_cpus_does_not_warn_when_limit_fits(
        self, default_env, caplog
    ):
        default_env.container_cpu_count = 4
        default_env.docker_client.info.return_value = {"NCPU": 8}
        with caplog.at_level("WARNING"):
            default_env.get_container_nano_cpus()
        assert caplog.text == ""

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_without_cpu_limit(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        default_env.container_cpu_count = 0
        default_env.docker_client.info.return_value = {"NCPU": 8}
        default_env.create_airflow_container()
        create_call = default_env.docker_client.containers.create.call_args
        assert create_call.kwargs["nano_cpus"] is None
        assert "cpu_count" not in create_call.kwargs

    @pytest.mark.skipif(
        platform.system() == "Windows",
        reason="COMPOSER_CONTAINER_RUN_AS_HOST_USER is unsupported on Windows",
    )
    @pytest.mark.parametrize(
        "run_as_host_user, rootless_podman, custom_host_uid, expect_root",
        [
            ("True", True, False, True),
            ("True", False, False, False),
            ("False", True, False, False),
            ("True", True, True, False),
        ],
    )
    @mock.patch("composer_local_dev.environment.utils.is_rootless_podman")
    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_rootless_podman_host_uid(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        mocked_is_rootless_podman,
        run_as_host_user,
        rootless_podman,
        custom_host_uid,
        expect_root,
        default_env,
    ):
        mocked_is_rootless_podman.return_value = rootless_podman
        default_env.environment_vars = {
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": run_as_host_user
        }
        expected_uid = str(os.getuid())
        if custom_host_uid:
            expected_uid = str(os.getuid() + 1)
            default_env.environment_vars["COMPOSER_HOST_USER_ID"] = expected_uid
        if expect_root:
            expected_uid = "0"
        default_env.create_container = mock.Mock()
        with mock.patch("composer_local_dev.environment.copy_to_container"):
            default_env.create_airflow_container()
        kwargs = default_env.create_container.call_args.kwargs
        assert kwargs["environment"]["COMPOSER_HOST_USER_ID"] == expected_uid

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_with_proxy_env_vars(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        default_env.environment_vars = {
            "HTTP_PROXY": "http://host.docker.internal:8888",
            "HTTPS_PROXY": "http://host.docker.internal:8888",
        }

        default_env.create_airflow_container()

        container_env = (
            default_env.docker_client.containers.create.call_args.kwargs[
                "environment"
            ]
        )
        assert container_env["HTTP_PROXY"] == "http://host.docker.internal:8888"
        assert container_env["http_proxy"] == "http://host.docker.internal:8888"
        assert (
            container_env["HTTPS_PROXY"] == "http://host.docker.internal:8888"
        )
        assert (
            container_env["https_proxy"] == "http://host.docker.internal:8888"
        )
        expected_no_proxy = (
            "localhost,127.0.0.1,host.docker.internal,"
            "composer-local-dev-db-my_env"
        )
        assert container_env["NO_PROXY"] == expected_no_proxy
        assert container_env["no_proxy"] == expected_no_proxy

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_merges_docker_config_proxy(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        default_env.docker_client.api._proxy_configs.get_environment.return_value = {
            "HTTP_PROXY": "http://docker-proxy:8080",
            "http_proxy": "http://docker-proxy:8080",
            "NO_PROXY": "corp.internal",
            "no_proxy": "corp.internal",
        }

        default_env.create_airflow_container()

        container_env = (
            default_env.docker_client.containers.create.call_args.kwargs[
                "environment"
            ]
        )
        assert container_env["HTTP_PROXY"] == "http://docker-proxy:8080"
        assert container_env["http_proxy"] == "http://docker-proxy:8080"
        expected_no_proxy = (
            "corp.internal,localhost,127.0.0.1,host.docker.internal,"
            "composer-local-dev-db-my_env"
        )
        assert container_env["NO_PROXY"] == expected_no_proxy
        assert container_env["no_proxy"] == expected_no_proxy

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_env_vars_override_docker_config_proxy(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        default_env.docker_client.api._proxy_configs.get_environment.return_value = {
            "HTTP_PROXY": "http://docker-proxy:8080",
            "http_proxy": "http://docker-proxy:8080",
            "NO_PROXY": "corp.internal",
            "no_proxy": "corp.internal",
        }
        default_env.environment_vars = {
            "HTTP_PROXY": "http://override-proxy:9090",
        }

        default_env.create_airflow_container()

        container_env = (
            default_env.docker_client.containers.create.call_args.kwargs[
                "environment"
            ]
        )
        assert container_env["HTTP_PROXY"] == "http://override-proxy:9090"
        assert container_env["http_proxy"] == "http://override-proxy:9090"
        expected_no_proxy = (
            "corp.internal,localhost,127.0.0.1,host.docker.internal,"
            "composer-local-dev-db-my_env"
        )
        assert container_env["NO_PROXY"] == expected_no_proxy
        assert container_env["no_proxy"] == expected_no_proxy

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_db_container(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env_postgresql,
    ):
        default_env_postgresql.create_db_container()
        ports = {
            "5432/tcp": ("127.0.0.1", 25432),
        }
        environment = {
            "PGDATA": "/var/lib/postgresql/data/pgdata",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "airflow",
            "POSTGRES_DB": "airflow",
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": "postgresql+psycopg2://postgres:airflow@composer-local-dev-db-my_env:5432/airflow",
        }
        expected_mounts = [
            docker.types.Mount(
                source=str(
                    default_env_postgresql.env_dir_path / "postgresql_data"
                ),
                target="/var/lib/postgresql/data",
                type="bind",
            )
        ]
        mocked_mounts.assert_not_called()
        mocked_resolve_kube_config_path.assert_not_called()
        mocked_resolve_gcloud_config_path.assert_not_called()
        default_env_postgresql.docker_client.images.pull.assert_not_called()
        default_env_postgresql.docker_client.containers.create.assert_called_with(
            image=default_env_postgresql.db_image_tag,
            name="composer-local-dev-db-my_env",
            environment=environment,
            mounts=expected_mounts,
            ports=ports,
            mem_limit=constants.DOCKER_CONTAINER_MEMORY_LIMIT,
            detach=True,
        )

    @mock.patch("composer_local_dev.environment.utils.is_podman_windows")
    def test_create_db_container_mounts_only_postgres_data_folder(
        self,
        mocked_is_podman_windows,
        default_env_postgresql,
    ):
        mocked_is_podman_windows.return_value = False
        certificates_dir = default_env_postgresql.env_dir_path / "certificates"
        certificates_dir.mkdir(parents=True)
        default_env_postgresql.editable_dependencies = ["/some/editable/pkg"]

        default_env_postgresql.create_db_container()

        call_kwargs = (
            default_env_postgresql.docker_client.containers.create.call_args.kwargs
        )
        assert call_kwargs["mounts"] == [
            docker.types.Mount(
                source=str(
                    default_env_postgresql.env_dir_path / "postgresql_data"
                ),
                target="/var/lib/postgresql/data",
                type="bind",
            )
        ]

    @mock.patch("composer_local_dev.environment.utils.is_podman_windows")
    def test_create_db_container_podman_windows_volume_mount(
        self,
        mocked_is_podman_windows,
        default_env_postgresql,
    ):
        mocked_is_podman_windows.return_value = True
        default_env_postgresql.create_db_container()

        call_kwargs = (
            default_env_postgresql.docker_client.containers.create.call_args.kwargs
        )
        assert call_kwargs["mounts"] == [
            docker.types.Mount(
                source=(
                    default_env_postgresql.container_name
                    + constants.POSTGRES_DATA_VOLUME_NAME
                ),
                target="/var/lib/postgresql/data",
                type="volume",
            )
        ]

    @pytest.mark.parametrize(
        "container_exists, create_container", [(False, True), (True, False)]
    )
    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_container(
        self,
        mocked_assert,
        mocked_dag_assert,
        mocked_plugins_assert,
        mocked_create,
        mocked_fix,
        mocked_line_fix,
        mocked_data_assert,
        container_exists,
        create_container,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.get_container = mock.Mock()
        if not container_exists:
            default_env.get_container.side_effect = (
                errors.EnvironmentNotRunningError()
            )
        default_env.create_airflow_container = mock.Mock()
        default_env.create_db_container = mock.Mock()
        default_env.wait_for_start = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        default_env.get_host_port = mock.Mock(return_value=8080)
        default_env.start()
        default_env.assert_requirements_exist.assert_called_once()
        # do not create container if it exists
        assert default_env.create_airflow_container.call_count == int(
            create_container
        )
        assert default_env.create_db_container.call_count == int(
            create_container
        )
        default_env.wait_for_start.assert_called_once()

    @pytest.mark.parametrize(
        "container_exists,create_container",
        [
            (True, False),
            (False, True),
        ],
    )
    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_container_with_custom_image_bypasses_registry_check(
        self,
        mocked_fix_line,
        mocked_fix_perm,
        mocked_create,
        mocked_assert,
        mocked_plugins_assert,
        mocked_dag_assert,
        mocked_data_assert,
        container_exists,
        create_container,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.get_container = mock.Mock()
        if not container_exists:
            default_env.get_container.side_effect = (
                errors.EnvironmentNotRunningError()
            )
        default_env.create_airflow_container = mock.Mock()
        default_env.create_db_container = mock.Mock()
        default_env.wait_for_start = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        default_env.get_host_port = mock.Mock(return_value=8080)

        # Set custom image tag
        default_env.image_tag = "custom-image:dev"

        default_env.start()

        default_env.assert_requirements_exist.assert_called_once()
        if create_container:
            mocked_create.assert_called()

        # Verify that assert_image_exists was skipped because image_tag is custom
        mocked_assert.assert_not_called()

    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_shares_timeout_between_db_and_env(
        self,
        mocked_fix_line,
        mocked_fix_perm,
        mocked_create,
        mocked_assert,
        mocked_plugins_assert,
        mocked_dag_assert,
        mocked_data_assert,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.get_container = mock.Mock(
            side_effect=errors.EnvironmentNotRunningError()
        )
        default_env.create_airflow_container = mock.Mock()
        default_env.create_db_container = mock.Mock()
        default_env.wait_for_start = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        default_env.get_host_port = mock.Mock(return_value=8080)
        default_env.is_database_sqlite3 = False

        default_env.start(timeout_seconds=300)

        default_env.wait_for_db_start.assert_called_once()
        default_env.wait_for_start.assert_called_once()
        db_start_time = default_env.wait_for_db_start.call_args.kwargs.get(
            "start_time"
        )
        env_start_time = default_env.wait_for_start.call_args.kwargs.get(
            "start_time"
        )
        assert db_start_time is not None
        assert db_start_time == env_start_time
        assert (
            default_env.wait_for_db_start.call_args.kwargs.get(
                "timeout_seconds"
            )
            == 300
        )
        assert (
            default_env.wait_for_start.call_args.kwargs.get("timeout_seconds")
            == 300
        )

    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_already_running(
        self,
        mocked_assert,
        mocked_dag_assert,
        mocked_plugins_assert,
        mocked_create,
        mocked_fix,
        mocked_line_endings,
        mocked_data_assert,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.wait_for_start = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        container = mock.Mock()
        container.status = "running"
        default_env.get_container = mock.Mock(return_value=container)
        exp_error = constants.ENVIRONMENT_ALREADY_RUNNING.format(name="my_env")
        with pytest.raises(
            errors.EnvironmentAlreadyRunningError, match=exp_error
        ):
            default_env.start()

    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_restart_already_running(
        self,
        mocked_assert,
        mocked_dag_assert,
        mocked_plugins_assert,
        mocked_create,
        mocked_fix,
        mocked_line_endings,
        mocked_data_assert,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.wait_for_start = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        default_env.get_host_port = mock.Mock(return_value=8080)
        container = mock.Mock()
        container.status = "running"
        default_env.get_container = mock.Mock(return_value=container)
        exp_error = constants.ENVIRONMENT_ALREADY_RUNNING.format(name="my_env")
        default_env.restart()

    def test_describe_started(self, default_env):
        env_state = "running"
        default_env.status = mock.Mock(return_value=env_state)
        default_env.prepare_env_description = mock.Mock()
        default_env.describe()
        default_env.prepare_env_description.assert_called_with(env_state)

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    def test_prepare_env_description_running(
        self, mocked_kube_config, mocked_gcloud, default_env
    ):
        env_state = "running"
        formatted_state = "[bold green]running[/]"
        port = 8081
        mocked_gcloud.return_value = "path"
        mocked_kube_config.return_value = "path/kube"
        web_url = constants.WEBSERVER_URL_MESSAGE.format(port=port)
        exp_desc = constants.DESCRIBE_ENV_MESSAGE.format(
            name=default_env.name,
            state=formatted_state,
            web_url=web_url,
            image_version=default_env.image_version,
            dags_path=default_env.dags_path,
            plugins_path=default_env.plugins_path,
            data_path=default_env.data_path,
            gcloud_path="path",
        )
        kub_desc = constants.KUBECONFIG_PATH_MESSAGE.format(
            kube_config_path="path/kube",
        )
        final_desc = constants.FINAL_ENV_MESSAGE

        default_env.get_host_port = mock.Mock(return_value=port)
        description = default_env.prepare_env_description(env_state)
        assert exp_desc + kub_desc + final_desc == description

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    def test_prepare_env_description_not_running(
        self, mocked_kube_config, mocked_gcloud, default_env
    ):
        env_state = "exited"
        formatted_state = "[bold red]exited[/]"
        port = 8081
        mocked_gcloud.return_value = "path"
        mocked_kube_config.return_value = "path/kube"
        web_url = ""
        exp_desc = constants.DESCRIBE_ENV_MESSAGE.format(
            name=default_env.name,
            state=formatted_state,
            web_url=web_url,
            image_version=default_env.image_version,
            dags_path=default_env.dags_path,
            plugins_path=default_env.plugins_path,
            data_path=default_env.data_path,
            gcloud_path="path",
            kube_config_path="path/kube",
        )
        kub_desc = constants.KUBECONFIG_PATH_MESSAGE.format(
            kube_config_path="path/kube",
        )
        final_desc = constants.FINAL_ENV_MESSAGE
        default_env.get_host_port = mock.Mock(return_value=port)
        description = default_env.prepare_env_description(env_state)

        assert exp_desc + kub_desc + final_desc == description

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    def test_create_airflow_container_duplicate(
        self,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        mocked_response = mock.Mock()
        mocked_response.status_code = constants.CONFLICT_ERROR_CODE
        default_env.docker_client.containers.create = mock.Mock(
            side_effect=docker_errors.APIError("", response=mocked_response)
        )

        with pytest.raises(
            errors.ComposerCliError,
            match="Composer local development for environment 'my_env' "
            "is already running. "
            "Stop or restart it if you want to run it.",
        ):
            default_env.create_airflow_container()

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    def test_create_airflow_container_mount_permission(
        self,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        default_env.get_image_mounts = mock.Mock()
        mocked_response = mock.Mock()
        mocked_response.status_code = 400
        error = (
            'Bad Request ("invalid mount config for type "bind": '
            "bind source path does not exist"
        )
        default_env.docker_client.containers.create = mock.Mock(
            side_effect=docker_errors.APIError(
                "", explanation=error, response=mocked_response
            )
        )

        with pytest.raises(errors.EnvironmentStartError) as err:
            default_env.create_airflow_container()
        assert (
            constants.DOCKER_PERMISSION_ERROR_HINT.format(
                docs_faq_url=constants.COMPOSER_FAQ_MOUNTING_LINK
            )
            in err.value.message
        )

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_api_error(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        mocked_resolve_kube_config_path.return_value = mock.Mock()
        mocked_resolve_gcloud_config_path.return_value = mock.Mock()
        server_error_response = mock.Mock()
        server_error_response.status_code = constants.SERVER_ERROR_CODE
        default_env.docker_client.containers.create = mock.Mock(
            side_effect=docker_errors.APIError(
                "", response=server_error_response
            )
        )
        with pytest.raises(
            errors.EnvironmentStartError,
            match="Failed to create container with an error",
        ):
            default_env.create_airflow_container()

    def test_create_db_container_api_error(
        self,
        default_env_postgresql,
    ):
        server_error_response = mock.Mock()
        server_error_response.status_code = constants.SERVER_ERROR_CODE
        default_env_postgresql.docker_client.containers.create = mock.Mock(
            side_effect=docker_errors.APIError(
                "", response=server_error_response
            )
        )
        with pytest.raises(
            errors.EnvironmentStartError,
            match="Failed to create container for database with an error",
        ):
            default_env_postgresql.create_db_container()

    def test_ensure_images_pulled_pulls_missing_images(
        self,
        default_env_postgresql,
    ):
        not_found_response = mock.Mock()
        not_found_response.status_code = 404
        default_env_postgresql.docker_client.images.get = mock.Mock(
            side_effect=docker_errors.ImageNotFound(
                "", response=not_found_response
            )
        )
        default_env_postgresql.pull_db_image = mock.Mock()
        default_env_postgresql.pull_image = mock.Mock()

        default_env_postgresql.ensure_images_pulled()

        default_env_postgresql.pull_db_image.assert_called_once()
        default_env_postgresql.pull_image.assert_called_once()

    def test_ensure_images_pulled_skips_cached_images(
        self,
        default_env_postgresql,
    ):
        default_env_postgresql.docker_client.images.get = mock.Mock()
        default_env_postgresql.pull_db_image = mock.Mock()
        default_env_postgresql.pull_image = mock.Mock()

        default_env_postgresql.ensure_images_pulled()

        default_env_postgresql.pull_db_image.assert_not_called()
        default_env_postgresql.pull_image.assert_not_called()

    def test_ensure_images_pulled_skips_db_for_sqlite(
        self,
        default_env,
    ):
        not_found_response = mock.Mock()
        not_found_response.status_code = 404
        default_env.is_database_sqlite3 = True
        default_env.docker_client.images.get = mock.Mock(
            side_effect=docker_errors.ImageNotFound(
                "", response=not_found_response
            )
        )
        default_env.pull_db_image = mock.Mock()
        default_env.pull_image = mock.Mock()

        default_env.ensure_images_pulled()

        default_env.pull_db_image.assert_not_called()
        default_env.pull_image.assert_called_once()

    def test_is_image_cached_api_error(
        self,
        default_env,
    ):
        server_error_response = mock.Mock()
        server_error_response.status_code = constants.SERVER_ERROR_CODE
        default_env.docker_client.images.get = mock.Mock(
            side_effect=docker_errors.APIError(
                "", response=server_error_response
            )
        )
        with pytest.raises(
            errors.EnvironmentStartError,
            match="Failed to check local Docker image",
        ):
            default_env.is_image_cached(default_env.image_tag)

    def test_pull_db_image(self, default_env_postgresql):
        default_env_postgresql.pull_db_image()
        default_env_postgresql.docker_client.images.pull.assert_called_once_with(
            default_env_postgresql.db_image_tag
        )

    def test_pull_db_image_error(self, default_env_postgresql):
        response_mock = mock.Mock()
        response_mock.status_code = 404
        default_env_postgresql.docker_client.images.pull = mock.Mock(
            side_effect=docker_errors.ImageNotFound("", response=response_mock)
        )
        with pytest.raises(
            errors.ImageNotFoundError,
            match=re.escape(default_env_postgresql.db_image_tag),
        ):
            default_env_postgresql.pull_db_image()

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_create_airflow_container_mounts_constraints(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        default_env.create_airflow_container()
        assert (
            mocked_mounts.call_args.kwargs["constraints"]
            == default_env.constraints_file
        )

    @pytest.mark.parametrize("existing_content", [None, "urllib3==2.2.3\n"])
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_create_writes_empty_constraints_file(
        self, mocked_docker, mocked_assert, existing_content, tmp_path
    ):
        env_dir_path = tmp_path / "composer" / "my_env"
        constraints = env_dir_path / "constraints.txt"
        if existing_content is not None:
            # Overwriting an existing environment resets its files.
            env_dir_path.mkdir(parents=True)
            constraints.write_text(existing_content)
        env = environment.Environment(
            env_dir_path=env_dir_path,
            project_id="",
            image_version="composer-2.0.8-airflow-2.2.3",
            location="location",
            dags_path=str(tmp_path / "dags"),
        )
        env.create()
        assert env.constraints_file == constraints
        assert constraints.is_file()
        assert constraints.read_text() == ""

    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_create_writes_constraints_file(
        self, mocked_docker, mocked_assert, tmp_path
    ):
        env_dir_path = tmp_path / "composer" / "my_env"
        env = environment.Environment(
            env_dir_path=env_dir_path,
            project_id="",
            image_version="composer-2.0.8-airflow-2.2.3",
            location="location",
            dags_path=str(tmp_path / "dags"),
            constraints=["apache-airflow==2.2.3+composer", "requests==2.32.0"],
        )
        env.create()
        assert (env_dir_path / "constraints.txt").read_text() == (
            "apache-airflow==2.2.3+composer\nrequests==2.32.0\n"
        )

    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_ensures_constraints_file(
        self,
        mocked_fix_line_endings,
        mocked_fix_file_permissions,
        mocked_create_empty_file,
        mocked_assert_image_exists,
        mocked_plugins_assert,
        mocked_dag_assert,
        mocked_data_assert,
        default_env,
    ):
        default_env.assert_requirements_exist = mock.Mock()
        default_env.create_database_files = mock.Mock()
        default_env.start_container = mock.Mock()
        default_env.ensure_container_is_attached_to_network = mock.Mock()
        default_env.wait_for_db_start = mock.Mock()
        default_env.wait_for_start = mock.Mock()

        default_env.start()

        # Missing file is created (older environments), existing one is kept.
        mocked_create_empty_file.assert_called_once_with(
            default_env.constraints_file, skip_if_exist=True
        )
        assert (
            mocked_fix_file_permissions.call_args.kwargs["constraints"]
            == default_env.constraints_file
        )
        assert (
            mocked_fix_line_endings.call_args.kwargs["constraints"]
            == default_env.constraints_file
        )

    @pytest.mark.parametrize(
        "error_reason",
        [
            # Docker
            "Bind for 0.0.0.0:25432 failed: port is already allocated",
            # Podman (rootless)
            "rootlessport listen tcp 0.0.0.0:25432: bind: address already in use",
        ],
    )
    @mock.patch("composer_local_dev.files.assert_data_path_exists")
    @mock.patch("composer_local_dev.files.assert_dag_path_exists")
    @mock.patch("composer_local_dev.files.assert_plugins_path_exists")
    @mock.patch("composer_local_dev.environment.assert_image_exists")
    @mock.patch("composer_local_dev.environment.files.create_empty_file")
    @mock.patch("composer_local_dev.environment.files.fix_file_permissions")
    @mock.patch("composer_local_dev.environment.files.fix_line_endings")
    def test_start_used_port(
        self,
        mocked_assert,
        mocked_dag_assert,
        mocked_plugins_assert,
        mocked_create,
        mocked_fix,
        mocked_line_fix,
        mocked_data_assert,
        default_env,
        error_reason,
    ):
        default_env.port = 8083
        default_env.assert_requirements_exist = mock.Mock()
        container = mock.Mock()
        mocked_response = mock.Mock()
        mocked_response.status_code = constants.SERVER_ERROR_CODE
        mocked_response.reason = error_reason
        container.start.side_effect = docker_errors.APIError(
            "", response=mocked_response
        )
        default_env.get_or_create_container = mock.Mock(return_value=container)
        with pytest.raises(
            errors.ComposerCliError,
            match=constants.DB_PORT_IN_USE_ERROR.format(port=25432),
        ):
            default_env.start()

    @pytest.mark.parametrize("remove_container", [True, False])
    def test_stop_container(self, remove_container, default_env):
        container = mock.Mock()
        default_env.get_container = mock.Mock(return_value=None)
        default_env.get_container = mock.Mock(return_value=container)
        default_env.stop(remove_container=remove_container)
        container.stop.assert_called()
        assert container.remove.call_count == int(remove_container) * 2

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_environment_variables(self, mocked_docker):
        project_id = "123"
        dag_interval = 105
        extra_vars = {"VAR_1": "123", "VAR_2": "a"}
        db_vars = {
            "PGDATA": "/var/lib/postgresql/data/pgdata",
            "POSTGRES_USER": "airflow",
            "POSTGRES_PASSWORD": "airflow",
        }
        expected_vars = {
            "AIRFLOW__API__AUTH_BACKEND": "airflow.api.auth.backend.default",
            "AIRFLOW__CORE__DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW__CORE__DATA_FOLDER": "/home/airflow/gcs/data",
            "AIRFLOW__CORE__FERNET_KEY": "",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
            "AIRFLOW__CORE__PLUGINS_FOLDER": "/home/airflow/gcs/plugins",
            "AIRFLOW__SCHEDULER__DAG_DIR_LIST_INTERVAL": 105,
            "AIRFLOW__SCHEDULER__STANDALONE_DAG_PROCESSOR": "True",
            "AIRFLOW__WEBSERVER__EXPOSE_CONFIG": "true",
            "AIRFLOW__WEBSERVER__RELOAD_ON_PLUGIN_CHANGE": "True",
            "COMPOSER_LOCAL_DEV": "True",
            "COMPOSER_IMAGE_VERSION": "composer-3-airflow-2.10.5-build.0",
            "COMPOSER_PYTHON_VERSION": "3",
            "GCP_PROJECT": "123",
            "GOOGLE_CLOUD_PROJECT": "123",
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "True",
            "DAGS_FOLDER": "/home/airflow/gcs/dags",
            "COMPOSER_LOCATION": "eu-west",
            "COMPOSER_ENVIRONMENT": "env_name",
            "AIRFLOW_HOME": "/home/airflow/airflow",
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": "False",
            "COMPOSER_HOST_USER_NAME": f"{getpass.getuser()}",
            "COMPOSER_HOST_USER_ID": f"{os.getuid() if platform.system() != 'Windows' else ''}",
            "AIRFLOW_CONN_GOOGLE_CLOUD_DEFAULT": "google-cloud-platform://?"
            "extra__google_cloud_platform__project=123&"
            "extra__google_cloud_platform__scope="
            "https://www.googleapis.com/auth/cloud-platform",
            "COMPOSER_EDITABLE_DEPENDENCIES": "",
            "REQUESTS_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "SSL_CERT_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "CURL_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "PIP_CERT": constants.SYSTEM_CA_BUNDLE_PATH,
            "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH": constants.SYSTEM_CA_BUNDLE_PATH,
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING": "True",
            **db_vars,
            **extra_vars,
        }

        env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id=project_id,
            image_version="composer-3-airflow-2.10.5-build.0",
            location="eu-west",
            dags_path=str(pathlib.Path("dags", "folder")),
            dag_dir_list_interval=dag_interval,
            port=8080,
            db_port=25432,
            pypi_packages={},
            environment_vars=None,
            database_engine=constants.DatabaseEngine.postgresql,
        )
        expected_vars[constants.DEPS_HASH_ENV_VAR] = (
            env.compute_dependencies_hash()
        )
        default_vars = env.get_default_environment_variables(db_vars)
        actual_vars = {**default_vars, **extra_vars}
        assert expected_vars == actual_vars

    @mock.patch("composer_local_dev.environment.docker.from_env")
    def test_get_environment_variables_airflow_3(self, mocked_docker):
        project_id = "123"
        dag_interval = 105
        extra_vars = {"VAR_1": "123", "VAR_2": "a"}
        db_vars = {
            "PGDATA": "/var/lib/postgresql/data/pgdata",
            "POSTGRES_USER": "airflow",
            "POSTGRES_PASSWORD": "airflow",
        }
        expected_vars = {
            "AIRFLOW__API__EXPOSE_CONFIG": "True",
            "AIRFLOW__API_AUTH__JWT_ISSUER": "test-jwt-issuer",
            "AIRFLOW__COMPOSER_INTERNAL__ENABLE_TRIGGERER": "True",
            "AIRFLOW__CORE__AUTH_MANAGER": "airflow.api_fastapi.auth.managers.simple.simple_auth_manager.SimpleAuthManager",
            "AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_ALL_ADMINS": "True",
            "AIRFLOW__CORE__EXECUTION_API_SERVER_URL": "http://localhost:8081/execution/",
            "AIRFLOW__CORE__DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW__CORE__DATA_FOLDER": "/home/airflow/gcs/data",
            "AIRFLOW__CORE__FERNET_KEY": "",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
            "AIRFLOW__CORE__PLUGINS_FOLDER": "/home/airflow/gcs/plugins",
            "AIRFLOW__DAG_PROCESSOR__REFRESH_INTERVAL": 105,
            "AIRFLOW__DAG_PROCESSOR__PARSING_PRE_IMPORT_MODULES": "False",
            "COMPOSER_LOCAL_DEV": "True",
            "COMPOSER_IMAGE_VERSION": "composer-3-airflow-3.1.0-build.8",
            "COMPOSER_PYTHON_VERSION": "3",
            "GCP_PROJECT": "123",
            "GOOGLE_CLOUD_PROJECT": "123",
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "True",
            "DAGS_FOLDER": "/home/airflow/gcs/dags",
            "COMPOSER_LOCATION": "eu-west",
            "COMPOSER_ENVIRONMENT": "env_name",
            "AIRFLOW_HOME": "/home/airflow/airflow",
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": "False",
            "COMPOSER_HOST_USER_NAME": f"{getpass.getuser()}",
            "COMPOSER_HOST_USER_ID": f"{os.getuid() if platform.system() != 'Windows' else ''}",
            "AIRFLOW_CONN_GOOGLE_CLOUD_DEFAULT": "google-cloud-platform://?"
            "extra__google_cloud_platform__project=123&"
            "extra__google_cloud_platform__scope="
            "https://www.googleapis.com/auth/cloud-platform",
            "COMPOSER_EDITABLE_DEPENDENCIES": "",
            "REQUESTS_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "SSL_CERT_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "CURL_CA_BUNDLE": constants.SYSTEM_CA_BUNDLE_PATH,
            "PIP_CERT": constants.SYSTEM_CA_BUNDLE_PATH,
            "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE": constants.SYSTEM_CA_BUNDLE_PATH,
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH": constants.SYSTEM_CA_BUNDLE_PATH,
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING": "True",
            **db_vars,
            **extra_vars,
        }

        env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id=project_id,
            image_version="composer-3-airflow-3.1.0-build.8",
            location="eu-west",
            dags_path=str(pathlib.Path("dags", "folder")),
            dag_dir_list_interval=dag_interval,
            port=8080,
            db_port=25432,
            pypi_packages={},
            environment_vars=None,
            database_engine=constants.DatabaseEngine.postgresql,
        )
        expected_vars[constants.DEPS_HASH_ENV_VAR] = (
            env.compute_dependencies_hash()
        )
        default_vars = env.get_default_environment_variables(db_vars)
        actual_vars = {**default_vars, **extra_vars}
        assert expected_vars == actual_vars

    @staticmethod
    def write_dependency_inputs(env_dir: pathlib.Path, newline: str = "\n"):
        files = {
            "requirements.txt": "numpy==1.26.4\npandas==2.2.2\n",
            "constraints.txt": "numpy<2\n",
            "pip.conf": "[global]\nindex-url = https://example.com/simple/\n",
            "certificates/a.crt": "-----BEGIN CERTIFICATE-----\nAAA\n",
        }
        for name, content in files.items():
            path = env_dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.replace("\n", newline).encode())

    def test_compute_dependencies_hash_is_deterministic(self, default_env):
        self.write_dependency_inputs(default_env.env_dir_path)

        deps_hash = default_env.compute_dependencies_hash()

        assert re.fullmatch("[0-9a-f]{64}", deps_hash)
        assert default_env.compute_dependencies_hash() == deps_hash
        self.write_dependency_inputs(default_env.env_dir_path, newline="\r\n")
        assert default_env.compute_dependencies_hash() == deps_hash

    def test_compute_dependencies_hash_without_dependency_files(
        self, default_env
    ):
        deps_hash = default_env.compute_dependencies_hash()

        assert re.fullmatch("[0-9a-f]{64}", deps_hash)

    @pytest.mark.parametrize(
        "change",
        [
            lambda env: (env.env_dir_path / "requirements.txt").write_text(
                "numpy==1.26.4\npandas==2.2.3\n"
            ),
            lambda env: (env.env_dir_path / "constraints.txt").write_text(
                "numpy<1.27\n"
            ),
            lambda env: (env.env_dir_path / "pip.conf").write_text(
                "[global]\nindex-url = https://example.org/simple/\n"
            ),
            lambda env: (env.env_dir_path / "pip.conf").unlink(),
            lambda env: (
                env.env_dir_path / "certificates" / "a.crt"
            ).write_text("-----BEGIN CERTIFICATE-----\nBBB\n"),
            lambda env: (
                env.env_dir_path / "certificates" / "b.pem"
            ).write_text("-----BEGIN CERTIFICATE-----\nCCC\n"),
            lambda env: (env.env_dir_path / "certificates" / "a.crt").rename(
                env.env_dir_path / "certificates" / "c.cer"
            ),
            lambda env: (
                env.env_dir_path / "certificates" / "d.CRT"
            ).write_text("-----BEGIN CERTIFICATE-----\nDDD\n"),
            lambda env: setattr(env, "image_tag", "example.com/image:other"),
            lambda env: env.environment_vars.update(
                PIP_INDEX_URL="https://example.org/simple/"
            ),
        ],
        ids=[
            "requirements",
            "constraints",
            "pip_conf",
            "pip_conf_removed",
            "certificate_content",
            "certificate_added",
            "certificate_renamed",
            "certificate_added_with_uppercase_extension",
            "image_tag",
            "pip_environment_variable",
        ],
    )
    def test_compute_dependencies_hash_changes_with_input(
        self, default_env, change
    ):
        self.write_dependency_inputs(default_env.env_dir_path)
        deps_hash = default_env.compute_dependencies_hash()

        change(default_env)

        assert default_env.compute_dependencies_hash() != deps_hash

    def test_compute_dependencies_hash_ignores_other_files_in_certificates(
        self, default_env
    ):
        self.write_dependency_inputs(default_env.env_dir_path)
        deps_hash = default_env.compute_dependencies_hash()

        (default_env.env_dir_path / "certificates" / "README.txt").write_text(
            "Not a certificate"
        )

        assert default_env.compute_dependencies_hash() == deps_hash

    def test_compute_dependencies_hash_ignores_certificate_listing_order(
        self, default_env
    ):
        self.write_dependency_inputs(default_env.env_dir_path)
        certificates_dir = default_env.env_dir_path / "certificates"
        (certificates_dir / "b.pem").write_text("BBB")
        (certificates_dir / "C.cer").write_text("CCC")
        deps_hash = default_env.compute_dependencies_hash()
        iterdir = pathlib.Path.iterdir

        with mock.patch.object(
            pathlib.Path,
            "iterdir",
            autospec=True,
            side_effect=lambda path: reversed(list(iterdir(path))),
        ):
            assert default_env.compute_dependencies_hash() == deps_hash

    def test_compute_dependencies_hash_ignores_other_environment_variables(
        self, default_env
    ):
        default_env.environment_vars = {
            "PIP_INDEX_URL": "https://example.com/simple/",
            "PIP_TIMEOUT": "60",
        }
        deps_hash = default_env.compute_dependencies_hash()

        default_env.environment_vars = {
            "OTHER_VARIABLE": "1",
            "PIP_TIMEOUT": "60",
            "PIP_INDEX_URL": "https://example.com/simple/",
        }

        assert default_env.compute_dependencies_hash() == deps_hash

    def test_default_environment_variables_include_dependencies_hash(
        self, default_env
    ):
        env_vars = default_env.get_default_environment_variables({})

        assert (
            env_vars[constants.DEPS_HASH_ENV_VAR]
            == default_env.compute_dependencies_hash()
        )

    @mock.patch("composer_local_dev.utils.resolve_gcloud_config_path")
    @mock.patch("composer_local_dev.utils.resolve_kube_config_path")
    @mock.patch("composer_local_dev.environment.get_image_mounts")
    def test_dependencies_hash_cannot_be_overridden_by_user(
        self,
        mocked_mounts,
        mocked_resolve_kube_config_path,
        mocked_resolve_gcloud_config_path,
        default_env,
    ):
        default_env.env_dir_path.mkdir(parents=True)
        (default_env.env_dir_path / "variables.env").write_text(
            f"{constants.DEPS_HASH_ENV_VAR}=user-value\nOTHER_VARIABLE=1\n"
        )

        env_vars = environment.load_environment_variables(
            default_env.env_dir_path
        )

        assert env_vars == {"OTHER_VARIABLE": "1"}
        assert (
            environment.filter_not_modifiable_env_vars(
                {constants.DEPS_HASH_ENV_VAR: "user-value"}
            )
            == {}
        )
        default_env.environment_vars = env_vars
        default_env.create_airflow_container()
        create_kwargs = (
            default_env.docker_client.containers.create.call_args.kwargs
        )
        assert (
            create_kwargs["environment"][constants.DEPS_HASH_ENV_VAR]
            == default_env.compute_dependencies_hash()
        )

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @pytest.mark.parametrize(
        "use_custom_logging, expected",
        [(None, True), (True, True), (False, False)],
    )
    def test_use_custom_logging(
        self, mocked_docker, use_custom_logging, expected
    ):
        env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id="123",
            image_version="composer-3-airflow-3.2.2-build.9",
            location="eu-west",
            dags_path="dags",
            use_custom_logging=use_custom_logging,
        )
        assert env.use_custom_logging is expected
        assert env.get_default_environment_variables({})[
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING"
        ] == str(expected)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @pytest.mark.parametrize(
        "image_version",
        [
            "composer-2.17.3-airflow-2.11.1",
            "composer-3-airflow-2.10.5-build.1",
            "composer-3-airflow-3.2.2-build.9",
        ],
    )
    def test_custom_logging_does_not_set_logging_config_class(
        self, mocked_docker, image_version
    ):
        # The logging config class is only set in the container entrypoint,
        # after checking that the image provides the logging configuration.
        env = environment.Environment(
            env_dir_path=pathlib.Path("composer", "env_name"),
            project_id="123",
            image_version=image_version,
            location="eu-west",
            dags_path="dags",
        )
        assert (
            "AIRFLOW__LOGGING__LOGGING_CONFIG_CLASS"
            not in env.get_default_environment_variables({})
        )

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @mock.patch(
        "composer_local_dev.environment.Environment.assert_valid_environment_configuration"
    )
    @mock.patch(
        "composer_local_dev.environment.load_environment_variables",
        return_value={},
    )
    @pytest.mark.parametrize(
        "config_value, expected",
        [
            (None, True),
            (True, True),
            (False, False),
            ("true", True),
            ("False", False),
        ],
    )
    def test_load_from_config_use_custom_logging(
        self,
        mocked_env_vars,
        mocked_valid_config,
        mocked_docker,
        config_value,
        expected,
        tmp_path,
    ):
        config_data = {
            "composer_project_id": "123",
            "composer_image_version": "composer-3-airflow-3.2.2-build.9",
            "composer_location": "us-central1",
            "dags_path": "dags",
            "dag_dir_list_interval": 10,
            "database_engine": "postgresql",
            "port": 8080,
        }
        if config_value is not None:
            config_data["use_custom_logging"] = config_value
        with open(tmp_path / "config.json", "w") as f:
            json.dump(config_data, f)

        env = environment.Environment.load_from_config(tmp_path, None, None)

        assert env.use_custom_logging is expected

    @pytest.mark.parametrize("config_value", ["yes", 1, "1", []])
    def test_load_from_config_use_custom_logging_invalid(
        self, config_value, tmp_path
    ):
        config_data = {
            "composer_project_id": "123",
            "composer_image_version": "composer-3-airflow-3.2.2-build.9",
            "composer_location": "us-central1",
            "dags_path": "dags",
            "dag_dir_list_interval": 10,
            "database_engine": "postgresql",
            "port": 8080,
            "use_custom_logging": config_value,
        }
        with open(tmp_path / "config.json", "w") as f:
            json.dump(config_data, f)

        with pytest.raises(
            errors.FailedToParseConfigParamBoolError,
            match="'use_custom_logging'",
        ):
            environment.EnvironmentConfig(tmp_path, None, None)

    @mock.patch("composer_local_dev.environment.docker.from_env")
    @pytest.mark.parametrize("use_custom_logging", [True, False])
    def test_write_environment_config_use_custom_logging(
        self, mocked_docker, use_custom_logging, tmp_path
    ):
        env = environment.Environment(
            env_dir_path=tmp_path,
            project_id="123",
            image_version="composer-3-airflow-3.2.2-build.9",
            location="eu-west",
            dags_path="dags",
            use_custom_logging=use_custom_logging,
        )
        env.write_environment_config_to_config_file()

        with open(tmp_path / "config.json") as f:
            assert json.load(f)["use_custom_logging"] is use_custom_logging


def get_container_logs_mock(log_lines, status="running"):
    container = mock.Mock()
    container.status = status
    container.logs = mock.Mock(return_value=log_lines)
    return mock.Mock(return_value=container)


class TestWaitForStart:
    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 1 + constants.OPERATION_TIMEOUT_SECONDS],
    )
    def test_wait_for_start_timeout(self, mocked_time, default_env):
        container = mock.Mock()
        container.status = "running"
        container.logs = mock.Mock(return_value=[b"Log lines"])
        default_env.get_container = mock.Mock(return_value=container)
        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match=f"Environment did not start in {constants.OPERATION_TIMEOUT_SECONDS} seconds.",
        ):
            default_env.wait_for_start()

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 121],
    )
    def test_wait_for_start_custom_timeout(self, mocked_time, default_env):
        container = mock.Mock()
        container.status = "running"
        container.logs = mock.Mock(return_value=[b"Log lines"])
        default_env.get_container = mock.Mock(return_value=container)
        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match="Environment did not start in 120 seconds.",
        ):
            default_env.wait_for_start(timeout_seconds=120)

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[10, 131],
    )
    def test_wait_for_start_with_passed_start_time(
        self, mocked_time, default_env
    ):
        container = mock.Mock()
        container.status = "running"
        container.logs = mock.Mock(return_value=[b"Log lines"])
        default_env.get_container = mock.Mock(return_value=container)
        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match="Environment did not start in 120 seconds.",
        ):
            default_env.wait_for_start(timeout_seconds=120, start_time=1)

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 1 + constants.OPERATION_TIMEOUT_SECONDS],
    )
    def test_wait_for_start_timeout_disabled(self, mocked_time, default_env):
        log_lines = [b"Log lines", b"Searching for files in path..."]
        default_env.get_container = get_container_logs_mock(log_lines)
        default_env.wait_for_start(timeout_seconds=0)

    def test_wait_for_start_failed(self, default_env):
        default_env.get_container = get_container_logs_mock([], "not_running")
        with pytest.raises(
            errors.EnvironmentStartError,
            match=constants.ENVIRONMENT_FAILED_TO_START_ERROR,
        ):
            default_env.wait_for_start()

    def test_wait_for_start(self, default_env):
        log_lines = [b"Log lines"] * 10 + [b"Searching for files in path..."]
        default_env.get_container = get_container_logs_mock(log_lines)
        default_env.wait_for_start()


def get_db_container_mock(exec_results, status="running"):
    container = mock.Mock()
    container.status = status
    container.exec_run = mock.Mock(side_effect=exec_results)
    container.logs = mock.Mock(return_value=b"FATAL: database logs")
    return container


NOT_READY = (2, b"127.0.0.1:5432 - no response")
READY = (0, b"127.0.0.1:5432 - accepting connections")


class TestWaitForDbStart:
    @pytest.fixture
    def mocked_sleep(self):
        with mock.patch("composer_local_dev.environment.time.sleep") as sleep:
            yield sleep

    def test_wait_for_db_start(self, mocked_sleep, default_env):
        container = get_db_container_mock([READY])
        default_env.get_container = mock.Mock(return_value=container)

        default_env.wait_for_db_start()

        container.exec_run.assert_called_once_with(
            constants.DB_READY_CHECK_COMMAND
        )
        mocked_sleep.assert_not_called()
        container.logs.assert_not_called()

    def test_wait_for_db_start_retries_until_ready(
        self, mocked_sleep, default_env
    ):
        container = get_db_container_mock([NOT_READY, NOT_READY, READY])
        default_env.get_container = mock.Mock(return_value=container)

        default_env.wait_for_db_start()

        assert container.exec_run.call_count == 3
        assert mocked_sleep.call_count == 2
        mocked_sleep.assert_called_with(
            constants.DB_READY_CHECK_INTERVAL_SECONDS
        )

    def test_wait_for_db_start_api_error_container_is_not_running(
        self, mocked_sleep, default_env
    ):
        container = get_db_container_mock(
            [docker_errors.APIError("container is not running"), READY]
        )
        default_env.get_container = mock.Mock(return_value=container)

        default_env.wait_for_db_start()

        assert container.exec_run.call_count == 2

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 1 + constants.OPERATION_TIMEOUT_SECONDS],
    )
    def test_wait_for_db_start_timeout(
        self, mocked_time, mocked_sleep, default_env
    ):
        container = get_db_container_mock([NOT_READY])
        default_env.get_container = mock.Mock(return_value=container)

        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match=f"Environment did not start in {constants.OPERATION_TIMEOUT_SECONDS} seconds.",
        ):
            default_env.wait_for_db_start()

        container.logs.assert_called_once_with(
            tail=constants.DB_LOGS_TAIL_LINES
        )

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 121],
    )
    def test_wait_for_db_start_custom_timeout(
        self, mocked_time, mocked_sleep, default_env
    ):
        container = get_db_container_mock([NOT_READY])
        default_env.get_container = mock.Mock(return_value=container)

        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match="Environment did not start in 120 seconds.",
        ):
            default_env.wait_for_db_start(timeout_seconds=120)

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[10, 131],
    )
    def test_wait_for_db_start_with_passed_start_time(
        self, mocked_time, mocked_sleep, default_env
    ):
        container = get_db_container_mock([NOT_READY])
        default_env.get_container = mock.Mock(return_value=container)

        with pytest.raises(
            errors.EnvironmentStartTimeoutError,
            match="Environment did not start in 120 seconds.",
        ):
            default_env.wait_for_db_start(timeout_seconds=120, start_time=1)

    @mock.patch(
        "composer_local_dev.environment.time.time",
        side_effect=[1, 1 + constants.OPERATION_TIMEOUT_SECONDS],
    )
    def test_wait_for_db_start_timeout_disabled(
        self, mocked_time, mocked_sleep, default_env
    ):
        container = get_db_container_mock([NOT_READY, READY])
        default_env.get_container = mock.Mock(return_value=container)

        default_env.wait_for_db_start(timeout_seconds=0)

        assert container.exec_run.call_count == 2

    def test_wait_for_db_start_failed(self, mocked_sleep, default_env):
        container = get_db_container_mock([READY], status="exited")
        default_env.get_container = mock.Mock(return_value=container)

        with pytest.raises(
            errors.EnvironmentStartError,
            match=constants.ENVIRONMENT_FAILED_TO_START_ERROR,
        ):
            default_env.wait_for_db_start()

        container.exec_run.assert_not_called()
        container.logs.assert_called_once_with(
            tail=constants.DB_LOGS_TAIL_LINES
        )

    def test_wait_for_db_start_failed_without_logs(
        self, mocked_sleep, default_env
    ):
        container = get_db_container_mock([READY], status="exited")
        container.logs.side_effect = docker_errors.APIError("no logs")
        default_env.get_container = mock.Mock(return_value=container)

        with pytest.raises(
            errors.EnvironmentStartError,
            match=constants.ENVIRONMENT_FAILED_TO_START_ERROR,
        ):
            default_env.wait_for_db_start()

    def test_get_host_port(self, default_env):
        exp_port = 1234
        container_mock = mock.Mock()
        container_mock.ports = {"8080/tcp": [{"HostPort": exp_port}]}
        default_env.get_container = mock.Mock(return_value=container_mock)
        port = default_env.get_host_port()
        assert exp_port == port

    def test_get_host_port_invalid(self, default_env):
        exp_port = 1235
        container_mock = mock.Mock()
        container_mock.ports = {"8080/tcp": []}
        default_env.get_container = mock.Mock(return_value=container_mock)
        default_env.port = exp_port
        port = default_env.get_host_port()
        assert exp_port == port


class TestLogs:
    BINARY_LOG_LINE = b"Log lines\nwith multiline\n"
    BINARY_LOG_LINE_LIST = [b"Log lines", b"with multiline"]
    EXPECTED_LINES = "Log lines\nwith multiline\n\n"
    EXPECTED_LINES_FOR_FOLLOW = "Log lines\nwith multiline\n"
    TEST_10_LINES_FOLLOW = (
        10,
        True,
        BINARY_LOG_LINE_LIST,
        EXPECTED_LINES_FOR_FOLLOW,
    )
    TEST_10_LINES_NOT_FOLLOW = (10, False, BINARY_LOG_LINE, EXPECTED_LINES)
    TEST_ALL_LINES_FOLLOW = (
        "all",
        True,
        BINARY_LOG_LINE_LIST,
        EXPECTED_LINES_FOR_FOLLOW,
    )
    TEST_ALL_LINES_NOT_FOLLOW = ("all", False, BINARY_LOG_LINE, EXPECTED_LINES)

    @pytest.mark.parametrize(
        "max_lines,follow,log_lines,expected_lines",
        [
            TEST_10_LINES_FOLLOW,
            TEST_10_LINES_NOT_FOLLOW,
            TEST_ALL_LINES_FOLLOW,
            TEST_ALL_LINES_NOT_FOLLOW,
        ],
    )
    def test_get_10_lines_follow(
        self, default_env, max_lines, follow, log_lines, expected_lines, capsys
    ):
        log_lines = [b"Log lines", b"with multiline"]
        expected_lines = "Log lines\nwith multiline\n"
        default_env.get_container = get_container_logs_mock(log_lines)
        default_env.logs(max_lines=10, follow=True)
        captured = capsys.readouterr()
        assert expected_lines == captured.out

    def test_container_not_running(self, default_env):
        default_env.docker_client.containers.get.side_effect = (
            docker_errors.NotFound("")
        )
        with pytest.raises(
            errors.EnvironmentNotRunningError,
            match=constants.ENV_NOT_RUNNING,
        ):
            default_env.logs(10, False)


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts(mocked_mount):
    path = pathlib.Path("path/dir")
    dags_path = "path/to/dags"
    plugins_path = "path/to/plugins"
    gcloud_path = "config/path"
    kubeconfig_path = "/kube/config"
    requirements = path / "requirements.txt"
    sqlite_db_path = path / "airflow.db"
    postgresql_data_path = path / "postgresql_data"
    postgresql_keep_path = path / ".keep"
    expected_mounts = [
        mock.call(
            source=str(requirements),
            target="/home/airflow/composer_requirements.txt",
            type="bind",
        ),
        mock.call(
            source=dags_path,
            target="/home/airflow/gcs/dags/",
            type="bind",
        ),
        mock.call(
            source=plugins_path,
            target="/home/airflow/gcs/plugins/",
            type="bind",
        ),
        mock.call(
            source=str(path / "data"),
            target="/home/airflow/gcs/data/",
            type="bind",
        ),
        mock.call(
            source=gcloud_path,
            target="/home/airflow/.config/gcloud",
            type="bind",
        ),
        mock.call(
            source=str(sqlite_db_path),
            target="/home/airflow/airflow/airflow.db",
            type="bind",
        ),
        mock.call(
            source=str(postgresql_data_path),
            target="/var/lib/postgresql/data",
            type="bind",
        ),
        mock.call(
            source=str(postgresql_keep_path),
            target="/home/airflow/airflow/.keep",
            type="bind",
        ),
        mock.call(
            source=kubeconfig_path,
            target="/home/airflow/.kube/config",
            type="bind",
        ),
    ]
    actual_mounts = environment.get_image_mounts(
        path,
        dags_path,
        plugins_path,
        gcloud_path,
        kubeconfig_path,
        requirements,
        {
            # There is no situation where we would specify both sqlite and
            # postgresql mounts, but this lets us test the logic for both
            # types of database driver at once.
            sqlite_db_path: "airflow/airflow.db",
            postgresql_data_path: "/var/lib/postgresql/data",
            postgresql_keep_path: "airflow/.keep",
        },
    )
    assert len(expected_mounts) == len(actual_mounts)
    mocked_mount.assert_has_calls(expected_mounts)


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_with_editable_dependencies(mocked_mount):
    path = pathlib.Path("path/dir")
    dags_path = "path/to/dags"
    plugins_path = "path/to/plugins"
    gcloud_path = "config/path"
    kubeconfig_path = "/kube/config"
    requirements = path / "requirements.txt"
    sqlite_db_path = path / "airflow.db"
    postgresql_data_path = path / "postgresql_data"
    postgresql_keep_path = path / ".keep"
    editable_dependencies = ["/tmp/my_local_pkg", "/tmp/another_pkg"]
    expected_mounts = [
        mock.call(
            source=str(requirements),
            target="/home/airflow/composer_requirements.txt",
            type="bind",
        ),
        mock.call(
            source=dags_path,
            target="/home/airflow/gcs/dags/",
            type="bind",
        ),
        mock.call(
            source=plugins_path,
            target="/home/airflow/gcs/plugins/",
            type="bind",
        ),
        mock.call(
            source=str(path / "data"),
            target="/home/airflow/gcs/data/",
            type="bind",
        ),
        mock.call(
            source=gcloud_path,
            target="/home/airflow/.config/gcloud",
            type="bind",
        ),
        mock.call(
            source=str(sqlite_db_path),
            target="/home/airflow/airflow/airflow.db",
            type="bind",
        ),
        mock.call(
            source=str(postgresql_data_path),
            target="/var/lib/postgresql/data",
            type="bind",
        ),
        mock.call(
            source=str(postgresql_keep_path),
            target="/home/airflow/airflow/.keep",
            type="bind",
        ),
        mock.call(
            source=kubeconfig_path,
            target="/home/airflow/.kube/config",
            type="bind",
        ),
        mock.call(
            source="/tmp/my_local_pkg",
            target="/home/airflow/editable_deps/0_my_local_pkg",
            type="bind",
        ),
        mock.call(
            source="/tmp/another_pkg",
            target="/home/airflow/editable_deps/1_another_pkg",
            type="bind",
        ),
    ]
    actual_mounts = environment.get_image_mounts(
        path,
        dags_path,
        plugins_path,
        gcloud_path,
        kubeconfig_path,
        requirements,
        {
            sqlite_db_path: "airflow/airflow.db",
            postgresql_data_path: "/var/lib/postgresql/data",
            postgresql_keep_path: "airflow/.keep",
        },
        editable_dependencies=editable_dependencies,
    )
    assert len(expected_mounts) == len(actual_mounts)
    mocked_mount.assert_has_calls(expected_mounts)


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_with_constraints(mocked_mount):
    path = pathlib.Path("path/dir")
    constraints = path / "constraints.txt"
    actual_mounts = environment.get_image_mounts(
        path,
        "path/to/dags",
        "path/to/plugins",
        "config/path",
        None,
        path / "requirements.txt",
        {},
        constraints=constraints,
    )
    # requirements, dags, plugins, data, gcloud config and constraints
    assert len(actual_mounts) == 6
    mocked_mount.assert_any_call(
        source=str(constraints),
        target="/home/airflow/composer_constraints.txt",
        type="bind",
    )


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_with_custom_data_path(mocked_mount):
    path = pathlib.Path("path/dir")
    dags_path = "path/to/dags"
    plugins_path = "path/to/plugins"
    data_path = "custom/path/to/data"
    gcloud_path = "config/path"
    kubeconfig_path = "/kube/config"
    requirements = path / "requirements.txt"
    environment.get_image_mounts(
        path,
        dags_path,
        plugins_path,
        gcloud_path,
        kubeconfig_path,
        requirements,
        {},
        data_path,
    )
    # Explicit data_path is mounted to the gcs/data target ...
    mocked_mount.assert_any_call(
        source=data_path,
        target="/home/airflow/gcs/data/",
        type="bind",
    )
    # ... and the default <env_dir>/data fallback is NOT used.
    assert (
        mock.call(
            source=str(path / "data"),
            target="/home/airflow/gcs/data/",
            type="bind",
        )
        not in mocked_mount.mock_calls
    )


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_with_certificates(mocked_mount, tmp_path):
    certs_dir = tmp_path / "certificates"
    certs_dir.mkdir()
    requirements = tmp_path / "requirements.txt"
    environment.get_image_mounts(
        tmp_path,
        "path/to/dags",
        "path/to/plugins",
        "config/path",
        "/kube",
        requirements,
        {},
    )
    mocked_mount.assert_any_call(
        source=str(certs_dir),
        target="/home/airflow/certificates",
        type="bind",
    )


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_with_pip_config(mocked_mount, tmp_path):
    pip_config = tmp_path / "pip.conf"
    pip_config.write_text("[global]\nindex-url = https://example.com/simple/\n")
    environment.get_image_mounts(
        tmp_path,
        "path/to/dags",
        "path/to/plugins",
        "config/path",
        "/kube",
        tmp_path / "requirements.txt",
        {},
    )
    mocked_mount.assert_any_call(
        source=str(pip_config),
        target="/home/airflow/composer_pip.conf",
        type="bind",
    )


@mock.patch("composer_local_dev.environment.docker.types.Mount", autospec=True)
def test_get_image_mounts_without_pip_config(mocked_mount, tmp_path):
    environment.get_image_mounts(
        tmp_path,
        "path/to/dags",
        "path/to/plugins",
        "config/path",
        "/kube",
        tmp_path / "requirements.txt",
        {},
    )
    targets = [call.kwargs["target"] for call in mocked_mount.call_args_list]
    assert "/home/airflow/composer_pip.conf" not in targets


@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_software_config_from_environment_api_error(mocked_service):
    error_msg = "Foo error"
    mock_get_environment = mock.Mock()
    mock_get_environment.get_environment.side_effect = (
        api_exception.GoogleAPIError(error_msg)
    )
    mocked_service.EnvironmentsClient.return_value = mock_get_environment
    with pytest.raises(
        errors.ComposerCliError,
        match=constants.COMPOSER_SOFTWARE_CONFIG_API_ERROR.format(
            err=error_msg
        ),
    ):
        environment.get_software_config_from_environment("", "", "")


def test_parse_pip_list_output():
    lines = [
        "apache-airflow==2.10.5+composer",
        "google-cloud-storage==2.19.0",
        "my_local.pkg==0.1.0",
        "",
        "[notice] A new release of pip is available: 24.0 -> 26.3",
        "WARNING: Some warning",
    ]
    assert environment.parse_pip_list_output(lines) == [
        "apache-airflow==2.10.5+composer",
        "google-cloud-storage==2.19.0",
        "my_local.pkg==0.1.0",
    ]


def _poll_response(lines, output_end, exit_code=0, error=""):
    return mock.Mock(
        output=[
            mock.Mock(line_number=number, content=content)
            for number, content in lines
        ],
        output_end=output_end,
        exit_info=mock.Mock(exit_code=exit_code, error=error),
    )


@mock.patch("composer_local_dev.environment.time.sleep")
@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_installed_packages_from_environment(mocked_service, mocked_sleep):
    client = mocked_service.EnvironmentsClient.return_value
    client.execute_airflow_command.return_value = mock.Mock(
        error="", execution_id="exec-id", pod="worker", pod_namespace="ns"
    )
    client.poll_airflow_command.side_effect = [
        _poll_response([], output_end=False),
        _poll_response(
            [(1, "absl-py==2.4.0"), (2, "agate==1.9.1")],
            output_end=False,
        ),
        _poll_response([(3, "requests==2.32.0")], output_end=True),
    ]

    constraints = environment.get_installed_packages_from_environment(
        "project", "location", "env"
    )

    assert constraints == [
        "absl-py==2.4.0",
        "agate==1.9.1",
        "requests==2.32.0",
    ]
    name = "projects/project/locations/location/environments/env"
    mocked_service.ExecuteAirflowCommandRequest.assert_called_once_with(
        environment=name,
        command=constants.LIST_PACKAGES_COMMAND,
        subcommand=constants.LIST_PACKAGES_SUBCOMMAND,
        parameters=["--format", "freeze"],
    )
    # Polling continues from the line after the last received one.
    assert [
        call.kwargs["next_line_number"]
        for call in mocked_service.PollAirflowCommandRequest.call_args_list
    ] == [1, 1, 3]
    # The command starts asynchronously, so every poll, including the first
    # one, is preceded by a sleep.
    assert mocked_sleep.call_count == 3
    mocked_sleep.assert_called_with(
        constants.LIST_PACKAGES_POLL_INTERVAL_SECONDS
    )


@mock.patch("composer_local_dev.environment.time.sleep")
@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_installed_packages_from_environment_unsorted_lines(
    mocked_service, mocked_sleep
):
    client = mocked_service.EnvironmentsClient.return_value
    client.execute_airflow_command.return_value = mock.Mock(error="")
    client.poll_airflow_command.side_effect = [
        _poll_response(
            [(2, "agate==1.9.1"), (1, "absl-py==2.4.0")], output_end=False
        ),
        _poll_response([(3, "requests==2.32.0")], output_end=True),
    ]

    constraints = environment.get_installed_packages_from_environment(
        "project", "location", "env"
    )

    assert constraints == [
        "absl-py==2.4.0",
        "agate==1.9.1",
        "requests==2.32.0",
    ]
    assert [
        call.kwargs["next_line_number"]
        for call in mocked_service.PollAirflowCommandRequest.call_args_list
    ] == [1, 3]


@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_installed_packages_from_environment_execute_error(mocked_service):
    client = mocked_service.EnvironmentsClient.return_value
    client.execute_airflow_command.return_value = mock.Mock(error="Foo error")
    with pytest.raises(errors.ListPackagesError, match="Foo error"):
        environment.get_installed_packages_from_environment("p", "l", "e")
    client.poll_airflow_command.assert_not_called()


@mock.patch("composer_local_dev.environment.time.sleep")
@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_installed_packages_from_environment_exit_code(
    mocked_service, mocked_sleep
):
    client = mocked_service.EnvironmentsClient.return_value
    client.execute_airflow_command.return_value = mock.Mock(error="")
    client.poll_airflow_command.return_value = _poll_response(
        [], output_end=True, exit_code=1, error="pip failed"
    )
    with pytest.raises(errors.ListPackagesError, match="pip failed"):
        environment.get_installed_packages_from_environment("p", "l", "e")


@mock.patch("composer_local_dev.environment.time.sleep")
@mock.patch(
    "composer_local_dev.environment.timeout_occurred", return_value=True
)
@mock.patch("composer_local_dev.environment.service_v1", autospec=True)
def test_get_installed_packages_from_environment_timeout(
    mocked_service, mocked_timeout, mocked_sleep
):
    client = mocked_service.EnvironmentsClient.return_value
    client.execute_airflow_command.return_value = mock.Mock(error="")
    client.poll_airflow_command.return_value = _poll_response(
        [], output_end=False
    )
    with pytest.raises(
        errors.ListPackagesError,
        match=constants.LIST_PACKAGES_TIMEOUT_ERROR.format(
            seconds=constants.LIST_PACKAGES_TIMEOUT_SECONDS
        ),
    ):
        environment.get_installed_packages_from_environment("p", "l", "e")


@mock.patch(
    "composer_local_dev.environment.get_installed_packages_from_environment"
)
def test_get_constraints_from_source_environment(mocked_list):
    mocked_list.return_value = ["requests==2.32.0"]
    assert environment.get_constraints_from_source_environment(
        "project", "location", "env"
    ) == ["requests==2.32.0"]
    mocked_list.assert_called_once_with("project", "location", "env")


@pytest.mark.parametrize(
    "error",
    [
        api_exception.PermissionDenied("Foo error"),
        auth_exception.DefaultCredentialsError("Foo error"),
        errors.ListPackagesError("Foo error"),
    ],
)
@mock.patch("composer_local_dev.environment.console.get_console")
@mock.patch(
    "composer_local_dev.environment.get_installed_packages_from_environment"
)
def test_get_constraints_from_source_environment_error(
    mocked_list, mocked_console, error
):
    mocked_list.side_effect = error
    constraints = environment.get_constraints_from_source_environment(
        "project", "location", "env"
    )
    # Creating the environment continues with empty constraints.
    assert constraints == []
    print_call = mocked_console.return_value.print.call_args
    printed = print_call.args[0]
    assert "Foo error" in printed
    assert (
        "gcloud composer environments list-packages env "
        "--location location --project project"
    ) in printed
    assert constants.ADD_DEBUG_ON_ERROR_INFO.strip() not in printed
    assert print_call.kwargs["markup"] is False


@mock.patch(
    "composer_local_dev.environment.get_installed_packages_from_environment",
    side_effect=errors.ListPackagesError("[notice] pip failed"),
)
def test_get_constraints_from_source_environment_error_with_brackets(
    mocked_list,
):
    test_console = rich_console.Console(record=True, width=200)
    with mock.patch(
        "composer_local_dev.environment.console.get_console",
        return_value=test_console,
    ):
        environment.get_constraints_from_source_environment(
            "project", "location", "env"
        )
    # Square brackets in the error are not treated as Rich markup.
    assert "[notice] pip failed" in test_console.export_text()


class TestGetContainer:
    def get_container(self, default_env):
        default_env


class TestGetImageVersion:
    def test_get_image_version_container_missing(self):
        image_version_in_config = "composer-2.0.8-airflow-2.2.30"
        env = mock.Mock()
        env.image_version = image_version_in_config
        env.get_container = mock.Mock(
            side_effect=errors.EnvironmentNotRunningError
        )
        assert image_version_in_config == environment.get_image_version(env)

    def test_get_image_version_no_tags(self):
        image_version_in_config = "composer-2.0.8-airflow-2.2.30"
        env = mock.Mock()
        env.image_version = image_version_in_config
        container = mock.Mock()
        container.image = mock.Mock()
        container.image.tags = []
        env.get_container = mock.Mock(return_value=container)
        assert image_version_in_config == environment.get_image_version(env)

    def test_get_image_version(self):
        image_version_in_config = "composer-2.0.8-airflow-2.2.30"
        image_version_in_container = "composer-2.0.8-airflow-2.2.3"
        expected_image_version = "composer-2.0.8-airflow-2.2.30"
        tag = f"container-name:{image_version_in_container}"
        env = mock.Mock()
        env.image_version = image_version_in_config
        container = mock.Mock()
        container.image = mock.Mock()
        container.image.tags = [tag]
        env.get_container = mock.Mock(return_value=container)
        assert expected_image_version == environment.get_image_version(env)


class TestEnvironmentConfig:
    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    @pytest.mark.parametrize(
        "config, error",
        [
            ({}, "composer_project_id"),
            ({"composer_project_id": ""}, "composer_image_version"),
        ],
    )
    def test_from_config_missing_keys(
        self, mocked_load_conf, tmp_path, config, error
    ):
        mocked_load_conf.return_value = config
        exp_error = (
            constants.MISSING_REQUIRED_PARAM_ERROR.format(param=error)
            + constants.ADD_DEBUG_ON_ERROR_INFO
        )
        with pytest.raises(
            errors.MissingRequiredParameterError, match=exp_error
        ):
            environment.EnvironmentConfig(tmp_path, None, None)

    def test_invalid_config(self):
        env_dir = (
            TEST_DATA_DIR / "one_env" / "composer" / "example_env"
        ).resolve()
        config_path = env_dir / "config.json"
        exp_error = constants.INVALID_CONFIGURATION_FILE_ERROR.format(
            config_path=config_path, error=""
        )
        with (
            pytest.raises(errors.FailedToParseConfigError) as err,
            working_directory(env_dir),
        ):
            environment.EnvironmentConfig(env_dir, None, None)
            assert str(err) == exp_error

    def test_missing_config(self):
        env_dir = (TEST_DATA_DIR / "missing_composer").resolve()
        exp_error = f"Configuration file '{env_dir / 'config.json'}' not found."
        with (
            pytest.raises(errors.ComposerCliError) as err,
            working_directory(env_dir),
        ):
            environment.EnvironmentConfig(env_dir, None, None)
            assert str(err) == exp_error

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    @pytest.mark.parametrize(
        "param, value", [("dag_dir_list_interval", "abc"), ("port", "abc")]
    )
    def test_param_invalid_int(self, mocked_load_conf, tmp_path, param, value):
        valid_config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "plugins_path": "/plugins/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "db_port": 25432,
        }
        valid_config[param] = value
        mocked_load_conf.return_value = valid_config
        exp_error = constants.INVALID_INT_VALUE_ERROR.format(
            param_name=param, value=value
        )
        with pytest.raises(errors.FailedToParseConfigParamIntError) as err:
            environment.EnvironmentConfig(tmp_path, None, None)
            assert str(err) == exp_error

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    @pytest.mark.parametrize(
        "param, value, allowed_range",
        [
            ("dag_dir_list_interval", -1, "x>=0"),
            ("port", "8000000", "0<=x<=65536"),
        ],
    )
    def test_param_invalid_int_range(
        self, mocked_load_conf, tmp_path, param, value, allowed_range
    ):
        valid_config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "db_port": 25432,
        }
        valid_config[param] = value
        mocked_load_conf.return_value = valid_config
        exp_error = constants.INVALID_INT_RANGE_VALUE_ERROR.format(
            param_name=param, value=value, allowed_range=allowed_range
        )
        with pytest.raises(errors.FailedToParseConfigParamIntRangeError) as err:
            environment.EnvironmentConfig(tmp_path, None, None)
            assert str(err) == exp_error

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    @pytest.mark.parametrize(
        "value, expected_cpu_count",
        [
            (None, None),
            # Environments created by the earlier versions store a string
            ("4", 4.0),
            (1.5, 1.5),
            (0, 0.0),
        ],
    )
    def test_cpu_count(
        self, mocked_load_conf, tmp_path, value, expected_cpu_count
    ):
        config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "plugins_path": "/plugins/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "db_port": 25432,
            "cpu_count": value,
        }
        mocked_load_conf.return_value = config
        env_config = environment.EnvironmentConfig(tmp_path, None, None)
        assert env_config.cpu_count == expected_cpu_count

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    @pytest.mark.parametrize("value", ["abc", -1, "nan"])
    def test_cpu_count_invalid(self, mocked_load_conf, tmp_path, value):
        config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "plugins_path": "/plugins/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "db_port": 25432,
            "cpu_count": value,
        }
        mocked_load_conf.return_value = config
        exp_error = constants.INVALID_CPU_LIMIT_VALUE_ERROR.format(value=value)
        with pytest.raises(
            errors.InvalidCpuLimitError, match=re.escape(exp_error)
        ):
            environment.EnvironmentConfig(tmp_path, None, None)

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    def test_data_path_from_config(self, mocked_load_conf, tmp_path):
        config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "plugins_path": "/plugins/",
            "data_path": "/custom/data/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "database_engine": "postgresql",
        }
        mocked_load_conf.return_value = config
        env_config = environment.EnvironmentConfig(tmp_path, None, None)
        assert env_config.data_path == "/custom/data/"

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    def test_data_path_defaults_when_missing(self, mocked_load_conf, tmp_path):
        # Backwards compatibility: configs without a data_path fall back to
        # the 'data' directory inside the environment directory.
        config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "plugins_path": "/plugins/",
            "dag_dir_list_interval": 10,
            "port": 8080,
            "database_engine": "postgresql",
        }
        mocked_load_conf.return_value = config
        env_config = environment.EnvironmentConfig(tmp_path, None, None)
        assert env_config.data_path == str((tmp_path / "data").resolve())

    @mock.patch(
        "composer_local_dev.environment.EnvironmentConfig.load_configuration_from_file"
    )
    def test_database_engine_defaults_when_missing(
        self, mocked_load_conf, tmp_path
    ):
        config = {
            "composer_image_version": "composer-2.0.25-airflow-2.2.5",
            "composer_location": "us-central1",
            "composer_project_id": "project",
            "dags_path": "/dags/",
            "dag_dir_list_interval": 10,
            "port": 8080,
        }
        mocked_load_conf.return_value = config
        env_config = environment.EnvironmentConfig(tmp_path, None, None)
        assert env_config.database_engine == constants.DatabaseEngine.postgresql
