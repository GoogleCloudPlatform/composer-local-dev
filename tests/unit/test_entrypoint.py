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

import os
import pathlib
import platform
import shlex
import shutil
import subprocess
import textwrap
from typing import Optional

import pytest

pytestmark = pytest.mark.skipif(
    platform.system() == "Windows" or shutil.which("bash") is None,
    reason="Testing entrypoint shell functions requires a Linux Bash environment.",
)

ENTRYPOINT = (
    pathlib.Path(__file__).parents[2]
    / "composer_local_dev"
    / "docker_files"
    / "entrypoint.sh"
)


def _write_executable(path: pathlib.Path, contents: str) -> None:
    path.write_text(textwrap.dedent(contents), encoding="utf-8")
    path.chmod(0o755)


def _run_entrypoint_function(
    tmp_path: pathlib.Path, function: str, extra_env: Optional[dict] = None
) -> pathlib.Path:
    command_log = tmp_path / "commands.log"
    run_as_user = tmp_path / "run_as_user.sh"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)

    _write_executable(
        run_as_user,
        f"""\
        #!/bin/sh
        printf 'run_as_user:%s\\n' "$*" >> {shlex.quote(str(command_log))}
        if [ "$1" = "airflow" ] && [ "$2" = "version" ]; then
          echo "2.10.5+composer"
          exit 0
        fi
        exec "$@"
        """,
    )
    _write_executable(
        bin_dir / "sudo",
        f"""\
        #!/bin/sh
        printf 'sudo:%s\\n' "$*" >> {shlex.quote(str(command_log))}
        exit 0
        """,
    )
    # Never run the real pip in tests.
    _write_executable(
        bin_dir / "pip3",
        f"""\
        #!/bin/sh
        printf 'pip3:%s\\n' "$*" >> {shlex.quote(str(command_log))}
        exit 0
        """,
    )

    entrypoint = ENTRYPOINT.read_text(encoding="utf-8")
    function_defs = entrypoint.rsplit('\nmain "$@"', maxsplit=1)[0]
    script = "\n".join(
        [
            function_defs,
            f"run_as_user={shlex.quote(str(run_as_user))}",
            function,
        ]
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env.update(extra_env or {})
    subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, check=True)
    return command_log


def _run_install_airflow_deps(tmp_path: pathlib.Path) -> pathlib.Path:
    return _run_entrypoint_function(tmp_path, "install_airflow_deps")


def test_install_airflow_deps_writes_requirements_as_run_user(tmp_path):
    (tmp_path / "composer_requirements.txt").write_text(
        "requests==2.32.0\n", encoding="utf-8"
    )

    command_log = _run_install_airflow_deps(tmp_path)

    assert (tmp_path / "requirements_with_airflow_version.txt").read_text(
        encoding="utf-8"
    ) == "requests==2.32.0\n\napache-airflow==2.10.5+composer\n"
    commands = command_log.read_text(encoding="utf-8").splitlines()
    assert (
        "run_as_user:cp composer_requirements.txt "
        "requirements_with_airflow_version.txt"
    ) in commands
    assert any(
        line.startswith("run_as_user:bash -c")
        and "requirements_with_airflow_version.txt" in line
        for line in commands
    )
    assert any("apache-airflow==2.10.5+composer" in line for line in commands)


@pytest.mark.parametrize(
    "setup_composer_requirements",
    [
        "non_existent",
        "empty",
    ],
)
def test_install_airflow_deps_noop_when_composer_requirements_empty_or_missing(
    tmp_path, setup_composer_requirements
):
    if setup_composer_requirements == "empty":
        (tmp_path / "composer_requirements.txt").touch()

    command_log = _run_install_airflow_deps(tmp_path)

    assert not (tmp_path / "requirements_with_airflow_version.txt").exists()
    assert not command_log.exists()


