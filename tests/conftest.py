from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def audit_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Send every test's audit records to a temporary file, never to data/generated/.

    Settings reads AUDIT_DB_PATH from the environment even with _env_file=None.
    """
    path = tmp_path / "audit.db"
    monkeypatch.setenv("AUDIT_DB_PATH", str(path))
    return path
