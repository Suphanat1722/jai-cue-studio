from __future__ import annotations

import pytest

from app.repositories import database as db


@pytest.fixture(autouse=True)
def disable_model_process(monkeypatch):
    monkeypatch.setenv("JAI_TTS_DISABLE_MODEL_PROCESS", "1")


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.config.DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db(run_legacy_migration=False)
    return tmp_path
