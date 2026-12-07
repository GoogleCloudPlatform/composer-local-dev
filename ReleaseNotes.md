# Release notes

## 0.13.1

### Fixes

- Bind exposed Airflow webserver (`8080/tcp`) and PostgreSQL (`5432/tcp`) host ports to `127.0.0.1`

## 0.13.0

### New

- Support corporate TLS-inspecting proxy setup
- Support custom CA certificates via an optional `certificates` directory
- Support custom `pip.conf` files for private PyPI repositories
- Support `constraints.txt` for locking pip dependency versions
- Generate initial `constraints.txt` from the source Cloud Composer environment (`--from-source-environment`)
- Use Composer local dev logging config when available in the image (`use_custom_logging`, enabled by default)

### Changes

- Migrate packaging metadata to `pyproject.toml` (PEP 621) and add `uv.lock`

### Fixes

- Keep Airflow variables readable after restart
- Print actual container port in start message
- Show port-in-use error on Podman
- Enforce CPU limit of the Airflow container
- Mount `KUBECONFIG` file as `~/.kube/config`
- Disable gcloud file logging in containers
- Fix `remove` command failure on Linux with Podman when using PostgreSQL
- Run Airflow as the host user on rootless Podman
- Pre-pull Docker images before the start timeout begins
- Update `describe` command message for missing Kubernetes credentials
- Pull database image only when not available locally
- Wait for PostgreSQL TCP readiness on start (#142)

### Miscellaneous

- Compute and expose `COMPOSER_DEPS_HASH` for dependency change detection
- Mount only the data directory in the database container
- Fix SQLite value for `--database` option in `README.md`
- Update `virtualenv` from 21.2.4 to 21.14.13 in `.kokoro/tests/requirements.txt`
- Extend E2E tests and fix CI Docker mounts, teardown, and Windows entrypoint test skip

## 0.12.1

### New

- Add --data-path flag to mount local directory to /home/airflow/gcs/data (#140)
- Add configurable start timeout (#136)

### Fixes

- fix: write airflow deps as runtime user (#135)

### Miscellaneous

- Bump apache-airflow-providers-google from 22.0.0 to 22.2.1 in /tests/e2e
- Update license template year
- Add --image flag to start and restart commands (intended for internal use)

## 0.12.0

### New

- The ability to run local development using Podman
- Podman support for Windows (#56)
- Set dynamic port for database (#133)
- Importing local editable Python packages (#52)

### Changes

- Add support Python 3.12, 3.13 and 3.14
- Drop support for Python 3.9 and 3.10

### Fixes

- fix: restarting with new ports

### Miscellaneous

- fix: Upgrade apache-airflow-providers-google in e2e tests
- test(e2e): Use randomized unique environment names to prevent Docker collisions

## 0.11.4

### Changes

- Set DAGS_FOLDER and GOOGLE_CLOUD_PROJECT like we set in Composer environments

## 0.11.3

### New

- feat: environment name tab-completion for CLI commands (#130)

### Fixes

- Fix hardcoded GCP_PROJECT and COMPOSER_LOCATION in container environment variables (#131)

## 0.11.2

### Fixes

- Fix issue with newer PyJWT
- Fix Triggerer in Airflow 3

## 0.11.1

### Fixes

- Fix: requirements installation ignoring composer-airflow requirements
- fix: improve airflow version parsing (#122)
- fix: pip install with env vars (#121)

## 0.11.0

### New

- Airflow 3 is now supported starting from composer-3-airflow-3.1.0-build.8
- Feature/configure container cpu and memory limits (#112)

### Fixes

- Fixes: pgdata folder is owned by root and non-readable (#114)
- fix: add missing --plugins-path option to create command (#115)

## 0.10.2

### New

- Add extra_hosts section to access host machine from the composer container via `host.docker.internal`. Please refer to
"Interaction with other service on the host machine" in the README file.
- feat: Enable supplying and mounting plugins path (#70)

### Fixes

- use since in logs() when waiting for the env to start (#109)
- install python packages system-wide (#105)

### Changes

- relax google-auth constraints (#101)

## 0.10.1

### Fixes

- Variables got removed after restart on version 0.9.3 #95
- Postgres Data volume bind-mounted to wrong target location #98
- Fix sqlite persistence.

## 0.10.0

### New

- Support for Composer 3
- Make PostgreSQL the default `database`.

### Fixes

- composer-dev start fails - unable to start worker due to SQLAlchemy SQLite Uniqueness constraint errors (#88)
- Can't launch a Composer 3 image (#68)
- Fix `home/airflow/run_as_user.sh: Permission denied` On Windows (#94)

## 0.9.4

### Fixes

- Fix `/home/airflow/run_as_user.sh: Permission denied` on Windows
- Fix support for Airflow <= 2.6 (#92)

## 0.9.3

### New

- Add LocalExecutor support as core executor
- Add PostgreSQL support (needed for LocalExecutor)
- Option to mount KUBECONFIG to easily support KubernetesPodOperator

### Changes

- Bump docker sdk constraints

### Fixes

- fix: keep ENV and PYTHONPATH when Composer is started as local user (#48)
- Fix container not restarting once stopped when started as local user (#49)
- Avoid SyntaxWarning by making IMAGE_VERSION_PATTERN a raw string (#73)
- fix: update file permission check to support Windows OS (#83)
- Change `airflow db init` to `airflow db migrate` in entrypoint script (#77)

## 0.9.2

### New

- Adds triggerer support (started by default)
- Adds support for Python v3.11
- Removes support for Python v3.7
- Allow running container as host user to solve permission problems (#24)

### Changes

- Bumps google-auth package constraints

### Fixes

- Fix #11 - Cannot access data folder on local composer env (#29)

## 0.9.1

### New

- Adds `composer-dev remove` local environment command.

### Changes

- Aligns the paths for dags/plugins/data as requested in [issue #2](https://github.com/GoogleCloudPlatform/composer-local-dev/issues/2)

### Fixes

- Fixes package dependency requirements [issue #7](https://github.com/GoogleCloudPlatform/composer-local-dev/issues/7)
- Adds handling for Docker not having access to path where the CLI has been installed
  [(issue #1)](https://github.com/GoogleCloudPlatform/composer-local-dev/issues/1) and extends documentation.

## 0.9.0

Initial release
