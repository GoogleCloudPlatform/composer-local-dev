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
import logging
import os
import pathlib
import re
import subprocess
import sys
import time
from functools import cache, total_ordering
from typing import Iterable, List, MutableMapping, Optional, Tuple

import click
import docker
import rich.box
import rich.table
from google.api_core import exceptions as api_exception
from google.cloud.orchestration.airflow import service_v1
from rich.logging import RichHandler

from composer_local_dev import constants, errors

LOG = logging.getLogger(__name__)

# The name of the Cloud SDK shell script
_CLOUD_CLI_POSIX_COMMAND = "gcloud"
_CLOUD_CLI_WINDOWS_COMMAND = "gcloud.cmd"

# The command to get the Cloud SDK configuration
_CLOUD_CLI_CONFIG_COMMAND = "config config-helper --format json"

LOG_FORMAT = "%(name)s:%(message)s"
LOG_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"


@total_ordering
class ImageVersion:
    def __init__(self, image_version: service_v1.types.ImageVersion):
        self.image_version_id = image_version.image_version_id
        self.release_date = ImageVersionReleaseDate(image_version.release_date)

    def __eq__(self, other):
        return (
            self.release_date == other.release_date
            and self.image_version_id == other.image_version_id
        )

    def __lt__(self, other):
        if self.release_date == other.release_date:
            return self.image_version_id < other.image_version_id
        return self.release_date < other.release_date


@total_ordering
class ImageVersionReleaseDate:
    def __init__(self, release_date):
        self.release_date = release_date

    def __str__(self):
        return (
            f"{self.release_date.day:0>2}/{self.release_date.month:0>2}/"
            f"{self.release_date.year}"
        )

    def __eq__(self, other):
        return self.release_date == other.release_date

    def __lt__(self, other):
        return (
            self.release_date.year,
            self.release_date.month,
            self.release_date.day,
        ) < (
            other.release_date.year,
            other.release_date.month,
            other.release_date.day,
        )


def is_windows_os() -> bool:
    return os.name == "nt"


def is_linux_os() -> bool:
    return sys.platform.startswith("linux")


def gcloud_cmd() -> str:
    if is_windows_os():
        return _CLOUD_CLI_WINDOWS_COMMAND
    return _CLOUD_CLI_POSIX_COMMAND


