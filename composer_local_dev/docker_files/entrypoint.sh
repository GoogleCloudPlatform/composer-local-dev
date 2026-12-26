#!/bin/bash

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

FAST_API_DIR=/opt/python3.11/lib/python3.11/site-packages/airflow/api_fastapi/

run_as_user=/home/airflow/run_as_user.sh

# Logging configuration provided by Composer images that strips Composer log labels
# from task logs displayed in the Airflow UI (not available in older images).
LOCAL_DEV_LOGGING_CONFIG_MODULE=airflow.composer.patches.logging.local_dev.log_config

configure_custom_logging() {
  if [ "${COMPOSER_LOCAL_DEV_CUSTOM_LOGGING}" != "True" ]; then
    echo "Composer local dev custom logging is disabled."
    return
  fi
  if [ -n "${AIRFLOW__LOGGING__LOGGING_CONFIG_CLASS}" ]; then
    echo "AIRFLOW__LOGGING__LOGGING_CONFIG_CLASS is already set, skipping custom logging configuration."
    return
  fi
  if ${run_as_user} python3 -W ignore -c \
    "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('${LOCAL_DEV_LOGGING_CONFIG_MODULE}') else 1)" \
    >/dev/null 2>&1; then
    export AIRFLOW__LOGGING__LOGGING_CONFIG_CLASS="${LOCAL_DEV_LOGGING_CONFIG_MODULE}.LOGGING_CONFIG"
    echo "Using Composer local dev logging configuration: ${AIRFLOW__LOGGING__LOGGING_CONFIG_CLASS}"
  else
    echo "Composer local dev logging configuration is not available in this image, using default logging."
  fi
}

get_airflow_version() {
  airflow_version=$(${run_as_user} airflow version 2>/dev/null | grep -oE '[0-9]\.[0-9]+\.[0-9]+' | head -1)
  original_ifs="$IFS"
  IFS='.'
  set -- $airflow_version
  major="$1"
  minor="$2"
  patch="$3"
  IFS="$original_ifs"
  echo "$major" "$minor" "$patch"
}

install_airflow_deps() {
  if [ -s composer_requirements.txt ]; then
    # We need to add apache-airflow==[airflow-version]+composer to make sure that pip is taking
    # into account Composer-Airflow dependencies when resolving and installing the new packages
    version=$(${run_as_user} airflow version | grep -oE '[0-9]\.[0-9]+\.[0-9]+\+composer')
    ${run_as_user} cp composer_requirements.txt requirements_with_airflow_version.txt
    ${run_as_user} bash -c "echo \"\" >> requirements_with_airflow_version.txt"
    ${run_as_user} bash -c "echo \"apache-airflow==${version}\" >> requirements_with_airflow_version.txt"
    # An empty constraints file has no effect on package installation.
    local constraints_args=()
    if [ -s composer_constraints.txt ]; then
      echo "Using pip constraints"
      constraints_args=(-c composer_constraints.txt)
    fi
    sudo -E pip3 install -r requirements_with_airflow_version.txt "${constraints_args[@]}"
    sudo pip3 check
  fi
}

install_editable_deps() {
  if [ -n "${COMPOSER_EDITABLE_DEPENDENCIES}" ]; then
    echo "Installing editable dependencies..."
    # An empty constraints file has no effect on package installation.
    local constraints_args=()
    if [ -s composer_constraints.txt ]; then
      echo "Using pip constraints"
      constraints_args=(-c composer_constraints.txt)
    fi
    local old_ifs="$IFS"
    IFS=':'
    for dep in ${COMPOSER_EDITABLE_DEPENDENCIES}; do
      IFS="$old_ifs"
      if [ -d "${dep}" ]; then
        echo "Installing editable dependency: ${dep}"
        if $run_as_user [ -w "${dep}" ]; then
          $run_as_user pip3 install --user -e "${dep}" "${constraints_args[@]}"
        else
          sudo -E pip3 install -e "${dep}" "${constraints_args[@]}"
        fi
      else
        echo "Editable dependency path not found: ${dep}"
      fi
    done
    IFS="$old_ifs"
  fi
}

