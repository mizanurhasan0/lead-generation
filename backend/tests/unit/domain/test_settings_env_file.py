"""``Settings`` reads a ``.env`` file in the working directory (D7).

Sources, highest first: an environment variable, then a ``.env`` file in the working directory,
then the defaults of 01-contracts.md section 7.
"""

import os
from pathlib import Path

import pytest
from pydantic import SecretStr

from leadatlas.domain import Settings

FROM_FILE = "postgresql+asyncpg://file:pw@127.0.0.1:1/file"
FROM_ENVIRONMENT = "postgresql+asyncpg://env:pw@127.0.0.1:1/env"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("LEADATLAS_"):
            monkeypatch.delenv(name)


def _dotenv(directory: Path, *lines: str) -> None:
    (directory / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_dotenv_in_the_working_directory_supplies_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _dotenv(tmp_path, f"LEADATLAS_DATABASE_URL={FROM_FILE}", "LEADATLAS_EXPORT_BATCH_ROWS=7")
    loaded = Settings()
    assert loaded.database_url == SecretStr(FROM_FILE)
    assert loaded.export_batch_rows == 7


def test_environment_variable_overrides_the_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _dotenv(tmp_path, f"LEADATLAS_DATABASE_URL={FROM_FILE}")
    monkeypatch.setenv("LEADATLAS_DATABASE_URL", FROM_ENVIRONMENT)
    assert Settings().database_url == SecretStr(FROM_ENVIRONMENT)


def test_without_a_dotenv_nothing_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # an empty directory: no ``.env`` anywhere
    loaded = Settings()
    assert loaded.database_url is None
    assert loaded.secret_key is None
    assert loaded.export_batch_rows == 500
    assert loaded.model_config["env_file"] == ".env"
