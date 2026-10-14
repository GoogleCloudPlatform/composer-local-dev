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
import shutil

import pytest

from tests.e2e import run_app


@pytest.mark.e2e
def test_backwards_compatibility():
    """
    Environment created with an older version of the tool (missing newer fields
    in config.json such as plugins_path, data_path, db_port, database_engine,
    memory_limit, cpu_count, editable_dependencies) should still work properly.
    """
    legacy_env_name = "legacy_env"
    legacy_env_src = pathlib.Path(__file__).parent / legacy_env_name
    legacy_env_dst = pathlib.Path("composer") / legacy_env_name
    shutil.copytree(legacy_env_src, legacy_env_dst)

    run_app(
        f"describe {legacy_env_name}",
        expected_output=(
            f"Composer {legacy_env_name} environment is in state: Not started."
        ),
    )
    run_app(f"start {legacy_env_name}")
    run_app(
        f"describe {legacy_env_name}",
        expected_output=(
            f"Composer {legacy_env_name} environment is in state: running."
        ),
    )
    run_app(f"stop {legacy_env_name}")
    run_app(f"remove {legacy_env_name} --skip-confirmation")
    assert not legacy_env_dst.exists()
