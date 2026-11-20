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
import pathlib
import shutil

import pytest

from tests.e2e import (
    assert_example_dag_listed,
    assert_example_dag_succeeded,
    run_app,
)


@pytest.mark.e2e
def test_full_run_airflow_3(
    composer_image_version_airflow_3, valid_project_id, env_name
):
    dags_dir = pathlib.Path(__file__).parent / "example_dag"
    run_app(
        f"create --from-image-version {composer_image_version_airflow_3} "
        f"-p {valid_project_id} --dags-path {dags_dir} {env_name}"
    )
    # Copy requirements.txt with already satisfied deps to our environment
    requirements_src = pathlib.Path(__file__).parent / "basic_requirements.txt"
    requirements_dst = pathlib.Path(f"composer/{env_name}/requirements.txt")
    shutil.copyfile(str(requirements_src), str(requirements_dst))
    run_app(f"start --start-timeout 600 {env_name}")
    assert_example_dag_listed(env_name)
    assert_example_dag_succeeded(env_name, airflow_major_version=3)
    run_app(f"stop {env_name}")
    run_app(f"remove {env_name} --skip-confirmation")
