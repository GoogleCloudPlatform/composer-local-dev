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

import contextlib
import os
import pathlib
import re
import shutil
from unittest import mock

import pytest

from composer_local_dev import constants, errors, files

TEST_DATA_DIR = pathlib.Path(__file__).parent.parent / "test_data"


def clean_cli_output(output: str) -> str:
    """
    Remove pretty-print formatting (such as rectangle around the message) from
    the string output.
    """
    return output.replace("│", "").replace("\n", "").replace(" ", "")


@contextlib.contextmanager
def working_directory(path):
    """Changes working directory and returns to previous on exit"""
    prev_cwd = pathlib.Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev_cwd)


class TestResolveEnvironment:
    @pytest.mark.parametrize("env_name", [None, "test"])
    def test_no_composer_dir(self, env_name):
        env_dir = (TEST_DATA_DIR / "missing_composer").resolve()
        exp_error = (
            constants.ENVIRONMENT_DIR_NOT_FOUND_ERROR.format(
                env_dir=(env_dir / "composer"),
                create_help=constants.CREATE_MESSAGE_HINT,
            )
            + constants.ADD_DEBUG_ON_ERROR_INFO
        )
        with (
            pytest.raises(errors.ComposerCliError) as err,
            working_directory(env_dir),
        ):
            files.resolve_environment_path(env_name)
            assert str(err) == exp_error

    @pytest.mark.parametrize("env_name", [None, "test"])
    def test_no_envs(self, env_name):
        env_dir = (TEST_DATA_DIR / "no_envs").resolve()
        exp_error = (
            constants.ENVIRONMENT_DIR_EMPTY_ERROR.format(
                env_dir=(env_dir / "composer"),
                create_help=constants.CREATE_MESSAGE_HINT,
            )
            + constants.ADD_DEBUG_ON_ERROR_INFO
        )
        with (
            pytest.raises(errors.ComposerCliError) as err,
            working_directory(env_dir),
        ):
            files.resolve_environment_path(env_name)
            assert str(err) == exp_error

    @pytest.mark.parametrize("env_name", ["one_env", "two_envs"])
    def test_not_exising_name(self, env_name):
        env_dir = (TEST_DATA_DIR / env_name).resolve()
        invalid_env = "invalid"
        env_path = env_dir / "composer" / invalid_env
        exp_error = (
            constants.ENVIRONMENT_PATH_NOT_FOUND_ERROR.format(
                env_path=env_path, create_help=constants.CREATE_MESSAGE_HINT
            )
            + constants.ADD_DEBUG_ON_ERROR_INFO
        )
        with (
            pytest.raises(errors.ComposerCliError) as err,
            working_directory(env_dir),
        ):
            files.resolve_environment_path(invalid_env)
            assert str(err) == exp_error

    @pytest.mark.parametrize("env_name", [None, "example_env"])
    def test_one_env_existing_name(self, env_name):
        env_dir = (TEST_DATA_DIR / "one_env").resolve()
        with working_directory(env_dir):
            env_path = files.resolve_environment_path(env_name)
            assert env_path == env_dir / "composer" / "example_env"

    @pytest.mark.parametrize("env_name", ["1", "second_env"])
    def test_two_env_existing_name(self, env_name):
        env_dir = (TEST_DATA_DIR / "two_envs").resolve()
        with working_directory(env_dir):
            env_path = files.resolve_environment_path(env_name)
            assert env_path == env_dir / "composer" / env_name

    def test_two_envs_no_default(self):
        env_dir = (TEST_DATA_DIR / "two_envs").resolve()
        composer_dir = env_dir / "composer"
        env_names = "1\n    second_env"
        error_msg = constants.ENVIRONMENT_NOT_SELECTED_ERROR.format(
            env_dir=composer_dir, env_names=env_names
        )
        with (
            pytest.raises(errors.ComposerCliError) as err,
            working_directory(env_dir),
        ):
            files.resolve_environment_path(None)
            assert str(err) == error_msg


