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

import docker
import pytest

from tests.e2e import run_app, run_cmd


def get_enforced_cpu_limit(container_name: str) -> float:
    """
    Return the CPU limit, in cores, that the kernel enforces on the container.

    The limit is read from the cgroup of the running container instead of
    the container configuration, as the engine can store a setting there
    without applying it.
    """
    cgroup_dir = "/sys/fs/cgroup"
    # cgroup v2
    cpu_max = run_cmd(f"docker exec {container_name} cat {cgroup_dir}/cpu.max")
    if cpu_max.returncode == 0:
        quota, period = cpu_max.stdout.split()
    else:
        # cgroup v1
        quota = run_cmd(
            f"docker exec {container_name} "
            f"cat {cgroup_dir}/cpu/cpu.cfs_quota_us"
        ).stdout.strip()
        period = run_cmd(
            f"docker exec {container_name} "
            f"cat {cgroup_dir}/cpu/cpu.cfs_period_us"
        ).stdout.strip()
    assert quota not in ("max", "-1"), "The container has no CPU limit"
    return int(quota) / int(period)


@pytest.mark.e2e
def test_create_with_custom_paths_and_resource_limits(
    composer_image_version, valid_project_id, env_name
):
    """
    Creating and starting an environment with custom dags, plugins, and data
    paths as well as custom container memory and CPU limits should configure
    config.json, create missing directories, mount custom paths into the
    container, and apply resource limits to the Docker container.
    """
    work_dir = pathlib.Path.cwd()
    custom_dags = work_dir / "custom_dags"
    custom_plugins = work_dir / "custom_plugins"
    custom_data = work_dir / "custom_data"

    run_app(
        f"create --from-image-version {composer_image_version} "
        f"-p {valid_project_id} "
        f"--dags-path {custom_dags} "
        f"--plugins-path {custom_plugins} "
        f"--data-path {custom_data} "
        f"--container-memory-limit 4g "
        f"--container-cpu-limit 2 "
        f"{env_name}"
    )

    assert custom_dags.is_dir()
    assert custom_plugins.is_dir()
    assert custom_data.is_dir()

    config_path = work_dir / "composer" / env_name / "config.json"
    with open(config_path) as f:
        config = json.load(f)

    assert config["dags_path"] == str(custom_dags)
    assert config["plugins_path"] == str(custom_plugins)
    assert config["data_path"] == str(custom_data)
    assert config["memory_limit"] == "4g"
    assert int(config["cpu_count"]) == 2

    (custom_plugins / "sample_plugin.py").write_text("# sample plugin\n")
    (custom_data / "sample_data.txt").write_text("hello_from_data_dir\n")

    run_app(f"start {env_name}")

    client = docker.from_env()
    container = client.containers.get(f"composer-local-dev-{env_name}")
    bytes_in_gb = 1024**3
    assert container.attrs["HostConfig"]["Memory"] == 4 * bytes_in_gb
    assert get_enforced_cpu_limit(f"composer-local-dev-{env_name}") == 2

    data_check = run_cmd(
        f"docker exec composer-local-dev-{env_name} "
        "cat /home/airflow/gcs/data/sample_data.txt"
    )
    assert data_check.returncode == 0
    assert data_check.stdout.strip() == "hello_from_data_dir"

    plugin_check = run_cmd(
        f"docker exec composer-local-dev-{env_name} "
        "cat /home/airflow/gcs/plugins/sample_plugin.py"
    )
    assert plugin_check.returncode == 0
    assert plugin_check.stdout.strip() == "# sample plugin"

    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
