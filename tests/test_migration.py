import hashlib
from pathlib import Path

from app.repositories import database as db


def test_database_is_tracked_by_alembic(isolated_db):
    with db.connect() as conn:
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert revision == "20260828_0001"


def test_gemini_migration_preserves_source_and_resets_job(isolated_db, monkeypatch, tmp_path):
    jobs, imports, cache = tmp_path / "jobs", tmp_path / "imports", tmp_path / "cache"
    jobs.mkdir()
    imports.mkdir()
    cache.mkdir()
    monkeypatch.setattr(db, "JOBS_DIR", jobs)
    monkeypatch.setattr(db, "IMPORTS_DIR", imports)
    monkeypatch.setattr(db, "CACHE_DIR", cache)
    raw = b"1\n00:00:00,000 --> 00:00:01,000\nFirst\n\n2\n00:00:02,000 --> 00:00:03,000\nSecond"
    old_id = "legacy-job"
    old_dir = jobs / old_id
    old_dir.mkdir()
    (old_dir / "source.srt").write_bytes(raw)
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO jobs(id,filename,encoding,model,status,warnings_json,created_at,updated_at,engine) "
            "VALUES(?,?,?,?,?,'[]',?,?,?)",
            (
                old_id,
                "source.srt",
                "utf-8",
                "gemini-2.5-flash-preview-tts",
                "failed",
                db.utc_now(),
                db.utc_now(),
                "gemini",
            ),
        )
    migrated = db.migrate_gemini_jobs()
    assert len(migrated) == 1
    backup = Path(migrated[0]["source_backup"])
    assert backup.read_bytes() == raw
    assert migrated[0]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert not old_dir.exists()
    job = db.get_job(migrated[0]["new_job_id"])
    assert job["status"] == "draft" and job["model"] == "JTS-AI/JaiTTS-F5TTS"
    assert job["total_cues"] == 2