def get_project_id() -> Optional[str]:
    """Gets the project ID from the Cloud CLI."""
    try:
        output = subprocess.run(
            [gcloud_cmd()] + _CLOUD_CLI_CONFIG_COMMAND.split(),
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        LOG.debug("Cloud CLI output: %s", output)
    except (subprocess.CalledProcessError, OSError, IOError) as err:
        logging.debug(
            "Failed to get project ID from the Cloud CLI.", exc_info=True
        )
        raise errors.InvalidAuthError(err)

    try:
        configuration = json.loads(output)
    except ValueError as err:
        raise errors.ComposerCliError(
            f"Failed to decode gcloud CLI configuration: {err}"
        ) from None

    try:
        project_id = configuration["configuration"]["properties"]["core"][
            "project"
        ]
        LOG.info("Using GCP project %s", project_id)
        return project_id
    except KeyError:
        raise errors.ComposerCliError(
            "gcloud configuration is missing project id."
        ) from None


def resolve_gcloud_config_path() -> str:
    """
    Returns the absolute path the Cloud CLI's configuration directory.
    """
    if constants.CLOUD_CLI_CONFIG_PATH_ENV in os.environ:
        return os.environ[constants.CLOUD_CLI_CONFIG_PATH_ENV]

    if is_windows_os() and "APPDATA" in os.environ:
        config_path = pathlib.Path(os.environ["APPDATA"], "gcloud")
    else:
        config_path = pathlib.Path("~/.config/gcloud").expanduser()
    # TODO (b/234553956) Check if found directory is correct gcloud config
    if config_path.is_dir():
        return str(config_path)
    raise errors.ComposerCliError(constants.GCLOUD_CONFIG_NOT_FOUND_ERROR)


def resolve_kube_config_path() -> Optional[str]:
    """
    Returns the path to the kubectl CLI's configuration file, as set in the
    KUBECONFIG environment variable, or None if the variable is not set.
    """
    return os.environ.get(constants.KUBECONFIG_PATH_ENV)


def assert_environment_name_is_valid(env_name: str):
    """
    Asserts that environment name is a valid name.

    Valid name uses only characters from [A-Za-z0-9_-] range and its length
    is between 3 and 40 characters.
    """
    if len(env_name) < 3:
        raise errors.ComposerCliError(
            constants.ENVIRONMENT_NAME_TOO_SHORT_ERROR.format(env_name=env_name)
        )
    if len(env_name) > 40:
        raise errors.ComposerCliError(
            constants.ENVIRONMENT_NAME_TOO_LONG_ERROR.format(env_name=env_name)
        )
    if re.search("[^A-Za-z0-9_-]", env_name):
        raise errors.ComposerCliError(
            constants.ENVIRONMENT_NAME_NOT_VALID_ERROR.format(env_name=env_name)
        )


def get_airflow_composer_versions(image_version: str) -> Tuple[str, str]:
    """
    Get airflow and composer versions from image_version.

    Args:
        image_version: Image version in format of 'composer-(2.b.c|3)-airflow-x.y.z[-build.w]'

    Returns:
        airflow_v: Airflow version (in x.y.z[-build.w] format).
        composer_v: Composer version (in (2.b.c|3) format).
    """
    version_match = re.match(constants.IMAGE_VERSION_PATTERN, image_version)
    if not version_match:
        raise errors.ComposerCliError(constants.INVALID_IMAGE_VERSION_ERROR)
    composer_v, airflow_v = version_match.group(1), version_match.group(2)
    return airflow_v, composer_v


def format_airflow_version_dotted(airflow_v: str) -> str:
    """Format Airflow version to use '.' instead of '-'."""
    return airflow_v.replace("-", ".")


def get_image_version_tag(airflow_v: str, composer_v: str) -> str:
    """
    Returns Composer image version tag created from
    Airflow and Composer versions.
    """
    # In Composer 2, image tags have Airflow version dashified
    if composer_v != "3":
        airflow_v = airflow_v.replace(".", "-")
    return f"composer-{composer_v}-airflow-{airflow_v}"


def get_environment_status_table(envs_status: List) -> rich.table.Table:
    """Get Environment status table to print."""
    table = rich.table.Table(box=rich.box.MINIMAL)
    for col in ("Environment Name", "Version*", "State"):
        table.add_column(col)
    for env_status in envs_status:
        table.add_row(env_status.name, env_status.version, env_status.status)
    return table


def is_image_version_supported(image_version):
    """Is the image version supported."""
    if image_version.startswith("composer-1"):
        return False
    if image_version.startswith("composer-2"):
        return True
    if image_version.startswith("composer-3"):
        airflow, build = image_version.split("airflow-")[1].split("-build.")
        airflow_version_arr = list(map(int, airflow.split(".")))
        if airflow_version_arr >= [3, 0, 0]:
            if airflow_version_arr > [3, 1, 0]:
                return True
            return airflow_version_arr == [3, 1, 0] and int(build) >= 8
        if airflow_version_arr >= [2, 10, 5]:
            return True
        if airflow_version_arr == [2, 10, 2]:
            return int(build) >= 13
        if airflow_version_arr == [2, 9, 3]:
            return int(build) >= 20

    return False


def filter_image_versions(image_versions: List) -> List:
    """Filter out unsupported versions"""
    return [
        version
        for version in image_versions
        if is_image_version_supported(version.image_version_id)
    ]


def sort_and_limit_image_versions(image_versions: List, limit: int) -> List:
    """
    Sort image versions by date and return only first ``limit`` image versions.
    """
    return sorted(image_versions, reverse=True)[:limit]


def get_image_versions_table(image_versions: List) -> rich.table.Table:
    """Get image versions table to print."""
    table = rich.table.Table(box=rich.box.MINIMAL)
    for col in ("Image version", "Release Date"):
        table.add_column(col)
    for image_version in image_versions:
        table.add_row(
            image_version.image_version_id, str(image_version.release_date)
        )
    return table


def wrap_status_in_color(status: str) -> str:
    """
    Wrap container status in color tags.
    Used to pretty print container status in the cli."""
    status_color = (
        "green" if status == constants.ContainerStatus.RUNNING else "red"
    )
    return f"[bold {status_color}]{status}[/]"


def get_log_level(verbose: bool, debug: bool):
    """
    Get logging log level for our package depending on
    verbose and debug flags values.
    """
    if debug:
        return logging.DEBUG
    if verbose:
        return logging.INFO
    return logging.WARNING


def get_external_log_level(debug: bool):
    """
    Get logging log level for external packages depending on debug flag value.
    """
    if debug:
        return logging.DEBUG
    return logging.WARNING


def setup_logging(verbose: bool, debug: bool):
    log_level = get_log_level(verbose, debug)
    external_log_level = get_external_log_level(debug)
    logging.basicConfig(
        level=log_level,
        format=LOG_FORMAT,
        datefmt=LOG_DATE_FORMAT,
        handlers=[RichHandler()],
    )
    logging.captureWarnings(True)
    logging.getLogger("docker").setLevel(external_log_level)
    logging.getLogger("urllib3").setLevel(external_log_level)


def get_image_versions(
    project: str, location: str, include_past_releases: bool
):
    """
    Query Composer API to get list of released image versions for given
    project and location.
    """
    client = service_v1.ImageVersionsClient()
    parent = f"projects/{project}/locations/{location}"
    request = service_v1.ListImageVersionsRequest(
        parent=parent, include_past_releases=include_past_releases
    )
    try:
        page_result = client.list_image_versions(request=request)
    except api_exception.GoogleAPIError as err:
        raise errors.ComposerCliError(
            constants.LIST_VERSIONS_API_ERROR.format(err=str(err))
        )
    return [ImageVersion(response) for response in page_result]


def resolve_project_id(project_id: Optional[str]) -> str:
    """
    Resolve optional ``project_id``. If ``project_id`` is None, retrieve its
    value from Google Cloud CLI.
    """
    if project_id is not None:
        return project_id
    LOG.info(
        "Project id was not provided. It will be retrieved using Cloud CLI."
    )
    try:
        return get_project_id()
    except errors.ComposerCliError as err:
        raise click.UsageError(
            f"Please provide Google Cloud project id "
            f"(using '-p' / '--project' option). Failed to retrieve "
            f"project id from gcloud configuration:\n{err}"
        )


@cache
def is_podman_windows(client: docker.DockerClient) -> bool:
    """
    Verify if the current execution is Podman running on Windows.

    This is used to handle environment-specific architectural shifts, such
    as swapping local bind mounts or high memory spikes.

    Returns:
        bool: True if the OS is Windows and the active container engine is Podman.
    """
    if not is_windows_os():
        return False

    return is_podman(client)


@cache
def is_podman(client: docker.DockerClient) -> bool:
    """
    Verify if the active container engine is Podman.

    Returns:
        bool: True if the Docker-compatible API is served by Podman.
    """
    try:
        version_info = client.version()
        for component in version_info.get("Components", []):
            if "podman" in component.get("Name", "").lower():
                return True

        # for old podman version
        if "podman" in version_info.get("Version", "").lower():
            return True
    except Exception:
        return False

    return False


@cache
def is_rootless_podman(client: docker.DockerClient) -> bool:
    """
    Verify if the active container engine is Podman running in rootless mode.

    Returns:
        bool: True if the engine is Podman and reports the rootless security option.
    """
    if not is_podman(client):
        return False

    try:
        security_options = client.info().get("SecurityOptions") or []
        return any("rootless" in str(opt).lower() for opt in security_options)
    except Exception:
        return False


def enforce_podman_volume_type(mounts: list) -> None:
    """
    Mutate container mount configuration to enforce native volume types for Podman.

    On Windows environment running Podman, local named volumes passed can sometimes be
    misinterpreted as host bind mounts, leading to unsupported UNC path errors.

    Args:
        mounts (list): A list of dicts representing containers's configured volume/folder mapping

    Returns:
        None: The list in mutated in-place.
    """
    podman_volumes = [
        constants.POSTGRES_DATA_VOLUME_NAME,
        constants.SQLITE_AIRFLOW_HOME_VOLUME_NAME,
    ]

    for m in mounts:
        source_str = str(m.get("Source", ""))
        if not source_str:
            continue

        for podman_volume in podman_volumes:
            if podman_volume in source_str:
                m["Type"] = "volume"
                break


def is_podman_volume(host_path: pathlib.Path) -> bool:
    """
    Check if the given host path represent a Podman Named Volume.
    """
    podman_volumes = [
        constants.POSTGRES_DATA_VOLUME_NAME,
        constants.SQLITE_AIRFLOW_HOME_VOLUME_NAME,
    ]

    for podman_volume in podman_volumes:
        if podman_volume in host_path.name:
            return True

    return False


def restart_docker_client(client: docker.DockerClient) -> docker.DockerClient:
    """
    Restart docker client with exponential backoff mechanism
    """
    try:
        client.close()
    except Exception as exc:
        LOG.warning(
            "Failed to close docker client, proceeding with restart attempt.",
            exc_info=True,
        )

    max_attempts = 5
    base_delay = 1.0

    for attempt in range(max_attempts):
        time.sleep(base_delay * (2**attempt))
        try:
            client = docker.from_env()
            if client.ping():
                LOG.debug("Docker client restarted successfully")
                return client
        except Exception:
            LOG.warning("Docker client socket unresponsive. Wait and retry")

    raise RuntimeError("Failed to reconnect docker client")


def merge_docker_config_proxy_env(
    env_vars: MutableMapping[str, str], docker_client
) -> None:
    """Merge Docker client config proxy defaults not overridden in env_vars.

    docker-py's containers.create() injects proxy variables from
    ~/.docker/config.json automatically (use_config_proxy=True) after
    create_airflow_container() constructs env_vars. Pulling those defaults in
    ahead of configure_proxy_env_vars() ensures local NO_PROXY bypasses
    (localhost, PostgreSQL container, host.docker.internal) are still added
    when proxies come only from Docker config, while letting variables.env
    overrides (including empty strings that disable a proxy) win for both
    uppercase and lowercase variants.
    """
    api = getattr(docker_client, "api", None)
    proxy_configs = getattr(api, "_proxy_configs", None)
    if proxy_configs is None or not callable(
        getattr(proxy_configs, "get_environment", None)
    ):
        return
    proxy_env = proxy_configs.get_environment()
    if not isinstance(proxy_env, dict):
        return
    existing_by_lower = {key.lower(): value for key, value in env_vars.items()}
    for key, value in proxy_env.items():
        lower_key = key.lower()
        if lower_key not in existing_by_lower:
            env_vars[key] = value
        elif existing_by_lower[lower_key] == "" and key not in env_vars:
            # Propagate explicit empty-string disable to the other case variant
            # so docker-py's inject_proxy_environment() does not re-enable it.
            env_vars[key] = ""


def _has_proxy_env_vars(env_vars: MutableMapping[str, str]) -> bool:
    """Return whether any supported proxy variable is set (any case)."""
    return any(
        env_vars.get(var) or env_vars.get(var.lower())
        for var in constants.PROXY_ENV_VARS
    )


def _parse_no_proxy_entries(value: str) -> List[str]:
    """Parse a comma-separated NO_PROXY string into stripped non-empty hosts."""
    return [item.strip() for item in value.split(",") if item.strip()]


def configure_proxy_env_vars(
    env_vars: MutableMapping[str, str], no_proxy_hosts: Iterable[str]
) -> None:
    """Normalize proxy variable case variants and ensure NO_PROXY exclusions."""
    if not _has_proxy_env_vars(env_vars):
        return

    for upper_key in constants.PROXY_ENV_VARS:
        lower_key = upper_key.lower()
        value = env_vars.get(upper_key) or env_vars.get(lower_key)
        if value:
            if not env_vars.get(upper_key):
                env_vars[upper_key] = value
            if not env_vars.get(lower_key):
                env_vars[lower_key] = value

    existing_no_proxy = [
        *_parse_no_proxy_entries(env_vars.get("NO_PROXY", "")),
        *_parse_no_proxy_entries(env_vars.get("no_proxy", "")),
    ]
    if "*" in existing_no_proxy:
        combined_no_proxy = "*"
    else:
        combined_no_proxy = ",".join(
            dict.fromkeys(
                [
                    *existing_no_proxy,
                    *(host for host in no_proxy_hosts if host),
                ]
            )
        )
    env_vars["NO_PROXY"] = combined_no_proxy
    env_vars["no_proxy"] = combined_no_proxy


def configure_host_proxy_environment(
    env_vars: MutableMapping[str, str],
) -> None:
    """Normalize proxy and CA bundle variables for host CLI network requests."""
    if not _has_proxy_env_vars(env_vars):
        return

    configure_proxy_env_vars(
        env_vars=env_vars, no_proxy_hosts=constants.HOST_NO_PROXY_HOSTS
    )

    ca_bundle = next(
        (
            env_vars[var]
            for var in constants.HOST_CA_BUNDLE_ENV_VARS
            if env_vars.get(var) and not os.path.isdir(env_vars[var])
        ),
        None,
    )
    if ca_bundle:
        for var in constants.HOST_CA_BUNDLE_ENV_VARS:
            if not env_vars.get(var):
                env_vars[var] = ca_bundle
