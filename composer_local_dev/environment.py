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

import getpass
import hashlib
import io
import json
import logging
import math
import os
import pathlib
import platform
import re
import tarfile
import time
import warnings
from functools import cached_property
from typing import Dict, List, Optional, Tuple

import docker
from docker import errors as docker_errors
from docker.types import Mount
from google.api_core import exceptions as api_exception
from google.auth import exceptions as auth_exception
from google.cloud import artifactregistry_v1
from google.cloud.orchestration.airflow import service_v1

from composer_local_dev import console, constants, errors, files, utils

LOG = logging.getLogger(__name__)
DOCKER_FILES = pathlib.Path(__file__).parent / "docker_files"
# Valid Python package name (PEP 508).
PACKAGE_NAME_PATTERN = r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?"


def timeout_occurred(
    start_time: float, timeout_seconds: Optional[int] = None
) -> bool:
    """Returns whether elapsed time since start_time exceeds timeout_seconds."""
    if timeout_seconds is None:
        timeout_seconds = constants.OPERATION_TIMEOUT_SECONDS
    if timeout_seconds <= 0:
        return False
    return time.time() - start_time >= timeout_seconds


def get_image_mounts(
    env_path: pathlib.Path,
    dags_path: str,
    plugins_path: str,
    gcloud_config_path: str,
    kube_config_path: Optional[str],
    requirements: pathlib.Path,
    database_mounts: Dict[pathlib.Path, str],
    data_path: Optional[str] = None,
    editable_dependencies: Optional[List[str]] = None,
    constraints: Optional[pathlib.Path] = None,
) -> List[docker.types.Mount]:
    """
    Return list of docker volumes to be mounted inside container.
    Following paths are mounted:
     - requirements for python packages to be installed
     - dags, plugins and data for paths which contains dags, plugins and data
     - gcloud_config_path which contains user credentials to gcloud
     - kube_config_path which contains user cluster credentials for K8S [Optional]
     - environment airflow sqlite db file location
     - database_mounts which contains the path for database mounts
     - data_path which contains the path for data [Optional]
     - constraints for pip constraints applied when installing python
       packages [Optional]
     - pip.conf with pip configuration, for example, for installing packages
       from a private repository [Optional]
    """
    # Backwards compatibility: when no explicit data_path is given, the data
    # directory lives inside the environment directory (the original behaviour).
    data_path = data_path if data_path is not None else env_path / "data"
    mount_paths = {
        requirements: "composer_requirements.txt",
        dags_path: "gcs/dags/",
        plugins_path: "gcs/plugins/",
        data_path: "gcs/data/",
        gcloud_config_path: ".config/gcloud",
        **database_mounts,
    }
    # Add kube_config_path only if it's provided
    if kube_config_path:
        mount_paths[kube_config_path] = ".kube/config"
    if constraints:
        mount_paths[constraints] = "composer_constraints.txt"
    if editable_dependencies:
        for i, dep in enumerate(editable_dependencies):
            mount_paths[dep] = f"editable_deps/{i}_{pathlib.Path(dep).name}"
    certificates_path = env_path / "certificates"
    if certificates_path.is_dir():
        mount_paths[certificates_path] = "certificates"
    pip_config_path = env_path / "pip.conf"
    if pip_config_path.is_file():
        mount_paths[pip_config_path] = "composer_pip.conf"
    return [
        docker.types.Mount(
            source=str(source),
            # If target is absolute path, use it as is.
            # Otherwise, prepend AIRFLOW_HOME to the target.
            target=(
                target
                if target.startswith("/")
                else f"{constants.AIRFLOW_HOME}/{target}"
            ),
            type="bind",
        )
        for source, target in mount_paths.items()
    ]


def parse_env_variable(
    line: str, env_file_path: pathlib.Path
) -> Tuple[str, str]:
    """Parse line in format of key=value and return (key, value) tuple."""
    try:
        key, value = line.split("=", maxsplit=1)
    except ValueError:
        raise errors.FailedToParseVariablesError(env_file_path, line)
    return key.strip(), value.strip()


def load_environment_variables(env_dir_path: pathlib.Path) -> Dict:
    """
    Load environment variable to be sourced in the local Composer environment.
    Raises an error if the variables.env file does not exist
    in the ``env_dir_path``.
    Args:
        env_dir_path (pathlib.Path): Path to the local composer environment.

    Returns:
        Dict:
            Environment variables.
    """
    env_file_path = env_dir_path / "variables.env"
    LOG.info("Loading environment variables from %s", env_file_path)
    if not env_file_path.is_file():
        raise errors.ComposerCliError(
            f"Environment variables file '{env_file_path}' not found."
        )
    env_vars = dict()
    with open(env_file_path) as fp:
        for line in fp:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, value = parse_env_variable(line, env_file_path)
            if key in constants.NOT_MODIFIABLE_ENVIRONMENT_VARIABLES:
                LOG.warning(
                    "'%s' environment variable cannot be set "
                    "and will be ignored.",
                    key,
                )
            elif key in constants.STRICT_ENVIRONMENT_VARIABLES:
                possible_values = constants.STRICT_ENVIRONMENT_VARIABLES[key]
                if value not in possible_values:
                    LOG.warning(
                        "'%s' environment variable can be set "
                        "to the one of the following values: '%s'",
                        key,
                        ",".join(possible_values),
                    )
                else:
                    env_vars[key] = value
            else:
                env_vars[key] = value
    return env_vars


def filter_not_modifiable_env_vars(env_vars: Dict) -> Dict:
    """
    Filter out environment variables that cannot be modified by user.
    """
    filtered_env_vars = dict()
    for key, val in env_vars.items():
        if key in constants.NOT_MODIFIABLE_ENVIRONMENT_VARIABLES:
            LOG.warning(
                "'%s' environment variable cannot be set and will be ignored.",
                key,
            )
        elif key in constants.STRICT_ENVIRONMENT_VARIABLES:
            possible_values = constants.STRICT_ENVIRONMENT_VARIABLES[key]
            if val not in possible_values:
                LOG.warning(
                    "'%s' environment variable can be set "
                    "to the one of the following values: '%s'",
                    key,
                    ",".join(possible_values),
                )
            else:
                env_vars[key] = val
        else:
            filtered_env_vars[key] = val
    return filtered_env_vars


def get_software_config_from_environment(
    project: str, location: str, environment: str
):
    """Get software configuration from the Composer environment.

    Args:
        project (str): Composer GCP Project ID.
        location (str): Location of the Composer environment.
        environment (str): Composer environment name.

    Returns:
        SoftwareConfig: Software configuration of the Composer environment.
    """
    LOG.info("Getting Cloud Composer environment configuration.")
    client = service_v1.EnvironmentsClient()

    name = f"projects/{project}/locations/{location}/environments/{environment}"
    request = service_v1.GetEnvironmentRequest(name=name)
    LOG.debug(f"GetEnvironmentRequest: %s", request)

    try:
        response = client.get_environment(request=request)
    except api_exception.GoogleAPIError as err:
        raise errors.ComposerCliError(
            constants.COMPOSER_SOFTWARE_CONFIG_API_ERROR.format(err=str(err))
        )
    LOG.debug(f"GetEnvironmentResponse: %s", response)
    return response.config.software_config


def parse_pip_list_output(lines: List[str]) -> List[str]:
    """Get pip constraints from `pip list --format freeze` output.

    The output is already in the `name==version` format. Lines that don't
    describe a package (for example, pip notices) are skipped.
    """
    constraint_pattern = rf"{PACKAGE_NAME_PATTERN}==\S+"
    return [
        line.strip()
        for line in lines
        if re.fullmatch(constraint_pattern, line.strip())
    ]