install_certificates() {
  local certs_dir="/home/airflow/certificates"
  if [ ! -d "${certs_dir}" ]; then
    echo "Certificates directory not found, skipping certificate installation."
    return
  fi

  shopt -s nullglob nocaseglob
  local cert_files=("${certs_dir}"/*.crt "${certs_dir}"/*.pem "${certs_dir}"/*.cer)
  shopt -u nullglob nocaseglob

  if [ ${#cert_files[@]} -eq 0 ]; then
    echo "No certificates found in ${certs_dir}, skipping certificate installation."
    return
  fi

  echo "Installing custom CA certificates from ${certs_dir}..."
  local certifi_bundle=$(python3 -c "import certifi; print(certifi.where())" 2>/dev/null || true)

  for cert in "${cert_files[@]}"; do
    if [ -f "${cert}" ]; then
      local filename=$(basename "${cert}")
      local target_name="${filename}"
      if [[ "${filename,,}" != *.crt ]]; then
        target_name="${filename}.crt"
      fi
      local target="/usr/local/share/ca-certificates/${target_name}"
      echo "Installing certificate: ${filename} -> ${target}"
      sudo cp "${cert}" "${target}"
      sudo chmod 0644 "${target}"
      if [ -f "${certifi_bundle}" ]; then
        sudo cat "${target}" | sudo tee -a "${certifi_bundle}" > /dev/null
        echo "" | sudo tee -a "${certifi_bundle}" > /dev/null
      fi
    fi
  done

  sudo update-ca-certificates
}

install_pip_config() {
  if [ ! -f composer_pip.conf ]; then
    echo "pip.conf not found, using the default pip configuration."
    return
  fi

  echo "Installing pip configuration from pip.conf..."
  # pip reads the global configuration file when run as any user, also with
  # sudo. The file is copied with sudo, because on the host it can be readable
  # only by its owner. It isn't printed, because it can contain credentials.
  sudo cp composer_pip.conf /etc/pip.conf
  # pip can't parse a file that starts with a UTF-8 BOM, which some Windows
  # editors add.
  sudo sed -i '1s/^\xEF\xBB\xBF//' /etc/pip.conf
  sudo chmod 0644 /etc/pip.conf
}

init_airflow() {

  $run_as_user mkdir -p "${AIRFLOW__CORE__DAGS_FOLDER}"
  $run_as_user mkdir -p "${AIRFLOW__CORE__PLUGINS_FOLDER}"
  $run_as_user mkdir -p "${AIRFLOW__CORE__DATA_FOLDER}"

  # That file exists in Composer < 1.19.2 and is responsible for linking name
  # `python` to python3 exec, in Composer >= 1.19.2 name `python` is already
  # linked to python3 and file no longer exist.
  if [ -f /var/local/setup_python_command.sh ]; then
      $run_as_user /var/local/setup_python_command.sh
  fi

  install_certificates
  install_pip_config
  install_airflow_deps
  install_editable_deps

  airflow_version=($(get_airflow_version))
  major="${airflow_version[0]}"
  minor="${airflow_version[1]}"

  if [ "$major" -eq "3" ]; then
    $run_as_user cp -r /etc/airflow/config /home/airflow/airflow/config
  else
    # Allow non-authenticated access to UI for Airflow 2.*
    if ! grep -Fxq "AUTH_ROLE_PUBLIC = 'Admin'" /home/airflow/airflow/webserver_config.py; then
      $run_as_user sh -c "echo \"AUTH_ROLE_PUBLIC = 'Admin'\" >> /home/airflow/airflow/webserver_config.py"
    fi
  fi

  if [ "$major" -eq "2" ] && [ "$minor" -lt "7" ]; then
    $run_as_user airflow db init
  else
    $run_as_user airflow db migrate
  fi
}

create_user() {
  local user_name="$1"
  local user_id="$2"

  local old_user_name
  old_user_name="$(whoami)"
  local old_user_id
  old_user_id="$(id -u)"

  echo "Adding user ${user_name}(${user_id})"
  sudo useradd -m -r -g airflow -G airflow --home-dir /home/airflow \
    -u "${user_id}" -o "${user_name}"

  echo "Updating the owner of the dirs owned by ${old_user_name}(${old_user_id}) to ${user_name}(${user_id})"
  sudo find /home -user "${old_user_id}" -exec chown -h "${user_name}" {} \;
  sudo find /var -user "${old_user_id}" -exec chown -h "${user_name}" {} \;
  if [ -d "$FAST_API_DIR" ]; then
  sudo find $FAST_API_DIR -user "${old_user_id}" \
    -exec chown -h -R "${user_name}" {} \;
  fi
}

main() {
  sudo chown airflow:airflow airflow
  sudo chmod +x "$run_as_user"

  if [[ -n "$PGDATA" ]]; then
    sudo chmod -R g+rwX "$PGDATA"
  fi

  # In Airflow 3, the airflow process needs access to create files in FAST_API_DIR
  # when using the SimpleAuthManager
  if [ -d "$FAST_API_DIR" ]; then
    sudo chown -R airflow:airflow "$FAST_API_DIR"
  fi

  if [ "${COMPOSER_CONTAINER_RUN_AS_HOST_USER}" = "True" ]; then
    create_user "${COMPOSER_HOST_USER_NAME}" "${COMPOSER_HOST_USER_ID}" || true
    echo "Running Airflow as user ${COMPOSER_HOST_USER_NAME}(${COMPOSER_HOST_USER_ID})"
  else
    echo "Running Airflow as user airflow(999)"
  fi

  airflow_version=($(get_airflow_version))
  major="${airflow_version[0]}"

  configure_custom_logging
  init_airflow

  $run_as_user airflow scheduler &
  $run_as_user airflow triggerer &

  if [[ "$major" -eq "3" || ${AIRFLOW__SCHEDULER__STANDALONE_DAG_PROCESSOR} = "True" ]]; then
    $run_as_user airflow dag-processor &
  fi

  if [ "$major" -eq "3" ]; then
    $run_as_user airflow api-server --apps execution -p 8081 --workers 1 &
    exec $run_as_user airflow api-server --apps core
  else
    exec $run_as_user airflow webserver
  fi
}

main "$@"
