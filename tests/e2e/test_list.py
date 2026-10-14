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

from composer_local_dev import console
from tests.e2e import run_app

NO_ENVIRONMENTS_MESSAGE = "No environments could be found at the path"
ENVIRONMENTS_FOUND_MESSAGE = "Following local Composer environments could be"


@pytest.fixture(autouse=True)
def wide_console(monkeypatch):
    """
    Render the `list` table without truncation. With the default 80 columns
    rich truncates long environment names and image versions.
    """
    monkeypatch.setattr(console.get_console(), "_width", 200)


def get_env_row(output: str, env_name: str) -> str:
    """Return the line of the `list` table describing the given environment."""
    rows = [line for line in output.splitlines() if env_name in line.split()]
    assert len(rows) == 1, f"Expected one row for {env_name}:\n{output}"
    return rows[0]


def create_environment(
    env_name: str, image_version: str, project_id: str
) -> None:
    run_app(
        f"create --from-image-version {image_version} "
        f"-p {project_id} --port 9451 {env_name}"
    )


def list_environments() -> str:
    return run_app("list").output


@pytest.mark.e2e
def test_list_no_environments():
    output = list_environments()

    assert NO_ENVIRONMENTS_MESSAGE in output


@pytest.mark.e2e
def test_list_environment_not_started(
    env_name, composer_image_version, valid_project_id
):
    create_environment(env_name, composer_image_version, valid_project_id)

    output = list_environments()

    assert ENVIRONMENTS_FOUND_MESSAGE in output
    row = get_env_row(output, env_name)
    assert "Not started" in row
    assert composer_image_version in row


@pytest.mark.e2e
def test_list_environment_running(
    env_name, composer_image_version, valid_project_id
):
    create_environment(env_name, composer_image_version, valid_project_id)
    run_app(f"start {env_name}")

    output = list_environments()

    row = get_env_row(output, env_name)
    assert "Running" in row
    assert composer_image_version in row


@pytest.mark.e2e
def test_list_environment_exited(
    env_name, composer_image_version, valid_project_id
):
    create_environment(env_name, composer_image_version, valid_project_id)
    run_app(f"start {env_name}")
    run_app(f"stop {env_name}")

    output = list_environments()

    row = get_env_row(output, env_name)
    assert "Exited" in row
    assert composer_image_version in row


@pytest.mark.e2e
def test_list_malformed_config(
    env_name, composer_image_version, valid_project_id
):
    broken_env_name = f"{env_name}-broken"
    create_environment(env_name, composer_image_version, valid_project_id)
    create_environment(
        broken_env_name, composer_image_version, valid_project_id
    )
    config_path = pathlib.Path("composer") / broken_env_name / "config.json"
    config_path.write_text("invalid data")

    output = list_environments()

    assert "Not started" in get_env_row(output, env_name)
    assert "Could not parse the config" in get_env_row(output, broken_env_name)
