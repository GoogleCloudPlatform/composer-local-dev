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

set -xe

# add user's pip binary path to PATH
export PATH="${HOME}/.local/bin:${PATH}"

if [[ ! -z "${KOKORO_BUILD_ID}" ]]; then # export vars only for Kokoro job
  # Setup service account credentials
  export GOOGLE_APPLICATION_CREDENTIALS=${KOKORO_GFILE_DIR}/kokoro/service-account-key.json

  # Setup project id
  export PROJECT_ID=$(cat "${KOKORO_GFILE_DIR}/kokoro/project-id.txt")
  export COMPOSER_TESTS_PROJECT_ID=PROJECT_ID
fi

pyenv install --skip-existing 3.11.14
pyenv install --skip-existing 3.12.4
pyenv install --skip-existing 3.13.1
pyenv install --skip-existing 3.14.0

pyenv global 3.11.14 3.12.4 3.13.1 3.14.0

python -m pip install --require-hashes --upgrade --quiet -r .kokoro/tests/requirements.txt
python -m nox --version

echo -e "******************** Running unit tests... ********************\n"
python -m nox -s "unit"
echo -e "******************** Unit tests complete.  ********************\n"
echo -e "******************** Running E2E tests... ********************\n"
if [[ "$OSTYPE" == "darwin"* ]]; then # Mac OSX
    echo "Skipping E2E tests on Mac OSX due to the missing Docker."  # TODO: (b/259378070) Install Docker on MacOS
else
    # On Kokoro Instances (RBE) with `docker_sibling_containers: true`, the Docker
    # daemon runs on the host VM rather than inside the job container
    # (see go/kokoro-instance-setup#mounting-files-to-sibling-containers).
    # Bind-mount source paths passed by `composer-dev start` are therefore resolved
    # by the host VM's Docker daemon against the host filesystem:
    # 1. Container-local paths (/tmp used by pytest's tmp_path and ~/.config/gcloud)
    #    are not visible to the host VM, so we place TMPDIR and CLOUDSDK_CONFIG
    #    inside the shared workspace directory KOKORO_ROOT_DIR (/b/f/w).
    # 2. The shared workspace is mounted at KOKORO_ROOT_DIR (/b/f/w) inside the job
    #    container, but lives at KOKORO_HOST_ROOT_DIR (/b/r/w) on the host VM.
    #    Instead of adding Kokoro-specific path rewriting to the tool itself, we
    #    create a symlink /b/f/w -> /b/r/w on the host VM so both the job container
    #    and the host Docker daemon see identical paths.
    # 3. Trailing slashes are stripped from KOKORO_ROOT_DIR and KOKORO_HOST_ROOT_DIR
    #    because `ln -sfn` treats a target ending with `/` as an existing directory.
    if [[ ! -z "${KOKORO_HOST_ROOT_DIR}" ]]; then
        kokoro_root="${KOKORO_ROOT_DIR:-/b/f/w}"
        kokoro_root="${kokoro_root%/}"
        kokoro_host_root="${KOKORO_HOST_ROOT_DIR%/}"
        mkdir -p "${kokoro_root}/tmp" "${kokoro_root}/gcloud"
        cp -r "${HOME}/.config/gcloud/." "${kokoro_root}/gcloud/" 2>/dev/null || true
        export TMPDIR="${kokoro_root}/tmp"
        export CLOUDSDK_CONFIG="${kokoro_root}/gcloud"
        # Using postgres:14-alpine here is arbitrary; it has the necessary shell
        # utilities and is also used by the E2E tests, so it will be cached on the runner.
        docker run --rm -v /:/host postgres:14-alpine sh -c "mkdir -p /host$(dirname "${kokoro_root}") && ln -sfn \"${kokoro_host_root}\" \"/host${kokoro_root}\""
    fi
    python -m nox -s "e2e"
fi
echo -e "******************** Tests complete.  ********************\n"