class TestGetEnvironmentDirectories:
    def test_no_composer_dir(self):
        env_dir = (TEST_DATA_DIR / "missing_composer").resolve()
        with working_directory(env_dir):
            envs = files.get_environment_directories()
        assert [] == envs

    def test_no_envs(self):
        env_dir = (TEST_DATA_DIR / "no_envs").resolve()
        with working_directory(env_dir):
            envs = files.get_environment_directories()
        assert [] == envs

    def test_two_envs(self):
        env_dir = (TEST_DATA_DIR / "two_envs").resolve()
        expected_envs = [
            env_dir / "composer" / "1",
            env_dir / "composer" / "second_env",
        ]
        with working_directory(env_dir):
            envs = files.get_environment_directories()
        assert expected_envs == sorted(envs)


class TestCreateEnvironmentDirectories:
    @pytest.fixture
    def temporary_env_dir(self, tmp_path):
        yield tmp_path
        shutil.rmtree(tmp_path)

    def test_existing_dag_path(self, temporary_env_dir):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        files.create_environment_directories(
            env_dir=env_dir, dags_path=dags_path, plugins_path=plugins_path
        )
        for path in (
            env_dir,
            env_dir / "dags",
            env_dir / "data",
        ):
            assert path.is_dir()

    def test_not_existing_dag_path(self, temporary_env_dir, capsys):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        # Pre-create the default data dir so this test stays focused on the
        # dags path warning (an absent data dir warns on its own, see
        # test_not_existing_data_path).
        (env_dir / "data").mkdir()
        files.create_environment_directories(
            env_dir=env_dir, dags_path=dags_path, plugins_path=plugins_path
        )
        captured = capsys.readouterr()
        output = clean_cli_output(captured.out)
        expected_output = clean_cli_output(
            constants.CREATING_DAGS_PATH_WARN.format(dags_path=dags_path)
        )
        for path in (
            env_dir,
            env_dir / "dags",
            env_dir / "data",
        ):
            assert path.is_dir()
        assert expected_output == output

    def test_existing_plugins_path(self, temporary_env_dir):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        files.create_environment_directories(
            env_dir=env_dir, dags_path=dags_path, plugins_path=plugins_path
        )
        for path in (
            env_dir,
            env_dir / "plugins",
            env_dir / "data",
        ):
            assert path.is_dir()

    def test_not_existing_plugins_path(self, temporary_env_dir, capsys):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        # Pre-create the default data dir so this test stays focused on the
        # plugins path warning (an absent data dir warns on its own, see
        # test_not_existing_data_path).
        (env_dir / "data").mkdir()
        files.create_environment_directories(
            env_dir=env_dir, dags_path=dags_path, plugins_path=plugins_path
        )
        captured = capsys.readouterr()
        output = clean_cli_output(captured.out)
        expected_output = clean_cli_output(
            constants.CREATING_PLUGINS_PATH_WARN.format(
                plugins_path=plugins_path
            )
        )
        for path in (
            env_dir,
            env_dir / "plugins",
            env_dir / "data",
        ):
            assert path.is_dir()
        assert expected_output == output

    def test_existing_data_path(self, temporary_env_dir):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        data_path = env_dir / "data"
        data_path.mkdir()
        files.create_environment_directories(
            env_dir=env_dir,
            dags_path=dags_path,
            plugins_path=plugins_path,
            data_path=data_path,
        )
        for path in (
            env_dir,
            env_dir / "dags",
            env_dir / "plugins",
            env_dir / "data",
        ):
            assert path.is_dir()

    def test_not_existing_data_path(self, temporary_env_dir, capsys):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        files.create_environment_directories(
            env_dir=env_dir, dags_path=dags_path, plugins_path=plugins_path
        )
        captured = capsys.readouterr()
        output = clean_cli_output(captured.out)
        expected_output = clean_cli_output(
            constants.CREATING_DATA_PATH_WARN.format(data_path=env_dir / "data")
        )
        assert (env_dir / "data").is_dir()
        assert expected_output == output

    def test_custom_data_path(self, temporary_env_dir, capsys):
        env_dir = temporary_env_dir
        dags_path = env_dir / "dags"
        dags_path.mkdir()
        plugins_path = env_dir / "plugins"
        plugins_path.mkdir()
        data_path = env_dir / "custom_data"
        files.create_environment_directories(
            env_dir=env_dir,
            dags_path=dags_path,
            plugins_path=plugins_path,
            data_path=data_path,
        )
        captured = capsys.readouterr()
        output = clean_cli_output(captured.out)
        expected_output = clean_cli_output(
            constants.CREATING_DATA_PATH_WARN.format(data_path=data_path)
        )
        assert env_dir.is_dir()
        assert data_path.is_dir()
        # The default <env_dir>/data is not created when data_path is given.
        assert not (env_dir / "data").exists()
        # The user is told the custom data path will be created.
        assert expected_output == output