def get_installed_packages_from_environment(
    project: str, location: str, environment: str
) -> List[str]:
    """Get pip constraints for packages installed in the Composer environment.

    Runs `pip list --format freeze` on a worker of the environment through the
    Composer API, the same way as `gcloud composer environments list-packages`.

    Args:
        project (str): Composer GCP Project ID.
        location (str): Location of the Composer environment.
        environment (str): Composer environment name.

    Returns:
        List[str]: Installed packages in `name==version` format.
    """
    LOG.info("Listing PyPI packages installed in Cloud Composer environment.")
    client = service_v1.EnvironmentsClient()
    name = f"projects/{project}/locations/{location}/environments/{environment}"
    execute_request = service_v1.ExecuteAirflowCommandRequest(
        environment=name,
        command=constants.LIST_PACKAGES_COMMAND,
        subcommand=constants.LIST_PACKAGES_SUBCOMMAND,
        parameters=constants.LIST_PACKAGES_PARAMETERS,
    )
    LOG.debug("ExecuteAirflowCommandRequest: %s", execute_request)
    execution = client.execute_airflow_command(request=execute_request)
    LOG.debug("ExecuteAirflowCommandResponse: %s", execution)
    if execution.error:
        raise errors.ListPackagesError(execution.error)

    output = []
    next_line_number = 1
    start_time = time.time()
    while True:
        # The command starts asynchronously, so wait before each poll, the
        # same as `gcloud composer environments list-packages`.
        time.sleep(constants.LIST_PACKAGES_POLL_INTERVAL_SECONDS)
        poll_request = service_v1.PollAirflowCommandRequest(
            environment=name,
            execution_id=execution.execution_id,
            pod=execution.pod,
            pod_namespace=execution.pod_namespace,
            next_line_number=next_line_number,
        )
        LOG.debug("PollAirflowCommandRequest: %s", poll_request)
        poll = client.poll_airflow_command(request=poll_request)
        LOG.debug("PollAirflowCommandResponse: %s", poll)
        # Lines in a response aren't guaranteed to be sorted, so sort them,
        # the same as `gcloud composer environments list-packages`.
        lines = sorted(poll.output, key=lambda line: line.line_number)
        output.extend(line.content for line in lines)
        if lines:
            next_line_number = lines[-1].line_number + 1
        if poll.output_end:
            break
        if timeout_occurred(
            start_time, constants.LIST_PACKAGES_TIMEOUT_SECONDS
        ):
            raise errors.ListPackagesError(
                constants.LIST_PACKAGES_TIMEOUT_ERROR.format(
                    seconds=constants.LIST_PACKAGES_TIMEOUT_SECONDS
                )
            )

    if poll.exit_info.exit_code:
        raise errors.ListPackagesError(
            poll.exit_info.error
            or f"command exited with code {poll.exit_info.exit_code}"
        )
    return parse_pip_list_output(output)


def get_constraints_from_source_environment(
    project: str, location: str, environment: str
) -> List[str]:
    """Get pip constraints for packages installed in the Composer environment.

    Listing packages requires a running environment and permissions to run
    Airflow commands, so a failure doesn't stop creating the local
    environment: a warning is printed and no constraints are returned.
    """
    try:
        with console.get_console().status(constants.LIST_PACKAGES_MSG):
            return get_installed_packages_from_environment(
                project, location, environment
            )
    except (
        api_exception.GoogleAPIError,
        auth_exception.GoogleAuthError,
        errors.ListPackagesError,
    ) as err:
        LOG.debug("Failed to list PyPI packages.", exc_info=True)
        # Error messages can contain square brackets, so they must not be
        # parsed as Rich markup.
        console.get_console().print(
            constants.LIST_PACKAGES_FAILED_WARN.format(
                err=err,
                environment=environment,
                location=location,
                project=project,
            ),
            markup=False,
        )
        return []


def parse_airflow_override_to_env_var(airflow_override: str) -> str:
    """
    Parse airflow override variable name in format of section-key to
    AIRFLOW__SECTION__KEY.
    """
    section, key = airflow_override.split("-", maxsplit=1)
    return f"AIRFLOW__{section.upper()}__{key.upper()}"


def get_airflow_overrides(software_config):
    """
    Returns dictionary with environment variable names and
    their values mapped from Airflow overrides in Composer Software Config.
    """
    return {
        parse_airflow_override_to_env_var(k): v
        for k, v in software_config.airflow_config_overrides.items()
    }


def get_env_variables(software_config):
    """
    Returns dictionary with environment variable names (with unset values)
    mapped from Airflow environment variables in Composer Software Config.
    """
    return {k: "" for k, _ in software_config.env_variables.items()}


def assert_image_is_supported(image_version: str):
    """Asserts that image version is supported.

    Raises if the image is not supported.
    Args:
        image_version: Image version in format of 'composer-x.y.z-airflow-a.b.c-[build.d]'
    """
    if not utils.is_image_version_supported(image_version):
        raise errors.ImageNotSupportedError(image_version=image_version)


def assert_image_exists(image_version: str):
    """Asserts that image version exists.

    Raises if the image does not exist.
    Warns if the API error occurs, or we cannot access to Artifact Registry.
    Args:
        image_version: Image version in format of 'composer-x.y.z-airflow-a.b.c'
    """
    airflow_v, composer_v = utils.get_airflow_composer_versions(image_version)
    image_tag = utils.get_image_version_tag(airflow_v, composer_v)
    dashed_airflow_v = airflow_v.replace(".", "-").split("-build")[0]
    LOG.info("Asserting that %s composer image version exists", image_tag)
    image_url = constants.ARTIFACT_REGISTRY_IMAGE_URL.format(
        dashed_airflow_v=dashed_airflow_v,
        composer_v=composer_v,
        image_tag=image_tag,
    )
    client = artifactregistry_v1.ArtifactRegistryClient()
    request = artifactregistry_v1.GetTagRequest(name=image_url)
    LOG.debug(f"GetTagRequest for %s: %s", image_tag, str(request))
    try:
        client.get_tag(request=request)
    except api_exception.NotFound:
        raise errors.ImageNotFoundError(image_version=image_tag) from None
    except api_exception.PermissionDenied:
        warnings.warn(
            constants.IMAGE_TAG_PERMISSION_DENIED_WARN.format(
                image_tag=image_tag
            )
        )
    except (
        auth_exception.GoogleAuthError,
        api_exception.GoogleAPIError,
    ) as err:
        raise errors.InvalidAuthError(err)


def get_docker_image_tag_from_image_version(image_version: str) -> str:
    """
    Parse image version to Airflow and Composer versions and return image tag
    with those versions if it exists.

    Args:
        image_version: Image version in format of 'composer-x.y.z-airflow-a.b.c'

    Returns:
        Composer image tag in Artifact Registry
    """
    airflow_v, composer_v = utils.get_airflow_composer_versions(image_version)
    dashed_airflow_v = airflow_v.replace(".", "-").split("-build")[0]
    image_tag = utils.get_image_version_tag(airflow_v, composer_v)
    return constants.DOCKER_REGISTRY_IMAGE_TAG.format(
        dashed_airflow_v=dashed_airflow_v,
        composer_v=composer_v,
        image_tag=image_tag,
    )


def is_mount_permission_error(error: docker_errors.APIError) -> bool:
    """Checks if error is possibly a Docker mount permission error."""
    return (
        error.is_client_error()
        and error.response.status_code == constants.BAD_REQUEST_ERROR_CODE
        and "invalid mount config" in error.explanation
    )


def copy_to_container(container, src: pathlib.Path) -> None:
    """Copy entrypoint file to Docker container."""
    logging.debug("Copying entrypoint file to Docker container.")
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w|") as tar, open(src, "rb") as f:
        info = tar.gettarinfo(fileobj=f)
        info.name = src.name
        tar.addfile(info, f)
    container.put_archive(constants.AIRFLOW_HOME, stream.getvalue())


class EnvironmentStatus:
    def __init__(self, name: str, version: str, status: str):
        self.name = name
        self.version = version
        self.status = status.capitalize()


