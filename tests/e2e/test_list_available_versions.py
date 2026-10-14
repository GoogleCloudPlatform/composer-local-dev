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
import re
from typing import List, Tuple

import pytest
from google.cloud.orchestration.airflow import service_v1

from composer_local_dev import utils
from tests.e2e import run_app

PROJECT_ID = "e2e-test-project"
DEFAULT_LOCATION = "us-central1"
IMAGE_VERSION_PATTERN = re.compile(r"composer-[0-9][\w.\-]*")

# The Composer API is mocked because presubmit tests have no project with
# access to it. Only the API call is replaced; the CLI still builds the
# request, filters out unsupported versions, sorts, limits and prints them.
CURRENT_RELEASES = [
    ("composer-2.17.6-airflow-2.11.1", (2025, 7, 20)),
    ("composer-3-airflow-3.1.0-build.8", (2025, 9, 15)),
    ("composer-1.20.12-airflow-2.4.3", (2025, 6, 1)),  # unsupported
    ("composer-3-airflow-2.10.5-build.25", (2025, 8, 1)),
    ("composer-3-airflow-2.10.2-build.12", (2025, 7, 10)),  # unsupported
]
PAST_RELEASES = [
    ("composer-2.8.0-airflow-2.7.3", (2024, 5, 14)),
    ("composer-2.9.8-airflow-2.9.3", (2024, 10, 2)),
]
SUPPORTED_CURRENT_NEWEST_FIRST = [
    "composer-3-airflow-3.1.0-build.8",
    "composer-3-airflow-2.10.5-build.25",
    "composer-2.17.6-airflow-2.11.1",
]


def to_image_version(
    version_id: str, release_date: Tuple[int, int, int]
) -> service_v1.ImageVersion:
    year, month, day = release_date
    return service_v1.ImageVersion(
        image_version_id=version_id,
        release_date={"year": year, "month": month, "day": day},
    )


@pytest.fixture(autouse=True)
def image_versions_api(
    monkeypatch,
) -> List[service_v1.ListImageVersionsRequest]:
    """
    Replace the Composer API client with a fake returning the releases above.
    Returns the list of requests sent to the API.
    """
    requests = []

    class FakeImageVersionsClient:
        def list_image_versions(self, request):
            requests.append(request)
            releases = CURRENT_RELEASES
            if request.include_past_releases:
                releases = CURRENT_RELEASES + PAST_RELEASES
            return [to_image_version(*release) for release in releases]

    monkeypatch.setattr(
        utils.service_v1, "ImageVersionsClient", FakeImageVersionsClient
    )
    return requests


def get_listed_versions(output: str) -> List[str]:
    """Return image versions listed in the command output table."""
    return IMAGE_VERSION_PATTERN.findall(output)


@pytest.mark.e2e
def test_list_available_versions(image_versions_api):
    result = run_app(f"list-available-versions -p {PROJECT_ID}")

    assert "Image version" in result.output
    assert "Release Date" in result.output
    assert get_listed_versions(result.output) == SUPPORTED_CURRENT_NEWEST_FIRST
    assert "15/09/2025" in result.output
    (request,) = image_versions_api
    assert (
        request.parent == f"projects/{PROJECT_ID}/locations/{DEFAULT_LOCATION}"
    )
    assert not request.include_past_releases


@pytest.mark.e2e
def test_list_available_versions_limit():
    result = run_app(f"list-available-versions -p {PROJECT_ID} --limit 2")

    assert (
        get_listed_versions(result.output) == SUPPORTED_CURRENT_NEWEST_FIRST[:2]
    )


@pytest.mark.e2e
def test_list_available_versions_past_releases(image_versions_api):
    result = run_app(
        f"list-available-versions -p {PROJECT_ID} --include-past-releases"
    )

    assert get_listed_versions(result.output) == [
        *SUPPORTED_CURRENT_NEWEST_FIRST,
        "composer-2.9.8-airflow-2.9.3",
        "composer-2.8.0-airflow-2.7.3",
    ]
    (request,) = image_versions_api
    assert request.include_past_releases