class TestResolveDagsPath:
    def test_optional_dags_path(self, tmpdir, capsys):
        env_dir = pathlib.Path(tmpdir)
        expected_dags_path = str(env_dir / "dags")
        dags_path = files.resolve_dags_path(None, env_dir)
        captured = capsys.readouterr()
        output = "".join(captured.out.split("\n"))
        assert expected_dags_path == dags_path
        assert constants.DAGS_PATH_NOT_PROVIDED_WARN in output

    def test_provided_dags_path(self, tmpdir):
        expected_dags_path = pathlib.Path(tmpdir) / "dags"
        expected_dags_path.mkdir(exist_ok=True)
        expected_dags_str_path = str(expected_dags_path)
        dags_path = files.resolve_dags_path(expected_dags_str_path, tmpdir)
        assert expected_dags_str_path == dags_path


class TestResolvePluginsPath:
    def test_optional_plugins_path(self, tmpdir, capsys):
        env_dir = pathlib.Path(tmpdir)
        expected_plugins_path = str(env_dir / "plugins")
        plugins_path = files.resolve_plugins_path(None, env_dir)
        captured = capsys.readouterr()
        output = "".join(captured.out.split("\n"))
        assert expected_plugins_path == plugins_path
        assert constants.PLUGINS_PATH_NOT_PROVIDED_WARN in output

    def test_provided_plugins_path(self, tmpdir):
        expected_plugins_path = pathlib.Path(tmpdir) / "plugins"
        expected_plugins_path.mkdir(exist_ok=True)
        expected_plugins_str_path = str(expected_plugins_path)
        plugins_path = files.resolve_plugins_path(
            expected_plugins_str_path, tmpdir
        )
        assert expected_plugins_str_path == plugins_path


class TestResolveDataPath:
    def test_optional_data_path(self, tmp_path, capsys):
        expected_data_path = str(tmp_path / "data")
        data_path = files.resolve_data_path(None, tmp_path)
        captured = capsys.readouterr()
        output = "".join(captured.out.split("\n"))
        assert expected_data_path == data_path
        assert constants.DATA_PATH_NOT_PROVIDED_WARN in output

    def test_provided_data_path(self, tmp_path):
        expected_data_path = tmp_path / "data"
        expected_data_path.mkdir(exist_ok=True)
        expected_data_str_path = str(expected_data_path)
        data_path = files.resolve_data_path(expected_data_str_path, tmp_path)
        assert expected_data_str_path == data_path


class TestAssertDagsPathExists:
    def test_existing_path(self, tmp_path):
        files.assert_dag_path_exists(str(tmp_path))

    def test_missing_path(self):
        path = "i/dont/exist"
        error_msg = f"Dags path does not exist or is not a directory: {path}"
        with pytest.raises(errors.DAGPathNotExistError) as err:
            files.assert_dag_path_exists(path)
            assert str(err) == error_msg

    def test_path_is_file(self, tmp_path):
        file_path = tmp_path / "file.ext"
        with open(file_path, "w") as fp:
            pass
        error_msg = (
            f"Dags path does not exist or is not a directory: {file_path}"
        )
        with pytest.raises(errors.DAGPathNotExistError) as err:
            files.assert_dag_path_exists(str(file_path))
            assert str(err) == error_msg