def get_image_version(env):
    """
    Return environment image version.
    """

    return env.image_version


def get_environments_status(
    envs: List[pathlib.Path],
) -> List[EnvironmentStatus]:
    """Get list of environment statuses."""
    environments_status = []
    for env_path in envs:
        try:
            env = Environment.load_from_config(env_path, None, None)
            env_status = env.status()
            image_version = get_image_version(env)
        except errors.InvalidConfigurationError:
            env_status = "Could not parse the config"
            image_version = "x"
        environment_status = EnvironmentStatus(
            env_path.name, image_version, env_status
        )
        environments_status.append(environment_status)
    return environments_status


class EnvironmentConfig:
    def __init__(
        self,
        env_dir_path: pathlib.Path,
        port: Optional[int],
        db_port: Optional[int],
    ):
        self.env_dir_path = env_dir_path
        self.config = self.load_configuration_from_file()
        self.project_id = self.get_str_param("composer_project_id")
        self.image_version = self.get_str_param("composer_image_version")
        self.location = self.get_str_param("composer_location")
        self.dags_path = self.get_str_param("dags_path")
        self.memory_limit = self.config.get("memory_limit") or None
        self.cpu_count = self.parse_cpu_count()
        # Backwards compatibility: don't fail on missing plugins_path
        if "plugins_path" in self.config:
            self.plugins_path = self.get_str_param("plugins_path")
        else:
            self.plugins_path = files.resolve_plugins_path(None, env_dir_path)
        # Backwards compatibility: don't fail on missing data_path
        if "data_path" in self.config:
            self.data_path = self.get_str_param("data_path")
        else:
            self.data_path = files.resolve_data_path(None, env_dir_path)
        self.dag_dir_list_interval = self.parse_int_param(
            "dag_dir_list_interval", allowed_range=(0,)
        )

        self.port = (
            port
            if port is not None
            else self.parse_int_param("port", allowed_range=(0, 65536))
        )

        if db_port is not None:
            self.db_port = db_port
        else:
            if self.config.get("db_port") is not None:
                self.db_port = self.parse_int_param(
                    "db_port", allowed_range=(0, 65536)
                )
            else:
                self.db_port = constants.DEFAULT_DB_PORT

        # Backwards compatibility: don't fail on missing database_engine
        self.database_engine = self.config.get(
            "database_engine", constants.DatabaseEngine.postgresql
        )
        self.editable_dependencies = self.config.get(
            "editable_dependencies", []
        )
        self.use_custom_logging = self.parse_optional_bool_param(
            "use_custom_logging"
        )

    def parse_optional_bool_param(self, name: str) -> Optional[bool]:
        """
        Get optional boolean parameter from the config. Returns None if the
        parameter does not exist in the config. Accepts JSON booleans and
        "true"/"false" strings (case-insensitive).
        """
        value = self.config.get(name)
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        raise errors.FailedToParseConfigParamBoolError(name, value)

    def load_configuration_from_file(self) -> Dict:
        """
        Load environment configuration from json file.

        Returns:
            Dict:
                Environment configuration dictionary.
        """
        config_path = self.env_dir_path / "config.json"
        LOG.info("Loading configuration file from %s", config_path)
        if not config_path.is_file():
            raise errors.ComposerCliError(
                f"Configuration file '{config_path}' not found."
            )
        with open(config_path) as fp:
            try:
                config = json.load(fp)
            except json.JSONDecodeError as err:
                raise errors.FailedToParseConfigError(config_path, err)
        return config

    def get_str_param(self, name: str):
        """
        Get parameter from the config. Raises an error if the parameter does
        not exist in the config.
        """
        try:
            return self.config[name]
        except KeyError:
            raise errors.MissingRequiredParameterError(name) from None

    def parse_cpu_count(self) -> Optional[float]:
        """
        Get the CPU limit of the container from the config.
        Raises an error if the value is not a valid number of CPUs.

        Returns:
            Number of CPUs (can be fractional), where 0 means no limit,
            or None if the limit is not set in the config.
        """
        value = self.config.get("cpu_count")
        if value is None:
            return None
        try:
            cpu_count = float(value)
        except (TypeError, ValueError):
            raise errors.InvalidCpuLimitError(value) from None
        if not math.isfinite(cpu_count) or cpu_count < 0:
            raise errors.InvalidCpuLimitError(value)
        return cpu_count

    def parse_int_param(
        self,
        name: str,
        allowed_range: Optional[Tuple[int, int]] = None,
    ):
        """
        Get parameter from the config and convert it to integer.
        Raises an error if the parameter value is not a valid integer.
        Optional ``allowed_range`` argument can be used to validate if
        parameter value is in the given range.

        Args:
            name: Name of the parameter in the config
            allowed_range: Tuple containing allowed range of values

        Returns:
            Parameter value converted to integer
        """
        try:
            value = self.get_str_param(name)
            value = int(value)
        except ValueError as err:
            raise errors.FailedToParseConfigParamIntError(name, value) from None
        if allowed_range is None:
            return value
        if value < allowed_range[0] or (
            len(allowed_range) > 1 and value > allowed_range[1]
        ):
            raise errors.FailedToParseConfigParamIntRangeError(
                name, value, allowed_range
            )
        return value


