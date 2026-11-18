# Composer Local Development CLI tool

[Google Cloud Privacy Notice](https://cloud.google.com/terms/cloud-privacy-notice)

## Overview

Composer Local Development CLI tool streamlines Apache Airflow DAG development
for Cloud Composer 2 and 3 by running an Airflow environment locally. This local
Airflow environment uses an image of a specific Cloud Composer version.

You can create a local Airflow environments based on an existing Cloud Composer
environment. In this case, the local Airflow environment takes the list of
installed PyPI packages and environment variable names from your Cloud Composer
environment.

You can use this local Airflow environment for testing and development
purposes, such as to test new DAG code, PyPI packages, or Airflow configuration
options.

> **WARNING:** Use local Airflow environments **only for testing and
development purposes**. Cloud Composer does not support using locally
deployed Cloud Composer images for production purposes.

- Composer Local Development CLI tool supports only Cloud Composer 2 and 3 images.

  - You can use any version of Cloud Composer 2 with Composer Local Development CLI tool.

  - Composer 3 support for Airflow 2 starts from image versions
    `composer-3-airflow-2.9.3-build.20`, `composer-3-airflow-2.10.2-build.13`
    and `composer-3-airflow-2.10.5-build.0`, and all versions of Airflow 2
    greater than `2.10.5`.

  - Airflow 3 is supported for `composer-3-airflow-3.1.0-build.8` and greater.

- Composer Local Development CLI tool creates local Airflow environments in a
    directory where you run the `composer-dev create` command. To access your
    local Airflow environment later, run the tool commands in the path where
    you initially created the local environment. All data for the
    local environment is stored in a subdirectory at the path where you created
    the local environment: `./composer/<local_environment_name>`.

- Your computer must have enough disk space to store Cloud Composer
    images. Composer Local Development CLI tool stores one image file for each
    Cloud Composer version. For example, if you have two local
    Airflow environments with different Cloud Composer versions,
    Composer Local Development CLI tool stores two Cloud Composer
    images.

- Composer Local Development CLI tool uses colorized output. You can disable
    colorized output with the `NO_COLOR=1` variable:
    `NO_COLOR=1 composer-dev <other commands>`.

- If you have only one local environment, you can omit the local environment's
    name from all `composer-dev` commands, except the `run-airflow-cmd`.

- Once local environment started, the Airflow triggerer is up along with
    scheduler and webserver. Please note that Airflow CLI command
    `airflow triggerer` was released in Airflow 2.2.0 and thus won't
    work with older versions.

- You can access the host machine services via `host.docker.internal` (also when running on Podman)
    instead of `localhost`. For more information please go to
    [Interaction with other service on the host machine](#interaction-with-other-service-on-the-host-machine)

## Google Cloud documentation page

See [Google Cloud documentation][1] for more information about using Composer
Local Development CLI tool and Cloud Composer.

## Prerequisites

In order to run the CLI tool, install the following prerequisites:

- Python 3.11-3.14
- [uv][13] (recommended) or `pip`
- [gcloud CLI][2]
- Docker or Podman

Docker or Podman must be installed and running in the local system.
To verify that they are running, you can run `docker ps` (for Docker) or `podman ps` (for Podman).
All of the instructions apply to both Docker and Podman unless specified otherwise,
and any Docker commands can be replaced by equivalent Podman commands.
For tips how to install Podman, see the [Running with Podman on Linux](#running-with-podman-on-linux) section.

## Configure credentials

If not already done,
[get new user credentials to use for Application Default Credentials][3]:

```bash
gcloud auth application-default login
```

Login in `gcloud` using your Google account:

```bash
gcloud auth login
```

All API calls done by the Composer Local Development CLI tool and DAGs are
executed from the account that you use in gcloud CLI. For
example, if a DAG in your local Airflow environment reads contents of a
Cloud Storage bucket, then this account must have permissions to
access the bucket. This is different from Cloud Composer environments, where an
environment's service account makes the calls.

The tool mounts your gcloud configuration directory in the container of your
local Airflow environment. gcloud commands that run in the container, including
commands in DAGs, don't write log files to this directory. To enable logging to
files, set `CLOUDSDK_CORE_DISABLE_FILE_LOGGING=False` in the
[environment variables](#configure-environment-variables) of your local Airflow
environment.

## Install from the source code

1. Clone this repository
2. In the top-level directory of the cloned repository, install the tool
   using one of the methods below.

### Using uv (recommended)

Install `composer-dev` as a standalone tool in an isolated environment:

```bash
uv tool install .
```

`uv` installs the `composer-dev` executable into its tool bin directory
(usually `~/.local/bin`). If this directory is not in your `PATH`, `uv`
displays a warning. You can run `uv tool update-shell` to add it to `PATH`.

To upgrade the tool after pulling new changes, run:

```bash
uv tool install --reinstall .
```

### Using pip

```bash
pip install .
```

Depending on your `pip` configuration, the path at which the tool is installed
might not be in `PATH` variable. If this is the case, `pip` displays a warning
message. You can use information from this warning message to add this
directory to the `PATH` variable in your operating system.

## Development setup

The project uses [uv][13] to manage the development environment.
Dependencies are pinned in `uv.lock`.

Create a virtual environment (`.venv`) with the project installed in editable
mode together with all development dependencies (tests, docs, `pre-commit`):

```bash
uv sync
```

Run the CLI or the unit tests from that environment:

```bash
uv run composer-dev --help
uv run pytest tests/unit
```

To run the full test matrix with `nox`, run:

```bash
uv run nox -s unit
```

If you add or change dependencies in `pyproject.toml`, update the lock file
and commit it together with your change:

```bash
uv lock
```

## Create a local Airflow environment with a specific Cloud Composer version

To list available versions of Cloud Composer, run:

```bash
composer-dev list-available-versions --include-past-releases --limit 10
```

To create a local Airflow environment with default parameters, run:

```bash
composer-dev create \
  --from-image-version IMAGE_VERSION \
  LOCAL_ENVIRONMENT_NAME
```

Other parameters:

```bash
composer-dev create \
  --from-image-version IMAGE_VERSION \
  --project PROJECT_ID \
  --port WEB_SERVER_PORT \
  --dags-path LOCAL_DAGS_PATH \
  --plugins-path LOCAL_PLUGINS_PATH \
  --data-path LOCAL_DATA_PATH \
  --database DATABASE_ENGINE \
  --editable-dependencies EDITABLE_DEPENDENCY_PATHS \
  LOCAL_ENVIRONMENT_NAME
```

Replace:

- `IMAGE_VERSION` with the name of the Cloud Composer image.
- `PROJECT_ID` with the [Project ID][4].
- `WEB_SERVER_PORT` with the port that Airflow web server must listen at.
- `LOCAL_DAGS_PATH` with the path to a local directory where the DAG files are
    located.
- `LOCAL_PLUGINS_PATH` with the path to a local directory where the plugins
    files are located.
- `LOCAL_DATA_PATH` with the path to a local directory where the data files are
    located. If omitted, a `data` directory inside the environment directory is
    used.
- `DATABASE_ENGINE` with the database engine you wanted to use. You can use
    `sqlite3` or `postgresql` (default).
- `EDITABLE_DEPENDENCY_PATHS` with the path to a local directory containing a
    Python package to install in editable mode. Paths can be absolute or
    relative (relative paths are resolved against the current working
    directory). This folder must be accessible by the container engine. To
    specify multiple editable packages, repeat this option (e.g.,
    `--editable-dependencies ./pkg1 --editable-dependencies ./pkg2`).
    Installing the packages with pip install -e will guarantee that changes
    to these packages would apply immediately inside the project.
- `LOCAL_ENVIRONMENT_NAME` with the name of this local Airflow environment.

> If you want to use `LocalExecutor` as Airflow's Core Executor, you need
> to use the `DATABASE_ENGINE` variable as `postgresql`. This is required
> for the `LocalExecutor` to work properly.

Example:

```bash
composer-dev create \
  --from-image-version composer-2.0.29-airflow-2.2.5 \
  example-local-environment
```

## Create a local Airflow environment from a Cloud Composer environment

**Caution:** Composer Local Development CLI tool **does not produce a local
copy of your Cloud Composer environment**.

Only the following information is taken from a Cloud Composer
environment:

- [Image version][5] (versions of Cloud Composer and Airflow used in your
    environment).
- List of [custom PyPI packages][6] installed in your environment.
- Versions of all PyPI packages installed in your environment, both
    preinstalled and custom. They are saved as
    [pip constraints](#pin-versions-of-pypi-package-dependencies) in the
    `constraints.txt` file, so the local environment uses the same versions of
    these packages.

    **Note:** Listing the packages requires a running Cloud Composer
    environment and permissions to run Airflow CLI commands in it. If the
    packages can't be listed, the `constraints.txt` file is created empty.

- Commented list of names of [environment variables][7] set in your environment.

    **Important:** Cloud Composer **does not copy the values** of
    environment variables. You can manually uncomment environment variables
    [in the configuration file](#configure-environment-variables) and set their
    values, as required.

Other information and configuration parameters from the environment, such as
DAG files, DAG run history, Airflow variables, and connections, are not copied
from your Composer environment. If your environment installs PyPI packages
from a private repository, also copy its `pip.conf` file, as described in
[Install PyPI packages from a private repository](#install-pypi-packages-from-a-private-repository).

To create a local Airflow environment from an existing
Cloud Composer environment:

```bash
composer-dev create LOCAL_ENVIRONMENT_NAME \
    --from-source-environment ENVIRONMENT_NAME \
    --location LOCATION \
    --project PROJECT_ID \
    --port WEB_SERVER_PORT \
    --dags-path LOCAL_DAGS_PATH \
    --plugins-path LOCAL_PLUGINS_PATH \
    --data-path LOCAL_DATA_PATH
```

Replace:

- `LOCAL_ENVIRONMENT_NAME` with a name for the local Airflow environment.
- `ENVIRONMENT_NAME` with the name of the Cloud Composer environment.
- `LOCATION` with the region where the Cloud Composer environment is
    located.
- `PROJECT_ID` with the [Project ID][4].
- `WEB_SERVER_PORT` with a port for the local Airflow web server.
- `LOCAL_DAGS_PATH` with a path to a local directory where the DAGs are
    located.
- `LOCAL_PLUGINS_PATH` with a path to a local directory where the plugins are
    located.
- `LOCAL_DATA_PATH` with a path to a local directory where the data files are
    located. If omitted, a `data` directory inside the environment directory is
    used.

Example:

```bash
composer-dev create example-local-environment \
  --from-source-environment example-environment \
  --location us-central1 \
  --project example-project \
  --port 8081 \
  --dags-path example_directory/dags \
  --plugins-path example_directory/plugins
```

## Enable the container user to access mounted files and directories from the host

By default, the Composer container runs as the user `airflow` with UID 999. The user needs to have access the files and
directories mounted from the host, e.g., `~/.config/gcloud/application_default_credentials.json`.

Known issues:

- `google.auth.exceptions.DefaultCredentialsError: Your default credentials were not found`: it might be because you are
  running the container with the default user `airflow (999)` and the host directory `~/.config/gcloud/` is missing the
  execute permission for the user.
- `[Errno 13] Permission denied: '/home/airflow/.config/gcloud/application_default_credentials.json'`: it might be
  because you are running the container with the default user `airflow (999)` and the host file
  `~/.config/gcloud/application_default_credentials.json` is missing the read permission for the user.

On Linux or MacOS, it's recommended that you run the container as the current host user by adding
`COMPOSER_CONTAINER_RUN_AS_HOST_USER=True` in `composer/<LOCAL_ENVIRONMENT_NAME>/variables.env`. But the feature is not
available on Windows, so you might need to update the permissions of the mounted files and directories on the host to
allow access by the user inside of the container.

## Interaction with Kubernetes clusters

By default, the file `~/.kube/config` is not mounted. The user can specify path to Kubernetes configuration file by
exporting `KUBECONFIG` environment variable before starting environment.

```bash
export KUBECONFIG=~/.kube/config
```

## Interaction with other service on the host machine

Please note that the `localhost` in composer environment is pointing
to the container itself, not the host machine due to how network
works on Docker or Podman containers. For convenience, we
configure the container's network to access the machine via `host.docker.internal`
domain alias. Here are some example;

- for `Redis` you can use `host.docker.internal:6379` instead of
  `localhost:6379` assuming the `Redis` is running on port `6379`.
- for `PostgreSQL` you can use `host.docker.internal:25432` instead of
  `localhost:25432` assuming `PostgreSQL` is running on port `25432`.
- or any other service by following this pattern: `host.docker.internal:<PORT>`

> If you are running your target service inside another docker container
> make sure that the port is also exposed to the host machine.

## Start a local Airflow environment

To start a local Airflow environment, run:

```bash
composer-dev start LOCAL_ENVIRONMENT_NAME
```

You can customize the startup timeout with the `--start-timeout` option:

```bash
composer-dev start LOCAL_ENVIRONMENT_NAME --start-timeout SECONDS
```

Replace:

- `SECONDS` with the maximum number of seconds to wait for environment startup
  (default is 600 seconds). Use `0` to disable the timeout.

## Stop or restart a local Airflow environments

When you restart a local Airflow environment, Composer Local Development CLI
tool restarts the Docker container where the environment runs. All Airflow
components are stopped and started again. As a result, all DAG runs that are
executed during a restart are marked as failed.

To restart or start a stopped local Airflow environment, run:

```bash
composer-dev restart LOCAL_ENVIRONMENT_NAME
```

You can also use the `--start-timeout` option with `restart`:

```bash
composer-dev restart LOCAL_ENVIRONMENT_NAME --start-timeout SECONDS
```

To stop a local Airflow environment, run:

```bash
composer-dev stop LOCAL_ENVIRONMENT_NAME
```

**Note:** The `stop` command does not [delete the local Airflow environment](#delete-a-local-airflow-environment).

## Add and update DAGs

DAGs, plugins, and data are stored in the directories that you specified in the
`--dags-path`, `--plugins-path`, and `--data-path` parameters respectively when
you created your local Airflow environment. By default, these directories are
`./composer/<local_environment_name>/dags`,
`./composer/<local_environment_name>/plugins`, and
`./composer/<local_environment_name>/data`. The data directory is mounted into
the container at `/home/airflow/gcs/data`.

You can get the directories used by your environment with the
[`describe` command](#get-a-list-and-status-of-local-airflow-environments).

To add and update DAGs, plugins, and data, change files in these directories.
You do not need to restart your local Airflow environment for changes to take
effect.

## View local Airflow environment logs

You can view recent logs from a Docker container that runs your local Airflow
environment. In this way, you can monitor container-related events and check
Airflow logs for errors such as dependency conflicts caused by PyPI packages
installation.

**Note:** Composer Local Development CLI tool does not write DAG run and task
logs to files. You can view these logs in the Airflow UI of your local Airflow
environment.

To view logs from a Docker container that runs your local Airflow environment,
run:

```bash
composer-dev logs LOCAL_ENVIRONMENT_NAME --max-lines 10
```

To follow the log stream, omit the `--max-lines` argument:

```bash
composer-dev logs LOCAL_ENVIRONMENT_NAME
```

## Run an Airflow CLI command

You can run [Airflow CLI commands][8] in your local Airflow environment.

**Note:** The command syntax is different from
[gcloud CLI syntax for Airflow CLI commands][9].

To run an Airflow CLI command:

```bash
composer-dev run-airflow-cmd LOCAL_ENVIRONMENT_NAME \
  SUBCOMMAND SUBCOMMAND_ARGUMENTS
```

Example:

```bash
composer-dev run-airflow-cmd example-local-environment dags list -o table
```

## Configure local Airflow environments

Composer Local Development CLI tool takes configuration parameters for a local
Airflow environment from the local environment's directory
(`./composer/<local_environment_name>`).

Configuration is applied when a local Airflow environment is started. For
example, if you add conflicting PyPI package requirements, then Composer Local
Development CLI tool reports errors when you start the local environment.

**Important:** Composer Local Development CLI tool does not store the
`airflow.cfg` file in this directory. This file is located in the Docker image
of the environment. You can change Airflow configuration options by
[configuring environment variables](#configure-environment-variables).

### Get a list and status of local Airflow environments

To list all available local Airflow environments and display their status:

```bash
composer-dev list
```

To describe a specific environment, and get details such as image version, DAGs
path, and web server URL of an environment:

```bash
composer-dev describe LOCAL_ENVIRONMENT_NAME
```

### List images used by local Airflow environments

To list all images used by Composer Local Development CLI tool, run:

```bash
docker images --filter=reference='*/cloud-airflow-releaser/*/*'
```

### Install plugins and change data

Plugins and data for a local Airflow environment are taken from the
local environment's directory: `./composer/<local_environment_name>/data` and
`./composer/<local_environment_name>/plugins`).

To change the contents of `/data` and `/plugins` directories, add or remove
files in these directories. Your container runtime automatically propagates file changes to
your local Airflow environment.

Composer Local Development CLI tool does not support specifying a different
directory for data and plugins.

### Configure environment variables

To configure environment variables, edit the `variables.env` file in the
environment directory:
`./composer/<local_environment_name>/variables.env`.

**Caution:** As a safety measure, values of environment variables **are not
copied** from your Cloud Composer environment, and the list of variable names
is commented. For example, you might want to specify different values so that
your DAGs do not interact with your production environments, or to omit setting
some of the variables.

The `variables.env` file must contain key-value definitions, one line for each
environment variable. To change Airflow configuration options, use the
`AIRFLOW__SECTION__KEY` format. For more information about the available
environment variables, see [Airflow configuration reference][10]

```bash
EXAMPLE_VARIABLE=True
ANOTHER_VARIABLE=test
AIRFLOW__WEBSERVER__DAG_DEFAULT_VIEW=graph
```

To apply the changes, [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Install or remove PyPI packages

To install or remove PyPI packages, modify the `requirements.txt` file in the
environment directory: `./composer/<local_environment_name>/requirements.txt`.

Requirements must follow the format specified in [PEP-508][12] where each
requirement is specified in lowercase and consists of the package name with
optional extras and version specifiers.

If you created your local Airflow environment
[from a Cloud Composer environment](#create-a-local-airflow-environment-from-a-cloud-composer-environment),
the `constraints.txt` file pins versions of all packages installed in that
environment, including transitive dependencies. When you upgrade or add a
package, also update or remove the conflicting entries in `constraints.txt`.
Otherwise, the installation fails with a pip conflict when the environment
restarts. For more information, see
[Pin versions of PyPI package dependencies](#pin-versions-of-pypi-package-dependencies).

To apply the changes, [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Install PyPI packages from a private repository

To install PyPI packages from a private repository, such as an Artifact
Registry repository, create a [pip configuration file][16] in the environment
directory: `./composer/<local_environment_name>/pip.conf`, and add the packages
to the `requirements.txt` file. This works in the same way as
[installing packages from a private repository][17] in Cloud Composer, where
you upload the `pip.conf` file to the environment's bucket.

For example, to install packages from an Artifact Registry repository, specify
the repository URL with `/simple/` at the end:

```ini
[global]
index-url = https://us-central1-python.pkg.dev/example-project/example-repository/simple/
```

When the environment starts, Composer Local Development CLI tool mounts the
`pip.conf` file in the container and uses it as the pip configuration for
installing PyPI packages. To access Artifact Registry repositories, the
container uses your [Application Default Credentials](#configure-credentials),
so make sure that your account has permissions to read from the repository.

Keep in mind that:

- The `index-url` parameter replaces PyPI. To install packages both from your
    repository and from PyPI, use an [Artifact Registry virtual repository][18]
    or the `extra-index-url` parameter.
- [Environment variables](#configure-environment-variables) that start with
    `PIP_` override options from the `pip.conf` file. For example, to trust a
    custom CA certificate,
    [install the certificate](#install-custom-ca-certificates) instead of
    using the `cert` option. Paths in the `pip.conf` file must exist in the
    container.
- Local packages passed with the `--editable-dependencies` option can be
    installed by the container user, which then needs access to your
    credentials to download their dependencies from Artifact Registry. For more
    information, see
    [Enable the container user to access mounted files and directories from the host](#enable-the-container-user-to-access-mounted-files-and-directories-from-the-host).
- If you
    [created your local Airflow environment from a Cloud Composer environment](#create-a-local-airflow-environment-from-a-cloud-composer-environment)
    that installs packages from a private repository, copy the `pip.conf` file
    from the environment's bucket. To get the name of the bucket, run:

    ```bash
    gcloud composer environments describe ENVIRONMENT_NAME \
        --location LOCATION \
        --project PROJECT_ID \
        --format="value(config.dagGcsPrefix.segment(2))"
    ```

    Then copy the file:

    ```bash
    gcloud storage cp gs://BUCKET_NAME/config/pip/pip.conf \
        ./composer/LOCAL_ENVIRONMENT_NAME/pip.conf
    ```

    Replace:

  - `ENVIRONMENT_NAME` with the name of the Cloud Composer environment.
  - `LOCATION` with the region where the Cloud Composer environment is
    located.
  - `PROJECT_ID` with the [Project ID][4].
  - `BUCKET_NAME` with the name of the environment's bucket.
  - `LOCAL_ENVIRONMENT_NAME` with the name of the local Airflow environment.

The `pip.conf` file is optional. To apply changes to it, including creating or
deleting the file,
[restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Pin versions of PyPI package dependencies

To control which versions of PyPI packages, including transitive
dependencies, are installed in your local Airflow environment, add
[pip constraints][14] to the `constraints.txt` file in the environment
directory: `./composer/<local_environment_name>/constraints.txt`.
This lets you pin dependencies used during development to the versions used in
your Cloud Composer environment, which lets you catch dependency-related
problems before they are deployed.

Constraints only limit the versions of packages that are installed because
they are listed in `requirements.txt` (or are their dependencies) or are
local packages passed with the `--editable-dependencies` option. Packages
listed only in `constraints.txt` aren't installed. If the file is empty, it
has no effect.

For example, to pin the version of a transitive dependency, create a
`./composer/<local_environment_name>/constraints.txt` file with the following
contents:

```bash
urllib3==2.2.3
```

Each constraint must be a package name with a version specifier. Pip doesn't
accept extras (for example, `package[extra]`) or editable (`-e`) entries in
constraints files.

The `constraints.txt` file is created when you create a local Airflow
environment. If you create it
[from a Cloud Composer environment](#create-a-local-airflow-environment-from-a-cloud-composer-environment),
the file contains versions of all PyPI packages installed in that environment.
Otherwise, the file is empty. For environments created with an earlier version
of Composer Local Development CLI tool, the file is created when the
environment starts, but constraints are applied only after you
[restart the environment](#stop-or-restart-a-local-airflow-environments).

Make sure that constraints don't conflict with the Airflow version and
packages preinstalled in the Cloud Composer image. Otherwise, the
installation of PyPI packages fails when the environment starts.

To apply the changes, [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

To use the same versions of all packages as in your Cloud Composer environment,
see
[Use PyPI package versions from a Cloud Composer environment](#use-pypi-package-versions-from-a-cloud-composer-environment).

### Use PyPI package versions from a Cloud Composer environment

The `requirements.txt` file usually doesn't pin exact versions of all
packages. Requirements can have no version specifier or a version range, and
dependencies of the listed packages (transitive dependencies) aren't listed at
all. Pip resolves these versions when it installs the packages and picks the
latest versions that match the requirements at that moment. Because of this,
even if your local Airflow environment uses the same `requirements.txt` as your
Cloud Composer environment, the installed versions might differ, because
packages were installed at different times.

If you
[create a local Airflow environment from a Cloud Composer environment](#create-a-local-airflow-environment-from-a-cloud-composer-environment),
the `constraints.txt` file is generated automatically with the exact versions of
all packages installed in that environment.

To create or update the constraints file manually, for example, for an
environment created with a specific Cloud Composer version, or after you
change PyPI packages in your Cloud Composer environment:

1. Make sure that your local Airflow environment uses the same image version
    as your Cloud Composer environment. Otherwise, the constraints might
    conflict with packages preinstalled in the image.

2. List packages installed in your Cloud Composer environment by using the
    [`gcloud composer environments list-packages`][15] command, and save them
    in the `name==version` format to the `constraints.txt` file of your local
    Airflow environment:

    ```bash
    gcloud composer environments list-packages ENVIRONMENT_NAME \
        --location LOCATION \
        --project PROJECT_ID \
        | tail -n +3 | awk '{print $1 "==" $2}' \
        > ./composer/LOCAL_ENVIRONMENT_NAME/constraints.txt
    ```

    Replace:

    - `ENVIRONMENT_NAME` with the name of the Cloud Composer environment.
    - `LOCATION` with the region where the Cloud Composer environment is
        located.
    - `PROJECT_ID` with the [Project ID][4].
    - `LOCAL_ENVIRONMENT_NAME` with the name of the local Airflow environment.

3. To apply the changes, [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Install custom CA certificates

If your network uses a corporate inspection proxy or internal services that
require custom root CA certificates, you can configure your local Airflow
environment to load and use the certificates. To do it, create a `certificates`
directory inside the environment directory
(`./composer/<local_environment_name>/certificates`) and place your PEM-encoded
certificate files (`.crt`, `.pem`, or `.cer`) in it.

When the environment starts, Composer Local Development CLI tool automatically
mounts and installs the certificates into the container's system trust store
(`/etc/ssl/certs/ca-certificates.crt`) and configures Python libraries
(`requests`, `urllib3`, `aiohttp`, `httpx`, `google-auth`, `grpcio`), `pip`,
`curl`, and `gcloud` to trust them before initializing Airflow components.

If you use other tools or libraries that rely on their own certificate bundles
and are not configured by default (for example, AWS CLI or `boto3`), point
their CA bundle [environment variables](#configure-environment-variables) to
`/etc/ssl/certs/ca-certificates.crt` in
`./composer/<local_environment_name>/variables.env`:

```bash
AWS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
```

Both the `certificates` directory and the certificate files inside it are
optional. If no certificates are present, certificate installation is skipped.

To apply changes to your certificates,
[restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Configure a corporate inspection proxy

If your network routes outbound traffic through a corporate TLS-inspecting
proxy, configure both the host machine (for `composer-dev` CLI commands) and the
local Airflow container (for package installation and DAG execution):

1. **Configure the host environment** before running `composer-dev` commands
   (such as `composer-dev list-available-versions`, `composer-dev create`, or
   `composer-dev start`):

   ```bash
   export HTTP_PROXY="http://proxy.example.com:8080"
   export HTTPS_PROXY="http://proxy.example.com:8080"
   export SSL_CERT_FILE="/path/to/combined-ca-bundle.pem"
   export CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE="/path/to/combined-ca-bundle.pem"
   ```

   Point `SSL_CERT_FILE` (and `CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE` if you run
   `gcloud` directly) to a PEM bundle that contains both standard public root
   CAs and your corporate root CA (for example,
   `/etc/ssl/certs/ca-certificates.crt` on Debian/Ubuntu after installing your
   corporate CA on the host). When proxy variables are set, `composer-dev`
   automatically populates lowercase `http_proxy`, `https_proxy`, `all_proxy`,
   and `no_proxy` variants, ensures `localhost` and `127.0.0.1` are in
   `NO_PROXY`, and propagates `SSL_CERT_FILE` to `REQUESTS_CA_BUNDLE` and
   `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`.

2. **Install the proxy root CA certificate in the local environment** by copying
   your PEM-encoded corporate CA certificate into
   `./composer/<local_environment_name>/certificates/` (see
   [Install custom CA certificates](#install-custom-ca-certificates)).

3. **Configure proxy variables for the Airflow container** in
   `./composer/<local_environment_name>/variables.env`:

   ```bash
   HTTP_PROXY=http://proxy.example.com:8080
   HTTPS_PROXY=http://proxy.example.com:8080
   ```

   If your proxy agent runs locally on the host machine, use
   `http://host.docker.internal:<port>` instead of `localhost` or `127.0.0.1` so
   the container can reach the host proxy.

   When any proxy variable (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`,
   `http_proxy`, `https_proxy`, or `all_proxy`) is set, the container
   automatically syncs uppercase and lowercase proxy variables and appends
   `localhost`, `127.0.0.1`, `host.docker.internal`, and
   `composer-local-dev-db-<local_environment_name>` to `NO_PROXY` and
   `no_proxy` (preserving any custom `NO_PROXY` entries you specify) so
   internal Airflow, PostgreSQL, and local host-service traffic bypass the
   proxy.

4. Start or [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments)
   to apply the configuration.

### Switch to a different Cloud Composer image

You can use any Cloud Composer 2 image with Composer Local Development CLI
tool and switch between the images. This approach is different from
[upgrading][11] your Cloud Composer environment, because configuration
parameters of your local Airflow environment are applied when it starts.

For example, after a new Cloud Composer version is released, you can switch
your environment to use the new version, and keep existing local Airflow
environment configuration. As another example, you can switch between
different Airflow versions within a specific Cloud Composer version.

To change the environment's image used by your local Airflow environment:

1. Edit the local environment configuration file:
    `./composer/<local_environment_name>/config.json`.

2. Change the value of the `composer_image_version` parameter. To view
    available values, you can
    [list available Cloud Composer versions](#create-a-local-airflow-environment-with-a-specific-cloud-composer-version).

3. If the `constraints.txt` file pins versions of packages preinstalled in the
    previous image (for example, when the environment was created from a
    Cloud Composer environment), update or clear the file. Otherwise, the
    constraints might conflict with packages in the new image. To update the
    file, see
    [Use PyPI package versions from a Cloud Composer environment](#use-pypi-package-versions-from-a-cloud-composer-environment).

4. To apply the changes, [restart your local Airflow environment](#stop-or-restart-a-local-airflow-environments).

### Delete a local Airflow environment

**Caution:** Make sure that you saved all required data from the environment,
such as logs and configuration.

To delete a local Airflow environment, run the following command:

```bash
composer-dev remove LOCAL_ENVIRONMENT_NAME
```

If the environment is running, add the `--force` flag to force its removal.

### Delete Docker images

To delete all images downloaded by Composer Local Development CLI tool, run:

```bash
docker rmi $(docker images --filter=reference='*/cloud-airflow-releaser/*/*' -q)
```

## Running with Podman

### Running with Podman on Linux

You can run Composer Local Development CLI tool using Podman instead of Docker.
Below are the instructions for configuring and troubleshooting rootless Podman.

#### Prerequisites & System Configuration

##### Enable the Podman User Service Socket

`composer-dev` communicates via standard Docker API calls.
You must activate Podman's background service socket wrapper at the user level
so it can mimic the Docker daemon seamlessly.

First, verify if the user-level socket is already active:

```bash
systemctl --user is-active podman.socket
```

If the command returns `inactive` or `failed`, enable and start the socket:

```bash
# Enable and start Podman's user-level systemd socket
systemctl --user enable --now podman.socket
```

##### Environment Variables

Add the following exports to your shell environment variables:

```bash
export DOCKER_HOST="unix:///run/user/$UID/podman/podman.sock"
```

#### Managing the Environment

With the environment configured, use the standard `composer-dev` workflow:

```bash
# Create the environment
composer-dev create --from-image-version <IMAGE_VERSION> podman-test-env

# Start the environment
composer-dev start podman-test-env
```

#### Maintenance & Troubleshooting

If your local environment becomes unresponsive, fails to initialize Postgres databases,
or throws permission/DNS routing errors, follow these cleanup actions.

##### Corporate Users: Fixing Permission or `lchown` Errors

To prevent rootless Podman from auto-allocating user namespaces that overlap with
your primary corporate user ID (causing `lchown: invalid argument` or permission errors),
you must manually push your subordinate ranges above the 4-million block.

1. Open `/etc/subuid` and `/etc/subgid` with root privileges (e.g., `sudo nano /etc/subuid`).
2. Update or add your username entry to look exactly like this:

   ```plaintext
   YOUR_USERNAME:4000000:3000000
   ```

3. Save both files and run the following to apply the new namespace mapping rules to Podman:

   ```bash
   podman system migrate
   ```

##### Wiping Stuck Files and Permission Denied Errors

If you updated your subuid ranges while old containers existed, your current namespace
will be blocked from accessing its own data cache. Run the "nuclear option" to force-clear
the local storage graph using host-level root privileges.
WARNING: Running "podman volume rm --all --force" will remove
all your volumes - proceed with caution if you have other work stored.

```bash
podman rm -fa
podman volume rm --all --force
podman system migrate
```

##### Fixing DNS Failures ("Name or service not known")

If your Airflow container throws a `psycopg2.OperationalError` stating it
cannot translate or resolve the hostname for the database container (`your-env-name`),
Podman's internal virtual bridge network is out of sync.

Flush the runtime states and force `netavark` and `aardvark-dns` to regenerate clean routing tables.
WARNING: The following commands will remove all networks - proceed with caution if you have other work stored.

```bash
podman rm -fa
podman network prune --force

rm -rf /run/user/$UID/containers/*
rm -rf /run/user/$UID/netavark/*
rm -rf <path/to/composer-local-development>/composer/*

podman system migrate
```

#### Verifying your Engine Status

To prove definitively that Podman is managing your workflow rootless (and not bypassing your configuration into system Docker):

##### Verify Network DNS Backend

```bash
podman info | grep -A 3 -i "dns"
```

Should show `backend: netavark` and a valid executable path to `aardvark-dns`.

##### Verify Process Ownership Mapping

With your environment running, look at the host process owner:

```bash
ps -ef | grep -i "postgres"
```

The leftmost column should display a high UID number (e.g., `4000069`)
corresponding to your subuid map range, proving it is running entirely rootless.

### Running with Podman on Windows

#### Prerequisites & Installation

1. Make sure Podman is installed and running.
   To install it, follow the Podman for Windows installation instructions in [Podman documentation](https://podman.io/docs/installation#windows).

2. Set **WSL 2** configuration (.wslconfig)
   Before initializing your Podman machine, you MUST ensure **WSL 2** has a defined memory
   and swap boundary. Without this, multi-container deployments can hit heavy memory spikes
   during image extraction. Also it is important to set restriction for concurrent downloads limit.
   Change or create file `%USERPROFILE%\.wslconfig`

   ```Ini
   [wsl2]
   memory=4GB
   swap=2GB

   [registry]
   max_concurrent_downloads = 2
    ```

3. Initialize the Podman machine:

   ```powershell
   podman machine init
   ```

4. Start the machine:

   ```powershell
   podman machine start
   ```

Now you are ready to work with composer-dev CLI commands. The tool will automatically
detect your Podman environment on Windows and adapt the architecture mappings.

#### Troubleshooting & Common Issues

If the database or Airflow container exits immediately with pipe errors during deployment,
Podman might be hitting a memory limit. To fix it, you can try increasing the memory and swap limits in
the .wslconfig file:

1. Stop your Podman machine and **WSL 2** virtual machine by running:

   ```powershell
    podman machine stop
    wsl --shutdown
    ```

2. Make changes in `%USERPROFILE%\.wslconfig` to adapt your swap and memory limits. For reference,
   follow [WSL config reference](https://learn.microsoft.com/en-us/windows/wsl/wsl-config).

3. Start your Podman machine by running:

   ```powershell
   podman machine start
   ```

If you encounter errors, you can try hard-resetting the Windows virtualization and networking stack.
To do it, open PowerShell as an Administrator and run:

   ```powershell
   Restart-Service -Name vmms -Force
   Restart-Service -Name hns -Force
   wsl --shutdown
   ```

## Shell Tab Completion

The `composer-dev` CLI supports tab completion for Bash, Zsh, and Fish shells.
This makes it easy to discover available subcommands and options without
consulting the help text.

![Shell Tab Completion Demo](docs/images/shell-tab-completion-v2.gif)

### Zsh

Generate the completion script and source it in your `~/.zshrc`:

```bash
_COMPOSER_DEV_COMPLETE=zsh_source composer-dev > ~/.composer-dev-complete.zsh
```

Then add it to your `~/.zshrc`:

```bash
# You can add it yourself directly source ~/.composer-dev-complete.zsh
# Or you can just run the command
echo 'source ~/.composer-dev-complete.zsh' >> ~/.zshrc
```

### Bash

Generate the completion script and source it in your `~/.bashrc`:

```bash
_COMPOSER_DEV_COMPLETE=bash_source composer-dev > ~/.composer-dev-complete.bash
```

Then add it to your `~/.bashrc`:

```bash
# You can add it yourself directly source ~/.composer-dev-complete.bash
# Or you can just run the command
echo 'source ~/.composer-dev-complete.bash' >> ~/.bashrc
```

### Fish

Generate the completion script and save it to the Fish completions directory:

```bash
_COMPOSER_DEV_COMPLETE=fish_source composer-dev > ~/.config/fish/completions/composer-dev.fish
```

## Troubleshooting

This section provides solutions to common issues.

### Unable to start a local environment on MacOS X

If you installed the `composer-dev` package to a directory where Docker or Podman cannot
access it, then your local environment might not start.

For example, if Python is installed in the `/opt` directory, such as when you
install it with default Homebrew configuration on MacOS X, then the
`composer-dev` package is also installed in the `/opt` directory. Because
Docker complies with Apple's sandbox rules, the `/opt` directory isn't
available by default. In addition, you cannot add it through the UI (Settings >
Resources > File sharing).

In this case, Composer Local Development CLI tool generates the following
error message:

```none
Failed to create container with an error: 400 Client Error for ...
Bad Request ("invalid mount config for type "bind": bind source path does not exist:
/opt/homebrew/lib/python3.9/site-packages/composer_local_dev/docker_files/entrypoint.sh

Possible reason is that composer-dev was installed in the path that is
not available to Docker. See...")
```

You can use one of the following solutions:

- Install Python or the `composer-dev` package to a different directory, so
    that Docker can access the package.
- Manually edit the
    `~/Library/Group\ Containers/group.com.docker/settings.json` file and
    add `/opt` to `filesharingDirectories`.

---
[1]: https://cloud.google.com/composer/docs/composer-2/run-local-airflow-environments
[2]: https://cloud.google.com/sdk/docs/install
[3]: https://cloud.google.com/sdk/gcloud/reference/auth/application-default/login
[4]: https://cloud.google.com/resource-manager/docs/creating-managing-projects
[5]: https://cloud.google.com/composer/docs/concepts/versioning/composer-versions
[6]: https://cloud.google.com/composer/docs/composer-2/install-python-dependencies
[7]: https://cloud.google.com/composer/docs/composer-2/set-environment-variables
[8]: https://airflow.apache.org/docs/apache-airflow/stable/cli-and-env-variables-ref.html
[9]: https://cloud.google.com/composer/docs/composer-2/access-airflow-cli
[10]: https://airflow.apache.org/docs/apache-airflow/stable/configurations-ref.html
[11]: https://cloud.google.com/composer/docs/composer-2/upgrade-environments
[12]: https://www.python.org/dev/peps/pep-0508/#grammar
[13]: https://docs.astral.sh/uv/getting-started/installation/
[14]: https://pip.pypa.io/en/stable/user_guide/#constraints-files
[15]: https://docs.cloud.google.com/sdk/gcloud/reference/composer/environments/list-packages
[16]: https://pip.pypa.io/en/stable/topics/configuration/
[17]: https://cloud.google.com/composer/docs/composer-2/install-python-dependencies#install-private-repo
[18]: https://cloud.google.com/artifact-registry/docs/repositories/virtual-repo
