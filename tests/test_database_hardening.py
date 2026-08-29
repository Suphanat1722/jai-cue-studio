import json

import pytest

from app.core.config import MODEL_NAME
from app.repositories import database as db
from app.services.srt import ParsedCue


def create_sample_job(tmp_path, job_id="database-job"):
    audio = tmp_path / "voice-profiles" / "profile" / "reference.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"reference")
    db.create_voice_profile("profile", "Profile", "text", str(audio), "a" * 64, 4000, ["warning"])
    db.create_job(
        job_id,
        "sample.srt",
        "utf-8",
        MODEL_NAME,
        ["job warning"],
        [ParsedCue(1, "1", 0, 1000, "alpha", []), ParsedCue(2, "2", 1000, 2000, "beta", [])],
    )
    return audio


def test_cache_roundtrip_and_corruption_cleanup(isolated_db, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    monkeypatch.setattr(db, "CACHE_DIR", cache)
    cached = cache / "valid.wav"
    orphan = cache / "orphan.wav"
    cached.write_bytes(b"audio")
    orphan.write_bytes(b"orphan")
    db.cache_put("valid", str(cached), 123, {"tail_db": -40})
    item = db.cache_get("valid")
    assert item["duration_ms"] == 123 and item["quality"]["tail_db"] == -40
    missing = cache / "missing.wav"
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO audio_cache(cache_key,path,duration_ms,created_at) VALUES(?,?,?,?)",
            ("missing", str(missing), 1, db.utc_now()),
        )
    result = db.cleanup_cache_index()
    assert result == {"removed_rows": 1, "removed_files": 1}
    assert db.cache_get("missing") is None and not orphan.exists()


def test_cache_cleanup_evicts_old_revision_age_and_size(isolated_db, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    monkeypatch.setattr(db, "CACHE_DIR", cache)
    paths = []
    for key in ("obsolete", "expired", "oldest", "newest"):
        path = cache / f"{key}.wav"
        path.write_bytes(key.encode() * 4)
        db.cache_put(key, str(path), 10)
        paths.append(path)
    with db.connect() as conn:
        conn.execute("UPDATE audio_cache SET format_revision='old' WHERE cache_key='obsolete'")
        conn.execute(
            "UPDATE audio_cache SET last_accessed_at='2000-01-01T00:00:00+00:00' "
            "WHERE cache_key IN ('expired','oldest')"
        )
    result = db.cleanup_cache_index(max_age_days=99999, max_bytes=paths[-1].stat().st_size)
    assert result["removed_rows"] == 3
    assert db.cache_get("newest") is not None
    assert all(not path.exists() for path in paths[:-1])


def test_repository_filters_settings_and_profile_usage(isolated_db, tmp_path):
    create_sample_job(tmp_path)
    db.update_job("database-job", voice_profile_id="profile")
    db.update_cue(
        db.get_job("database-job")["cues"][0]["id"], status="completed", generation_duration_ms=2000
    )
    rows, total = db.list_cues("database-job", limit=10, status="pending", query="beta")
    assert total == 1 and rows[0]["text"] == "beta"
    warning_rows, warning_total = db.list_cues("database-job", warning=True)
    assert warning_total == 0 and warning_rows == []
    job = db.get_job("database-job", include_cues=False)
    assert job["completed_cues"] == 1 and job["eta_seconds"] == 2
    assert db.list_jobs()[0]["warnings"] == ["job warning"]
    settings = db.save_settings(16, 1.1, 700, False)
    assert settings == {"nfe_step": 16, "inference_speed": 1.1, "max_start_delay_ms": 700, "allow_cpu": False}
    with pytest.raises(ValueError, match="ถูกใช้อยู่"):
        db.delete_voice_profile("profile")
    db.update_job("database-job", voice_profile_id=None)
    assert db.delete_voice_profile("profile")
    assert db.delete_job("database-job") is True
    assert db.delete_job("missing") is False


def test_path_migration_is_idempotent_and_records_details(isolated_db, tmp_path):
    audio = create_sample_job(tmp_path, "portable-job")
    cue_audio = tmp_path / "jobs" / "portable-job" / "cues" / "00001.wav"
    cue_audio.parent.mkdir(parents=True)
    cue_audio.write_bytes(b"cue")
    with db.connect() as conn:
        cue_id = conn.execute("SELECT id FROM cues WHERE job_id='portable-job' LIMIT 1").fetchone()[0]
        conn.execute("UPDATE cues SET audio_path=? WHERE id=?", (str(cue_audio), cue_id))
        conn.execute("UPDATE voice_profiles SET audio_path=? WHERE id='profile'", (str(audio),))
        conn.execute("DELETE FROM migrations WHERE name='portable_data_paths_v7'")
    db.migrate_paths_to_relative()
    db.migrate_paths_to_relative()
    with db.connect() as conn:
        cue_path = conn.execute("SELECT audio_path FROM cues WHERE id=?", (cue_id,)).fetchone()[0]
        details = json.loads(
            conn.execute(
                "SELECT details_json FROM migrations WHERE name='portable_data_paths_v7'"
            ).fetchone()[0]
        )
    assert cue_path == "jobs/portable-job/cues/00001.wav"
    assert details["converted_paths"] >= 2