class Environment:
    def __init__(
        self,
        env_dir_path: pathlib.Path,
        project_id: str,
        image_version: str,
        location: str,
        dags_path: Optional[str],
        plugins_path: Optional[str] = None,
        data_path: Optional[str] = None,
        dag_dir_list_interval: int = 10,
        database_engine: str = constants.DatabaseEngine.postgresql,
        memory_limit: Optional[str] = None,
        cpu_count: Optional[float] = None,
        port: Optional[int] = None,
        db_port: Optional[int] = None,
        pypi_packages: Optional[Dict] = None,
        environment_vars: Optional[Dict] = None,
        editable_dependencies: Optional[List[str]] = None,
        constraints: Optional[List[str]] = None,
        use_custom_logging: Optional[bool] = None,
    ):
        self.name = env_dir_path.name
        self.container_name = f"{constants.CONTAINER_NAME}-{self.name}"
        self.container_memory_limit = memory_limit
        self.container_cpu_count = cpu_count
        self.db_container_name = f"{constants.DB_CONTAINER_NAME}-{self.name}"
        self.docker_network_name = (
            f"{constants.DOCKER_NETWORK_NAME}-{self.name}"
        )
        self.env_dir_path = env_dir_path
        self.airflow_db = self.env_dir_path / "airflow.db"
        self.entrypoint_file = DOCKER_FILES / "entrypoint.sh"
        self.run_file = DOCKER_FILES / "run_as_user.sh"
        self.requirements_file = self.env_dir_path / "requirements.txt"
        self.constraints_file = self.env_dir_path / "constraints.txt"
        self.project_id = project_id
        self.image_version = image_version
        self.image_tag = get_docker_image_tag_from_image_version(image_version)
        self.db_image_tag = "postgres:14-alpine"
        self.airflow_db_folder = self.env_dir_path / "postgresql_data"
        self.location = location
        self.dags_path = files.resolve_dags_path(dags_path, env_dir_path)
        self.plugins_path = files.resolve_plugins_path(
            plugins_path, env_dir_path
        )
        self.data_path = files.resolve_data_path(data_path, env_dir_path)
        self.dag_dir_list_interval = dag_dir_list_interval
        self.database_engine = database_engine
        self.is_database_sqlite3 = (
            self.database_engine == constants.DatabaseEngine.sqlite3
        )
        self.port: int = port if port is not None else 8080
        self.db_port: int = (
            db_port if db_port is not None else constants.DEFAULT_DB_PORT
        )

        self.pypi_packages = (
            pypi_packages if pypi_packages is not None else dict()
        )
        self.environment_vars = (
            environment_vars if environment_vars is not None else dict()
        )
        self.editable_dependencies = [
            str(pathlib.Path(p).resolve())
            for p in (editable_dependencies or [])
        ]
        self.constraints = constraints if constraints is not None else []
        # Custom logging is enabled by default. It is only applied if the image
        # supports it, which is checked in the container entrypoint.
        self.use_custom_logging: bool = (
            use_custom_logging if use_custom_logging is not None else True
        )
        self.docker_client = self.get_client()

    def get_client(self):
        try:
            return docker.from_env()
        except docker.errors.DockerException as err:
            logging.debug("Docker not found.", exc_info=True)
            raise errors.DockerNotAvailableError(err) from None

    def get_container(
        self,
        container_name: str,
        assert_running: bool = False,
        ignore_not_found: bool = False,
    ):
        """
        Returns created docker container and raises when it's not created.

        Args:
            container_name: name of the container
            assert_running: assert that container is running
            ignore_not_found: change the behaviour of raising error in case of not found the container
        """
        try:
            container = self.docker_client.containers.get(container_name)
            if (
                assert_running
                and container.status != constants.ContainerStatus.RUNNING
            ):
                raise errors.EnvironmentNotRunningError() from None
            return container
        except docker_errors.NotFound:
            logging.debug("Container not found.", exc_info=True)
            if not ignore_not_found:
                raise errors.EnvironmentNotFoundError() from None

    @classmethod
    def assert_valid_environment_configuration(
        cls, config: EnvironmentConfig, environment_vars: Dict
    ):
        """Checks if the configuration + env_vars are valid, raises an InvalidConfigurationError otherwise."""
        if environment_vars.get("AIRFLOW__CORE__EXECUTOR") == "LocalExecutor":
            if config.database_engine == constants.DatabaseEngine.sqlite3:
                raise errors.InvalidConfigurationError(
                    constants.LOCAL_EXECUTOR_REQUIRES_POSTGRESQL
                )

    @classmethod
    def load_from_config(
        cls,
        env_dir_path: pathlib.Path,
        port: Optional[int],
        db_port: Optional[int],
        image: Optional[str] = None,
    ):
        """Create local environment using 'config.json' configuration file."""
        config = EnvironmentConfig(env_dir_path, port, db_port)
        environment_vars = load_environment_variables(env_dir_path)
        Environment.assert_valid_environment_configuration(
            config, environment_vars
        )

        env = cls(
            env_dir_path=env_dir_path,
            project_id=config.project_id,
            image_version=config.image_version,
            location=config.location,
            dags_path=config.dags_path,
            plugins_path=config.plugins_path,
            data_path=config.data_path,
            dag_dir_list_interval=config.dag_dir_list_interval,
            port=config.port,
            db_port=config.db_port,
            database_engine=config.database_engine,
            memory_limit=config.memory_limit,
            cpu_count=config.cpu_count,
            environment_vars=environment_vars,
            editable_dependencies=config.editable_dependencies,
            use_custom_logging=config.use_custom_logging,
        )

        if image:
            env.image_tag = image

        return env

    @classmethod
    def from_source_environment(
        cls,
        source_environment: str,
        project: str,
        location: str,
        env_dir_path: pathlib.Path,
        web_server_port: Optional[int],
        db_port: Optional[int],
        dags_path: Optional[str],
        plugins_path: Optional[str],
        database_engine: str,
        data_path: Optional[str] = None,
        memory_limit: Optional[str] = None,
        cpu_count: Optional[float] = None,
        editable_dependencies: Optional[List[str]] = None,
    ):
        """
        Create Environment using configuration retrieved from Composer
        environment.
        """
        software_config = get_software_config_from_environment(
            project, location, source_environment
        )

        pypi_packages = {k: v for k, v in software_config.pypi_packages.items()}
        env_variables = get_env_variables(software_config)
        airflow_overrides = get_airflow_overrides(software_config)
        env_variables.update(airflow_overrides)
        env_variables = filter_not_modifiable_env_vars(env_variables)
        constraints = get_constraints_from_source_environment(
            project, location, source_environment
        )

        return cls(
            env_dir_path=env_dir_path,
            project_id=project,
            image_version=software_config.image_version,
            location=location,
            dags_path=dags_path,
            plugins_path=plugins_path,
            data_path=data_path,
            dag_dir_list_interval=10,
            port=web_server_port,
            db_port=db_port,
            pypi_packages=pypi_packages,
            environment_vars=env_variables,
            database_engine=database_engine,
            memory_limit=memory_limit,
            cpu_count=cpu_count,
            editable_dependencies=editable_dependencies,
            constraints=constraints,
        )

    def pypi_packages_to_requirements(self):
        """Create requirements file using environment PyPi packagest list."""
        reqs = sorted(
            f"{key}{value}" for key, value in self.pypi_packages.items()
        )
        reqs_lines = "\n".join(reqs)
        with open(self.env_dir_path / "requirements.txt", "w") as fp:
            fp.write(reqs_lines)

    def constraints_to_constraints_file(self):
        """Create constraints file using environment pip constraints list."""
        with open(self.constraints_file, "w") as fp:
            fp.writelines(f"{constraint}\n" for constraint in self.constraints)

    def environment_vars_to_env_file(self):
        """
        Write fetched environment variables keys to `variables.env` file.
        """
        env_vars = sorted(
            f"# {key}=" for key, _ in self.environment_vars.items()
        )
        env_vars_lines = "\n".join(env_vars)
        with open(self.env_dir_path / "variables.env", "w") as fp:
            fp.write(env_vars_lines)

    def get_environment_variables_for_image_version(self) -> Dict:
        env_vars = {}
        if "airflow-3" in self.image_version:
            env_vars.update(
                {
                    "AIRFLOW__API__EXPOSE_CONFIG": "True",
                    "AIRFLOW__API_AUTH__JWT_ISSUER": "test-jwt-issuer",
                    "AIRFLOW__COMPOSER_INTERNAL__ENABLE_TRIGGERER": "True",
                    "AIRFLOW__CORE__AUTH_MANAGER": "airflow.api_fastapi.auth.managers.simple.simple_auth_manager.SimpleAuthManager",
                    "AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_ALL_ADMINS": "True",
                    "AIRFLOW__CORE__EXECUTION_API_SERVER_URL": "http://localhost:8081/execution/",
                    "AIRFLOW__DAG_PROCESSOR__REFRESH_INTERVAL": self.dag_dir_list_interval,
                    "AIRFLOW__DAG_PROCESSOR__PARSING_PRE_IMPORT_MODULES": "False",
                }
            )
        else:
            env_vars.update(
                {
                    "AIRFLOW__API__AUTH_BACKEND": "airflow.api.auth.backend.default",
                    "AIRFLOW__SCHEDULER__STANDALONE_DAG_PROCESSOR": str(
                        self.image_version.startswith("composer-3")
                    ),
                    "AIRFLOW__SCHEDULER__DAG_DIR_LIST_INTERVAL": self.dag_dir_list_interval,
                    "AIRFLOW__WEBSERVER__EXPOSE_CONFIG": "true",
                    "AIRFLOW__WEBSERVER__RELOAD_ON_PLUGIN_CHANGE": "True",
                }
            )

        return env_vars

    def compute_dependencies_hash(self) -> str:
        """Return a hash of all inputs that affect PyPI package installation.

        The hash covers the Composer image tag, the requirements.txt,
        constraints.txt, and pip.conf files, the names and contents of custom
        CA certificates, and environment variables that start with PIP_, which
        override options from pip.conf. Line endings in the files are
        normalized, so converting them between CRLF and LF doesn't change the
        hash.
        """
        hasher = hashlib.sha256()

        def add(name: str, content: bytes) -> None:
            # Length-prefix each field, so different inputs can't produce the
            # same stream of bytes.
            for field in (name.encode("utf-8", "surrogateescape"), content):
                hasher.update(len(field).to_bytes(8, "big"))
                hasher.update(field)

        def read_normalized(path: pathlib.Path) -> bytes:
            if not path.is_file():
                return b""
            return path.read_bytes().replace(b"\r\n", b"\n").strip()

        add("image_tag", self.image_tag.encode("utf-8"))
        add("requirements.txt", read_normalized(self.requirements_file))
        add("constraints.txt", read_normalized(self.constraints_file))
        add("pip.conf", read_normalized(self.env_dir_path / "pip.conf"))
        for key, value in sorted(self.environment_vars.items()):
            if key.startswith("PIP_"):
                add(f"env:{key}", value.encode("utf-8"))
        certificates_dir = self.env_dir_path / "certificates"
        if certificates_dir.is_dir():
            # Sort by name, because Path ordering ignores case on Windows.
            for cert_file in sorted(
                certificates_dir.iterdir(), key=lambda path: path.name
            ):
                if (
                    cert_file.is_file()
                    and cert_file.suffix.lower()
                    in constants.SUPPORTED_CERTIFICATE_EXTENSIONS
                ):
                    add(
                        f"certificates/{cert_file.name}",
                        read_normalized(cert_file),
                    )
        return hasher.hexdigest()

    def get_default_environment_variables(
        self, default_db_variables: Dict[str, str]
    ) -> Dict:
        """Return environment variables that will be set inside container."""
        editable_deps_paths = [
            f"/home/airflow/editable_deps/{i}_{pathlib.Path(dep).name}"
            for i, dep in enumerate(self.editable_dependencies)
        ]
        ca_bundle_variables = {
            var: constants.SYSTEM_CA_BUNDLE_PATH
            for var in constants.CA_BUNDLE_ENV_VARS
        }
        return {
            "AIRFLOW__CORE__DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW__CORE__DATA_FOLDER": "/home/airflow/gcs/data",
            "AIRFLOW__CORE__FERNET_KEY": "",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
            "AIRFLOW__CORE__PLUGINS_FOLDER": "/home/airflow/gcs/plugins",
            "COMPOSER_LOCAL_DEV": "True",
            "COMPOSER_IMAGE_VERSION": self.image_version,
            "COMPOSER_PYTHON_VERSION": "3",
            constants.DEPS_HASH_ENV_VAR: self.compute_dependencies_hash(),
            # By default, the container runs as the user `airflow` with UID 999. Set
            # this env variable to "True" to make it run as the current host user.
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER": "False",
            "COMPOSER_HOST_USER_NAME": f"{getpass.getuser()}",
            "COMPOSER_HOST_USER_ID": f"{os.getuid() if platform.system() != 'Windows' else ''}",
            "COMPOSER_ENVIRONMENT": self.name,
            "COMPOSER_LOCATION": self.location,
            "DAGS_FOLDER": "/home/airflow/gcs/dags",
            "AIRFLOW_HOME": "/home/airflow/airflow",
            "AIRFLOW_CONN_GOOGLE_CLOUD_DEFAULT": (
                f"google-cloud-platform://?"
                f"extra__google_cloud_platform__project={self.project_id}&"
                f"extra__google_cloud_platform__scope="
                f"https://www.googleapis.com/auth/cloud-platform"
            ),
            "GCP_PROJECT": self.project_id,
            "GOOGLE_CLOUD_PROJECT": self.project_id,
            # The host's gcloud configuration directory is mounted in the
            # container. Without this, gcloud run in the container, also as
            # root, writes its log files to the host.
            "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "True",
            "COMPOSER_EDITABLE_DEPENDENCIES": ":".join(editable_deps_paths),
            **ca_bundle_variables,
            # Read by the container entrypoint, which sets Airflow logging config
            # class to the composer-local-dev one if the image provides it.
            "COMPOSER_LOCAL_DEV_CUSTOM_LOGGING": str(self.use_custom_logging),
            **default_db_variables,
            **self.get_environment_variables_for_image_version(),
        }

    def assert_valid_environment_options(self):
        """Checks if the configuration is valid, raises an InvalidConfigurationError otherwise."""
        if self.image_version.startswith("composer-3"):
            if self.database_engine == constants.DatabaseEngine.sqlite3:
                raise errors.InvalidConfigurationError(
                    constants.COMPOSER_3_REQUIRES_POSTGRESQL
                )

    def assert_requirements_exist(self):
        """Asserts that PyPi requirements file exist in environment directory."""
        req_file = self.env_dir_path / "requirements.txt"
        if not req_file.is_file():
            raise errors.ComposerCliError(f"Missing '{req_file}' file.")

    def write_environment_config_to_config_file(self):
        """Saves environment configuration to config.json file."""
        config = {
            "composer_image_version": self.image_version,
            "composer_location": self.location,
            "composer_project_id": self.project_id,
            "dags_path": self.dags_path,
            "plugins_path": self.plugins_path,
            "data_path": self.data_path,
            "dag_dir_list_interval": int(self.dag_dir_list_interval),
            "port": int(self.port),
            "db_port": int(self.db_port),
            "database_engine": self.database_engine,
            "memory_limit": self.container_memory_limit,
            "cpu_count": self.container_cpu_count,
            "editable_dependencies": self.editable_dependencies,
            "use_custom_logging": self.use_custom_logging,
        }
        with open(self.env_dir_path / "config.json", "w") as fp:
            json.dump(config, fp, indent=4)

    @cached_property
    def database_extras(self) -> Dict[str, Dict]:
        env_path = self.env_dir_path
        sqlite3_struct = {
            "mounts": {
                "folders": {},
                "files": {},
            },
            "env_vars": {},
            "ports": {},
        }

        if utils.is_podman_windows(self.docker_client):
            sqlite3_struct["mounts"]["folders"] = {
                pathlib.Path(
                    self.container_name
                    + constants.SQLITE_AIRFLOW_HOME_VOLUME_NAME
                ): "/home/airflow/airflow",
            }
            bind_folder_postgresql = pathlib.Path(
                self.container_name + constants.POSTGRES_DATA_VOLUME_NAME
            )
        else:
            sqlite3_struct["mounts"]["files"] = {
                env_path / "airflow.db": "airflow/airflow.db"
            }
            bind_folder_postgresql = env_path / "postgresql_data"

        extras = {
            constants.DatabaseEngine.sqlite3: sqlite3_struct,
            constants.DatabaseEngine.postgresql: {
                "mounts": {
                    "folders": {
                        bind_folder_postgresql: "/var/lib/postgresql/data",
                    },
                    "files": {
                        env_path / ".keep": "airflow/.keep",
                    },
                },
                "env_vars": {
                    "PGDATA": "/var/lib/postgresql/data/pgdata",
                    "POSTGRES_USER": "postgres",
                    "POSTGRES_PASSWORD": "airflow",
                    "POSTGRES_DB": "airflow",
                    "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": f"postgresql+psycopg2://postgres:airflow@{self.db_container_name}:5432/airflow",
                },
                "ports": {
                    "5432/tcp": ("127.0.0.1", self.db_port),
                },
            },
        }
        if self.database_engine in extras:
            return extras[self.database_engine]

        return extras[constants.DatabaseEngine.postgresql]

    def create_container(self, **kwargs):
        try:
            return self.docker_client.containers.create(**kwargs)
        except docker_errors.APIError as err:
            logging.debug(
                "Received docker API error when creating container.",
                exc_info=True,
            )
            if err.status_code == constants.CONFLICT_ERROR_CODE:
                raise errors.EnvironmentAlreadyRunningError(self.name) from None
            raise

    def get_container_nano_cpus(self) -> Optional[int]:
        """Returns the Airflow container CPU limit as ``NanoCpus`` (1e-9 CPUs),
        or None if the container must not have a CPU limit.
        ``CpuCount`` is not used: it is ignored for Linux containers."""
        cpu_count = self.container_cpu_count
        if cpu_count is None:
            cpu_count = constants.DOCKER_CONTAINER_CPU_COUNT
        cpu_count = float(cpu_count)
        if cpu_count == 0:
            return None
        # Docker rejects the container if the limit is higher than the number
        # of CPUs available to the engine (e.g. CPUs assigned to the VM).
        available_cpus = self.docker_client.info().get("NCPU")
        if isinstance(available_cpus, int) and 0 < available_cpus < cpu_count:
            LOG.warning(
                constants.CPU_LIMIT_EXCEEDS_AVAILABLE_WARNING.format(
                    cpu_count=cpu_count, available_cpus=available_cpus
                )
            )
            cpu_count = available_cpus
        return round(cpu_count * constants.NANO_CPUS_PER_CPU)

    def create_airflow_container(self):
        """Creates a container with the Airflow components.

        Expects the Airflow image to already be available locally.
        Raises when docker container with the same name already exists.
        """
        LOG.debug("Creating container")
        db_extras = self.database_extras
        grouped_db_mounts = db_extras["mounts"]
        db_mounts = {
            **grouped_db_mounts["files"],
            **grouped_db_mounts["folders"],
        }
        mounts = get_image_mounts(
            self.env_dir_path,
            self.dags_path,
            self.plugins_path,
            utils.resolve_gcloud_config_path(),
            utils.resolve_kube_config_path(),
            self.requirements_file,
            db_mounts,
            data_path=self.data_path,
            editable_dependencies=self.editable_dependencies,
            constraints=self.constraints_file,
        )

        if utils.is_podman_windows(self.docker_client):
            utils.enforce_podman_volume_type(mounts)

        db_vars = db_extras["env_vars"]
        default_vars = self.get_default_environment_variables(db_vars)
        env_vars = {**default_vars, **self.environment_vars}
        utils.merge_docker_config_proxy_env(
            env_vars=env_vars, docker_client=self.docker_client
        )
        utils.configure_proxy_env_vars(
            env_vars=env_vars,
            no_proxy_hosts=(
                *constants.CONTAINER_NO_PROXY_HOSTS,
                self.db_container_name,
            ),
        )
        if (
            platform.system() == "Windows"
            and env_vars["COMPOSER_CONTAINER_RUN_AS_HOST_USER"] == "True"
        ):
            raise Exception(
                "COMPOSER_CONTAINER_RUN_AS_HOST_USER must be set to `False` on Windows"
            )

        ports = {
            "8080/tcp": ("127.0.0.1", self.port),
        }
        entrypoint = f"bash {constants.ENTRYPOINT_PATH}"
        memory_limit = (
            self.container_memory_limit
            or constants.DOCKER_CONTAINER_MEMORY_LIMIT
        )
        container_kwargs = {
            "image": self.image_tag,
            "name": self.container_name,
            "entrypoint": entrypoint,
            "environment": env_vars,
            "mounts": mounts,
            "ports": ports,
            "mem_limit": memory_limit,
            "nano_cpus": self.get_container_nano_cpus(),
            "detach": True,
            "extra_hosts": {"host.docker.internal": "host-gateway"},
        }
        if env_vars[
            "COMPOSER_CONTAINER_RUN_AS_HOST_USER"
        ] == "True" and utils.is_rootless_podman(self.docker_client):
            # Rootless Podman maps the host user to container UID 0 (other UIDs
            # map to subuids), so run Airflow as UID 0 to act as the host user.
            if env_vars["COMPOSER_HOST_USER_ID"] == str(os.getuid()):
                LOG.debug(
                    "Rootless Podman detected: running Airflow as container "
                    "UID 0, which is mapped to the host user."
                )
                env_vars["COMPOSER_HOST_USER_ID"] = "0"
        try:
            container = self.create_container(**container_kwargs)
        except docker_errors.APIError as err:
            error = f"Failed to create container with an error: {err}"
            if is_mount_permission_error(err):
                error += constants.DOCKER_PERMISSION_ERROR_HINT.format(
                    docs_faq_url=constants.COMPOSER_FAQ_MOUNTING_LINK
                )
            raise errors.EnvironmentStartError(error)
        copy_to_container(container, self.entrypoint_file)
        copy_to_container(container, self.run_file)
        return container

    def create_db_container(self):
        """Creates docker container for database.

        Expects the database image to already be available locally.
        Raises when docker container with the same name already exists.
        """
        db_extras = self.database_extras
        grouped_db_mounts = db_extras["mounts"]
        mounts = [
            docker.types.Mount(
                source=str(source),
                target=target,
                type="bind",
            )
            for source, target in grouped_db_mounts["folders"].items()
        ]

        if utils.is_podman_windows(self.docker_client):
            utils.enforce_podman_volume_type(mounts)

        db_vars = db_extras["env_vars"]
        db_ports = db_extras["ports"]
        memory_limit = constants.DOCKER_CONTAINER_MEMORY_LIMIT

        LOG.info("DB_VARS")
        LOG.info(db_vars)
        container_kwargs = {
            "image": self.db_image_tag,
            "name": self.db_container_name,
            "environment": db_vars,
            "mounts": mounts,
            "ports": db_ports,
            "mem_limit": memory_limit,
            "detach": True,
        }
        try:
            return self.create_container(**container_kwargs)
        except docker_errors.APIError as err:
            error = (
                f"Failed to create container for database with an error: {err}"
            )
            if is_mount_permission_error(err):
                error += constants.DOCKER_PERMISSION_ERROR_HINT.format(
                    docs_faq_url=constants.COMPOSER_FAQ_MOUNTING_LINK
                )
            raise errors.EnvironmentStartError(error)

    def get_or_create_docker_network(self):
        try:
            return self.docker_client.networks.get(self.docker_network_name)
        except docker.errors.NotFound as _:
            return self.docker_client.networks.create(self.docker_network_name)
        except docker.errors.APIError as err:
            error = f"Failed to create/get network an error: {err}"
            raise errors.EnvironmentStartError(error)

    def get_docker_network(self):
        try:
            return self.docker_client.networks.get(self.docker_network_name)
        except docker.errors.NotFound as _:
            return None

    def is_image_cached(self, image_tag: str) -> bool:
        """Returns whether a Docker image is already available locally."""
        try:
            self.docker_client.images.get(image_tag)
            return True
        except docker_errors.ImageNotFound:
            return False
        except docker_errors.APIError as err:
            error = f"Failed to check local Docker image ({image_tag}): {err}"
            raise errors.EnvironmentStartError(error) from None

    def ensure_images_pulled(self) -> None:
        """Pull required Docker images if they are not already cached locally."""
        if not self.is_database_sqlite3 and not self.is_image_cached(
            self.db_image_tag
        ):
            self.pull_db_image()
        if not self.is_image_cached(self.image_tag):
            self.pull_image()

    def pull_image(self):
        """Pull Composer docker image."""
        try:
            # TODO: (b/237054183): Print detailed status (progress bar of image pulling)
            with console.get_console().status(constants.PULL_IMAGE_MSG):
                self.docker_client.images.pull(self.image_tag)
        except (docker_errors.ImageNotFound, docker_errors.APIError):
            logging.debug("Failed to pull composer image.", exc_info=True)
            raise errors.ImageNotFoundError(self.image_version) from None

        # WORKAROUND: Podman WSL2 suffers from memory inflation and leaks
        # during heavy SDK operations.
        # Closing client triggers immediate garbage collection of the underlying connection pools,
        # this prevent Out-Of-Memory threshold.
        if utils.is_podman_windows(self.docker_client):
            self.docker_client = utils.restart_docker_client(self.docker_client)

    def pull_db_image(self):
        try:
            # TODO: (b/237054183): Print detailed status (progress bar of image pulling)
            with console.get_console().status(constants.DB_PULL_IMAGE_MSG):
                self.docker_client.images.pull(self.db_image_tag)
        except (docker_errors.ImageNotFound, docker_errors.APIError):
            logging.debug(
                f"Failed to pull database image ({self.db_image_tag}).",
                exc_info=True,
            )
            raise errors.ImageNotFoundError(self.db_image_tag) from None

    def create_database_files(self, skip_if_exist=True):
        db_extras = self.database_extras
        db_mounts = db_extras["mounts"]
        for host_path in db_mounts["files"].keys():
            if utils.is_podman_volume(host_path):
                continue
            files.create_empty_file(host_path, skip_if_exist=skip_if_exist)
        for host_path in db_mounts["folders"].keys():
            if utils.is_podman_volume(host_path):
                continue
            files.create_empty_folder(
                host_path, delete_if_exist=not skip_if_exist
            )

    def create(self):
        """Creates Composer local environment.

        Directory with environment name will be created under `composer` path
        and environment configuration will be saved to config.json and
        requirements.txt files. The constraints.txt file for optional pip
        constraints is created empty, or with versions of packages installed in
        the source Cloud Composer environment.
        """
        assert_image_is_supported(self.image_version)
        self.assert_valid_environment_options()
        files.create_environment_directories(
            self.env_dir_path,
            self.dags_path,
            self.plugins_path,
            self.data_path,
        )
        self.create_database_files(skip_if_exist=False)
        self.write_environment_config_to_config_file()
        self.pypi_packages_to_requirements()
        self.constraints_to_constraints_file()
        self.environment_vars_to_env_file()
        console.get_console().print(
            constants.CREATE_MESSAGE.format(
                env_dir=self.env_dir_path,
                env_name=self.name,
                config_path=self.env_dir_path / "config.json",
                requirements_path=self.env_dir_path / "requirements.txt",
                constraints_path=self.constraints_file,
                env_variables_path=self.env_dir_path / "variables.env",
                dags_path=self.dags_path,
                plugins_path=self.plugins_path,
                data_path=self.data_path,
            )
        )

    def assert_container_is_active(self, container_name):
        """
        Asserts docker container is in running or created state (is active).
        """
        status = self.get_container(container_name).status
        if status not in (
            constants.ContainerStatus.RUNNING,
            constants.ContainerStatus.CREATED,
        ):
            raise errors.EnvironmentStartError()

    def wait_for_db_start(
        self,
        timeout_seconds: Optional[int] = None,
        start_time: Optional[float] = None,
    ) -> None:
        """
        Waits until the database container accepts TCP connections.

        On the first start the postgres image initializes the database using
        a temporary server that listens only on a Unix socket. Checking a TCP
        connection inside the container makes sure that the final server is
        running before the Airflow container is started.
        """
        db_start_time = time.time()
        start_time = start_time if start_time is not None else db_start_time
        with console.get_console().status("[bold green]Starting database..."):
            while True:
                self.assert_db_container_is_active()
                if self.is_db_accepting_connections():
                    break
                if timeout_occurred(start_time, timeout_seconds):
                    self.print_db_logs()
                    raise errors.EnvironmentStartTimeoutError(
                        timeout_seconds or constants.OPERATION_TIMEOUT_SECONDS
                    )
                time.sleep(constants.DB_READY_CHECK_INTERVAL_SECONDS)
        LOG.info(
            "Database is started in %.2f seconds", time.time() - db_start_time
        )

    def assert_db_container_is_active(self) -> None:
        """Asserts the database container is active, printing its logs if not."""
        try:
            self.assert_container_is_active(self.db_container_name)
        except errors.EnvironmentStartError:
            self.print_db_logs()
            raise

    def is_db_accepting_connections(self) -> bool:
        """Returns whether PostgreSQL accepts TCP connections in its container."""
        container = self.get_container(self.db_container_name)
        try:
            # exec_run returns (exit_code, output). pg_isready reports the
            # server status via its exit code (0 means accepting connections)
            # and the output only repeats it as text, so it is not needed here.
            exit_code, _ = container.exec_run(constants.DB_READY_CHECK_COMMAND)
        except docker_errors.APIError as err:
            LOG.debug("Database readiness check failed: %s", err)
            return False
        return exit_code == 0

    def print_db_logs(self) -> None:
        """Prints the last lines of the database container logs, if possible."""
        try:
            container = self.get_container(self.db_container_name)
            logs = container.logs(tail=constants.DB_LOGS_TAIL_LINES)
        except docker_errors.APIError as err:
            LOG.debug("Could not get database logs: %s", err)
            return
        console.get_console().print(
            logs.decode("utf-8", errors="replace"), markup=False
        )

    def wait_for_start(
        self,
        timeout_seconds: Optional[int] = None,
        start_time: Optional[float] = None,
    ) -> None:
        """
        Poll environment logs to see if it is ready.
        When Airflow scheduler starts, it prints 'searching for files' in the
        logs. We are using it as marker of the environment readiness.
        """
        env_start_time = time.time()
        start_time = start_time if start_time is not None else env_start_time
        with console.get_console().status(
            "[bold green]Starting environment..."
        ):
            self.assert_container_is_active(self.container_name)
            for line in self.get_container(self.container_name).logs(
                stream=True, timestamps=True, since=env_start_time
            ):
                line = line.decode("utf-8").strip()
                console.get_console().print(line)
                # TODO: (b/234684803) Improve detecting container readiness
                if "Searching for files" in line:
                    start_duration = time.time() - env_start_time
                    LOG.info(
                        "Environment started in %.2f seconds", start_duration
                    )
                    return
                if timeout_occurred(start_time, timeout_seconds):
                    raise errors.EnvironmentStartTimeoutError(
                        timeout_seconds or constants.OPERATION_TIMEOUT_SECONDS
                    )
                self.assert_container_is_active(self.container_name)
        raise errors.EnvironmentStartError()

    def get_or_create_container(self, container_name: str):
        """
        Get existing container or create new container if it does not exist.
        """
        try:
            return self.get_container(container_name)
        except errors.EnvironmentNotRunningError:
            if (
                container_name == self.container_name
            ):  # if the given container name is the main container
                return self.create_airflow_container()
            else:  # if the given container name is db container
                return self.create_db_container()

    def start_container(
        self, container_name: str = None, assert_not_running=True
    ):
        """
        Start the given container
        """
        container = self.get_or_create_container(container_name)
        if (
            assert_not_running
            and container.status == constants.ContainerStatus.RUNNING
        ):
            raise errors.EnvironmentAlreadyRunningError(self.name) from None
        try:
            container.start()
            return container
        except docker.errors.APIError as err:
            logging.debug(
                "Starting environment failed with Docker API error.",
                exc_info=True,
            )

            # TODO: (b/234552960) Test on different OS/language setting
            if err.status_code == constants.SERVER_ERROR_CODE and any(
                marker in str(err)
                for marker in constants.PORT_IN_USE_ERROR_MARKERS
            ):
                container.remove()
                if constants.DB_CONTAINER_NAME in container_name:
                    raise errors.ComposerCliError(
                        constants.DB_PORT_IN_USE_ERROR.format(port=self.db_port)
                    )
                else:
                    raise errors.ComposerCliError(
                        constants.PORT_IN_USE_ERROR.format(port=self.port)
                    )
            error = f"Environment ({container_name}) failed to start with an error: {err}"
            raise errors.EnvironmentStartError(error) from None

    def start(
        self,
        assert_not_running: bool = True,
        timeout_seconds: Optional[int] = None,
    ) -> None:
        """Starts local composer environment.

        Before starting we are asserting that are required files in the
        environment directory. The docker container is created and started.
        This operation will raise an error if we are trying to use port that
        is already allocated.
        Started environment is polled until Airflow scheduler starts.
        """
        assert_image_is_supported(self.image_version)
        if self.image_tag == get_docker_image_tag_from_image_version(
            self.image_version
        ):
            assert_image_exists(self.image_version)
        else:
            LOG.info(
                "Custom image provided. Skipping image existence validation in Artifact Registry."
            )
        self.assert_requirements_exist()
        files.assert_dag_path_exists(self.dags_path)
        files.assert_plugins_path_exists(self.plugins_path)
        files.assert_data_path_exists(self.data_path)

        self.create_database_files()
        # Backwards compatibility: environments created before constraints
        # support don't have this file. It must exist to be bind-mounted.
        files.create_empty_file(self.constraints_file, skip_if_exist=True)
        db_path = (
            self.airflow_db
            if self.is_database_sqlite3
            else self.airflow_db_folder
        )
        files.fix_file_permissions(
            entrypoint=self.entrypoint_file,
            run=self.run_file,
            requirements=self.requirements_file,
            constraints=self.constraints_file,
            db_path=db_path,
        )
        files.fix_line_endings(
            entrypoint=self.entrypoint_file,
            run=self.run_file,
            requirements=self.requirements_file,
            constraints=self.constraints_file,
            certificates_dir=self.env_dir_path / "certificates",
        )

        self.ensure_images_pulled()

        start_time = time.time()

        if not self.is_database_sqlite3:
            LOG.info(
                f"Database engine is selected as {self.database_engine}. The container will start before"
            )
            db_container = self.start_container(self.db_container_name, False)
            self.wait_for_db_start(
                timeout_seconds=timeout_seconds, start_time=start_time
            )
            self.ensure_container_is_attached_to_network(db_container)
            LOG.info(f"Database started!")

        container = self.start_container(
            self.container_name, assert_not_running
        )
        self.ensure_container_is_attached_to_network(container)
        self.wait_for_start(
            timeout_seconds=timeout_seconds, start_time=start_time
        )
        self.print_start_message()

    def ensure_container_is_attached_to_network(self, container):
        network = self.get_or_create_docker_network()
        existing_containers = [c.name for c in network.containers]
        if container.name in existing_containers:
            network.disconnect(container.name)
        network.connect(container)

    def print_start_message(self):
        """Print the start message after the environment is up and ready."""
        console.get_console().print(
            constants.START_MESSAGE.format(
                env_name=self.name,
                dags_path=self.dags_path,
                plugins_path=self.plugins_path,
                data_path=self.data_path,
                port=self.get_host_port(),
            )
        )

    def logs(self, follow, max_lines):
        """
        Fetch and print logs from the running composer local environment.

        Container `logs` method returns blocking generator if follow is True,
        and byte-decoded string if follow is False. That's why we need two
        methods of handling and decoding logs.
        """
        log_lines = self.get_container(self.container_name).logs(
            timestamps=True,
            stream=follow,
            follow=follow,
            tail=max_lines,
        )
        if follow:
            LOG.debug(
                "Printing previous %s lines and following output "
                "from the container logs:",
                max_lines,
            )
            for line in log_lines:
                line = line.decode("utf-8").strip()
                console.get_console().print(line)
        else:
            LOG.debug(
                "Printing previous %s lines from container logs:", max_lines
            )
            log_lines = log_lines.decode("utf-8")
            for line in log_lines.split("\n"):
                console.get_console().print(line)

    def remove_containers_and_networks(self):
        """
        Perform a clean shutdown and removal of all active containers and networks
        """
        try:
            db_container = self.get_container(
                self.db_container_name, ignore_not_found=True
            )
            if db_container:
                db_container.remove()
        except docker.errors.APIError as err:
            logging.warning(
                f"Error during db container removing process: {str(err)}",
                exc_info=True,
            )

        try:
            container = self.get_container(
                self.container_name, ignore_not_found=True
            )
            if container:
                container.remove()
        except docker.errors.APIError as err:
            logging.warning(
                f"Error during container removing process: {str(err)}",
                exc_info=True,
            )

        network = self.get_docker_network()
        if network:
            network.remove()

    def stop(self, remove_container=False):
        """
        Stops the local composer environment.

        By default container is not removed.
        """
        with console.get_console().status(
            f"[bold green]Stopping composer local environment..."
        ):
            db_container = self.get_container(
                self.db_container_name, ignore_not_found=True
            )
            if db_container:
                db_container.stop()

            container = self.get_container(
                self.container_name, ignore_not_found=True
            )
            if container:
                container.stop()

            if remove_container:
                self.remove_containers_and_networks()

    def restart(self, timeout_seconds: Optional[int] = None) -> None:
        """
        Restarts the local composer environment.

        This operation will stop and remove container if it is running.
        Then it will start it again.
        """
        try:
            self.stop(remove_container=True)
        except errors.EnvironmentNotRunningError:
            self.remove_containers_and_networks()
        self.start(assert_not_running=False, timeout_seconds=timeout_seconds)

    def status(self) -> str:
        """Get status of the local composer environment."""
        try:
            return self.get_container(self.container_name).status
        except errors.EnvironmentNotRunningError:
            return "Not started"

    def run_airflow_command(self, command: List) -> None:
        """
        Run command list in the environment container.
        The commands are prefixed with `airflow`.
        """
        container = self.get_container(self.container_name, assert_running=True)
        command.insert(0, "airflow")
        command.insert(0, "/home/airflow/run_as_user.sh")
        result = container.exec_run(cmd=command)
        console.get_console().print(result.output.decode())

    def get_host_port(self) -> int:
        """
        Return port of the running environment. If it fails to retrieve it,
        return port from the environment configuration.
        """
        try:
            return self.get_container(self.container_name).ports["8080/tcp"][0][
                "HostPort"
            ]
        except (IndexError, KeyError):
            LOG.info(constants.FAILED_TO_GET_DOCKER_PORT_WARN)
            return self.port

    def prepare_env_description(self, env_status: str) -> str:
        """Prepare description of the local composer environment."""
        if env_status == constants.ContainerStatus.RUNNING:
            port = self.get_host_port()
            web_url = constants.WEBSERVER_URL_MESSAGE.format(port=port)
        else:
            web_url = ""
        env_status = utils.wrap_status_in_color(env_status)

        return (
            constants.DESCRIBE_ENV_MESSAGE.format(
                name=self.name,
                state=env_status,
                web_url=web_url,
                image_version=self.image_version,
                dags_path=self.dags_path,
                plugins_path=self.plugins_path,
                data_path=self.data_path,
                gcloud_path=utils.resolve_gcloud_config_path(),
            )
            + (
                constants.KUBECONFIG_PATH_MESSAGE.format(
                    kube_config_path=utils.resolve_kube_config_path()
                )
                if utils.resolve_kube_config_path()
                else constants.KUBECONFIG_NOT_SET_MESSAGE
            )
            + constants.FINAL_ENV_MESSAGE
        )

    def describe(self) -> None:
        """Describe the local composer environment."""
        env_status = self.status()
        desc = self.prepare_env_description(env_status)
        console.get_console().print(desc)

    def remove(self, force, force_error):
        containers = {self.container_name}
        if not self.is_database_sqlite3:
            containers.add(self.db_container_name)

        for container_name in containers:
            container = self.get_container(
                container_name, ignore_not_found=True
            )
            if container is not None:
                if container.status == constants.ContainerStatus.RUNNING:
                    if not force:
                        raise force_error
                    container.stop()
                container.remove()

        network = self.get_docker_network()
        if network:
            network.remove()

        postgres_volume_name = (
            self.container_name + constants.POSTGRES_DATA_VOLUME_NAME
        )
        sqlite_volume_name = (
            self.container_name + constants.SQLITE_AIRFLOW_HOME_VOLUME_NAME
        )

        volumes_to_remove = [postgres_volume_name, sqlite_volume_name]

        for volume_name in volumes_to_remove:
            try:
                volume = self.docker_client.volumes.get(volume_name)
                volume.remove(force=True)
            except docker.errors.NotFound:
                pass
            except Exception as e:
                LOG.warning(f"Could not remove volume {volume_name}")