class TestAssertPluginsPathExists:
    def test_existing_path(self, tmp_path):
        files.assert_plugins_path_exists(str(tmp_path))

    def test_missing_path(self):
        path = "i/dont/exist"
        error_msg = f"Plugins path does not exist or is not a directory: {path}"
        with pytest.raises(errors.PluginsPathNotExistError) as err:
            files.assert_plugins_path_exists(path)
            assert str(err) == error_msg

    def test_path_is_file(self, tmp_path):
        file_path = tmp_path / "file.ext"
        with open(file_path, "w") as fp:
            pass
        error_msg = (
            f"Plugins path does not exist or is not a directory: {file_path}"
        )
        with pytest.raises(errors.PluginsPathNotExistError) as err:
            files.assert_plugins_path_exists(str(file_path))
            assert str(err) == error_msg


class TestAssertDataPathExists:
    def test_existing_path(self, tmp_path):
        files.assert_data_path_exists(str(tmp_path))

    def test_missing_path(self):
        path = "i/dont/exist"
        error_msg = f"Data path does not exist or is not a directory: {path}"
        with pytest.raises(
            errors.DataPathNotExistError, match=re.escape(error_msg)
        ):
            files.assert_data_path_exists(path)

    def test_path_is_file(self, tmp_path):
        file_path = tmp_path / "file.ext"
        file_path.touch()
        error_msg = (
            f"Data path does not exist or is not a directory: {file_path}"
        )
        with pytest.raises(
            errors.DataPathNotExistError, match=re.escape(error_msg)
        ):
            files.assert_data_path_exists(str(file_path))


def test_dos2unix_file(tmp_path):
    windows_string = b"file\r\nwith carriage returns\r\n"
    linux_string = b"file\nwith carriage returns\n"
    tmp_file = tmp_path / "tmp.txt"
    with open(tmp_file, "wb") as fp:
        fp.write(windows_string)
    files.dos2unix_file(tmp_file)
    with open(tmp_file, "rb") as fp:
        content = fp.read()
    assert content == linux_string


class TestFixFilePermissions:
    @mock.patch("pathlib.Path.chmod")
    @mock.patch("composer_local_dev.utils.is_windows_os", return_value=True)
    def test_fix_file_permissions_windows(
        self, mocked_is_windows, mocked_chmod
    ):
        """Test that no permission changes are made on Windows."""
        files.fix_file_permissions(
            entrypoint=pathlib.Path("entrypoint.sh"),
            run=pathlib.Path("run.sh"),
            requirements=pathlib.Path("requirements.txt"),
            constraints=pathlib.Path("constraints.txt"),
            db_path=pathlib.Path("airflow.db"),
        )
        mocked_chmod.assert_not_called()

    @mock.patch("pathlib.Path.chmod")
    @mock.patch("composer_local_dev.utils.is_windows_os", return_value=False)
    def test_fix_file_permissions_linux_sqlite(
        self, mocked_is_windows, mocked_chmod, tmp_path
    ):
        """Test permission changes on Linux with SQLite database."""
        entrypoint = tmp_path / "entrypoint.sh"
        run = tmp_path / "run.sh"
        requirements = tmp_path / "requirements.txt"
        constraints = tmp_path / "constraints.txt"
        db_path = tmp_path / "airflow.db"

        # Create the files
        entrypoint.touch()
        run.touch()
        requirements.touch()
        constraints.touch()
        db_path.touch()

        files.fix_file_permissions(
            entrypoint, run, requirements, constraints, db_path
        )

        # Check that chmod was called with correct permissions
        assert mocked_chmod.call_args_list == [
            mock.call(0o0755),  # entrypoint.sh
            mock.call(0o0755),  # run.sh
            mock.call(0o0666),  # requirements.txt
            mock.call(0o0666),  # constraints.txt
            mock.call(0o0666),  # airflow.db
        ]

    @mock.patch("pathlib.Path.chmod")
    @mock.patch("composer_local_dev.utils.is_windows_os", return_value=False)
    def test_fix_file_permissions_linux_postgresql(
        self, mocked_is_windows, mocked_chmod, tmp_path
    ):
        """Test permission changes on Linux with PostgreSQL database directory."""
        entrypoint = tmp_path / "entrypoint.sh"
        run = tmp_path / "run.sh"
        requirements = tmp_path / "requirements.txt"
        constraints = tmp_path / "constraints.txt"
        db_path = tmp_path / "postgresql_data"

        # Create the files and directory
        entrypoint.touch()
        run.touch()
        requirements.touch()
        constraints.touch()
        db_path.mkdir()

        files.fix_file_permissions(
            entrypoint, run, requirements, constraints, db_path
        )

        # Check that chmod was called with correct permissions
        assert mocked_chmod.call_args_list == [
            mock.call(0o0755),  # entrypoint.sh
            mock.call(0o0755),  # run.sh
            mock.call(0o0666),  # requirements.txt
            mock.call(0o0666),  # constraints.txt
            mock.call(0o0755),  # postgresql_data directory
        ]