@pytest.mark.parametrize(
    "initial_content",
    [
        "",  # empty
        "stale-package==1.0.0\n",  # pre-existing stale content
    ],
)
def test_install_airflow_deps_overwrites_existing_requirements_with_airflow_version(
    tmp_path, initial_content
):
    (tmp_path / "composer_requirements.txt").write_text(
        "requests==2.32.0\n", encoding="utf-8"
    )
    reqs_with_version = tmp_path / "requirements_with_airflow_version.txt"
    reqs_with_version.write_text(initial_content, encoding="utf-8")

    command_log = _run_install_airflow_deps(tmp_path)

    assert (
        reqs_with_version.read_text(encoding="utf-8")
        == "requests==2.32.0\n\napache-airflow==2.10.5+composer\n"
    )
    commands = command_log.read_text(encoding="utf-8").splitlines()
    assert (
        "run_as_user:cp composer_requirements.txt "
        "requirements_with_airflow_version.txt"
    ) in commands


def _setup_constraints(tmp_path: pathlib.Path, setup: str) -> bool:
    """Prepares composer_constraints.txt; returns whether it should be used."""
    constraints = tmp_path / "composer_constraints.txt"
    if setup == "empty":
        constraints.touch()
    elif setup == "non_empty":
        constraints.write_text("urllib3==2.2.3\n", encoding="utf-8")
    return setup == "non_empty"


@pytest.mark.parametrize(
    "constraints_setup", ["non_existent", "empty", "non_empty"]
)
def test_install_airflow_deps_applies_constraints_only_when_not_empty(
    tmp_path, constraints_setup
):
    (tmp_path / "composer_requirements.txt").write_text(
        "requests==2.32.0\n", encoding="utf-8"
    )
    uses_constraints = _setup_constraints(tmp_path, constraints_setup)

    command_log = _run_install_airflow_deps(tmp_path)

    commands = command_log.read_text(encoding="utf-8").splitlines()
    install_cmd = (
        "sudo:-E pip3 install -r requirements_with_airflow_version.txt"
    )
    if uses_constraints:
        install_cmd += " -c composer_constraints.txt"
    assert install_cmd in commands


def test_install_airflow_deps_noop_when_only_constraints_provided(tmp_path):
    # Constraints alone don't install anything.
    (tmp_path / "composer_requirements.txt").touch()
    _setup_constraints(tmp_path, "non_empty")

    command_log = _run_install_airflow_deps(tmp_path)

    assert not command_log.exists()


@pytest.mark.parametrize(
    "constraints_setup", ["non_existent", "empty", "non_empty"]
)
def test_install_editable_deps_applies_constraints_only_when_not_empty(
    tmp_path, constraints_setup
):
    dep = tmp_path / "my_pkg"
    dep.mkdir()
    uses_constraints = _setup_constraints(tmp_path, constraints_setup)

    command_log = _run_entrypoint_function(
        tmp_path,
        "install_editable_deps",
        {"COMPOSER_EDITABLE_DEPENDENCIES": str(dep)},
    )

    commands = command_log.read_text(encoding="utf-8").splitlines()
    install_cmd = f"run_as_user:pip3 install --user -e {dep}"
    if uses_constraints:
        install_cmd += " -c composer_constraints.txt"
    assert install_cmd in commands


def test_install_pip_config_noop_when_pip_config_missing(tmp_path):
    command_log = _run_entrypoint_function(tmp_path, "install_pip_config")

    assert not command_log.exists()


def test_install_pip_config_installs_global_pip_config(tmp_path):
    (tmp_path / "composer_pip.conf").write_text(
        "[global]\nindex-url = https://example.com/simple/\n", encoding="utf-8"
    )

    command_log = _run_entrypoint_function(tmp_path, "install_pip_config")

    assert command_log.read_text(encoding="utf-8").splitlines() == [
        "sudo:cp composer_pip.conf /etc/pip.conf",
        "sudo:sed -i 1s/^\\xEF\\xBB\\xBF// /etc/pip.conf",
        "sudo:chmod 0644 /etc/pip.conf",
    ]