class TestFixLineEndings:
    @mock.patch("composer_local_dev.files.dos2unix_file")
    def test_fix_line_endings(self, mocked_dos2unix):
        entrypoint = pathlib.Path("entrypoint.sh")
        run = pathlib.Path("run.sh")
        requirements = pathlib.Path("requirements.txt")
        constraints = pathlib.Path("constraints.txt")

        files.fix_line_endings(entrypoint, run, requirements, constraints)

        assert mocked_dos2unix.call_args_list == [
            mock.call(entrypoint),
            mock.call(run),
            mock.call(requirements),
            mock.call(constraints),
        ]

    def test_fix_line_endings_with_certificates(self, tmp_path):
        windows_string = b"-----BEGIN CERTIFICATE-----\r\nMIIB...\r\n-----END CERTIFICATE-----\r\n"
        linux_string = (
            b"-----BEGIN CERTIFICATE-----\nMIIB...\n-----END CERTIFICATE-----\n"
        )
        entrypoint = tmp_path / "entrypoint.sh"
        run = tmp_path / "run.sh"
        requirements = tmp_path / "requirements.txt"
        constraints = tmp_path / "constraints.txt"
        certs_dir = tmp_path / "certificates"
        certs_dir.mkdir()
        cert_crt = certs_dir / "corp.crt"
        cert_pem = certs_dir / "corp.pem"
        cert_cer = certs_dir / "corp.cer"
        binary_der = certs_dir / "binary.der"

        for f in (
            entrypoint,
            run,
            requirements,
            constraints,
            cert_crt,
            cert_pem,
            cert_cer,
            binary_der,
        ):
            f.write_bytes(windows_string)

        files.fix_line_endings(
            entrypoint=entrypoint,
            run=run,
            requirements=requirements,
            constraints=constraints,
            certificates_dir=certs_dir,
        )

        for f in (
            entrypoint,
            run,
            requirements,
            constraints,
            cert_crt,
            cert_pem,
            cert_cer,
        ):
            assert f.read_bytes() == linux_string
        assert binary_der.read_bytes() == windows_string

    def test_fix_line_endings_missing_certificates_dir(self, tmp_path):
        entrypoint = tmp_path / "entrypoint.sh"
        run = tmp_path / "run.sh"
        requirements = tmp_path / "requirements.txt"
        constraints = tmp_path / "constraints.txt"
        for f in (entrypoint, run, requirements, constraints):
            f.write_bytes(b"line\r\n")

        files.fix_line_endings(
            entrypoint=entrypoint,
            run=run,
            requirements=requirements,
            constraints=constraints,
            certificates_dir=tmp_path / "nonexistent_certificates",
        )

        for f in (entrypoint, run, requirements, constraints):
            assert f.read_bytes() == b"line\n"
