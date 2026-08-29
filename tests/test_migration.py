import hashlib
import json
from pathlib import Path

from app.core.config import MODEL_NAME
from app.repositories import database as db
from app.services.srt import ParsedCue


def test_database_is_tracked_by_alembic(isolated_db):
    with db.connect() as conn:
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert revision == "20260829_0002"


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


def test_reference_leak_migration_resets_completed_audio_without_resuming(isolated_db, tmp_path):
    job_id = "reference-leak-job"
    db.create_job(
        job_id,
        "test.srt",
        "utf-8",
        MODEL_NAME,
        [],
        [ParsedCue(1, "1", 0, 1000, "ข้อความใหม่", [])],
    )
    audio = tmp_path / "old.wav"
    audio.write_bytes(b"old generated audio")
    job = db.get_job(job_id)
    cue_id = job["cues"][0]["id"]
    db.update_job(job_id, status="running")
    db.update_cue(
        cue_id,
        status="completed",
        warnings_json=json.dumps(["เสียงยาวเกินช่วงหลังเร่งถึง 1.35 เท่า"], ensure_ascii=False),
        audio_path=str(audio),
        original_duration_ms=5000,
        final_duration_ms=3700,
        speed_factor=1.35,
        attempts=2,
    )
    with db.connect() as conn:
        conn.execute("DELETE FROM migrations WHERE name='jaitts_reference_leak_v3'")

    assert db.reset_reference_leak_outputs() == [{"job_id": job_id, "reset_cues": 1}]
    reset = db.get_job(job_id)
    assert reset["status"] == "paused"
    assert reset["completed_cues"] == 0
    assert reset["wait_reason"] == "รีเซ็ตเสียงเดิมที่มี reference นำหน้า กดทำต่อเพื่อสร้างใหม่"
    assert reset["cues"][0]["status"] == "pending"
    assert reset["cues"][0]["audio_path"] is None
    assert reset["cues"][0]["warnings"] == []
    assert db.reset_reference_leak_outputs() == []


def test_natural_timeline_migration_resets_old_fitted_audio(isolated_db, tmp_path):
    job_id = "old-timeline-job"
    db.create_job(
        job_id,
        "timeline.srt",
        "utf-8",
        MODEL_NAME,
        [],
        [ParsedCue(1, "1", 0, 1000, "ประโยค", [])],
    )
    audio = tmp_path / "fitted.wav"
    audio.write_bytes(b"old fitted audio")
    job = db.get_job(job_id)
    db.update_job(job_id, status="completed", completed_at=db.utc_now())
    db.update_cue(
        job["cues"][0]["id"],
        status="completed",
        audio_path=str(audio),
        original_duration_ms=2000,
        final_duration_ms=1500,
        speed_factor=1.35,
    )
    with db.connect() as conn:
        conn.execute("DELETE FROM migrations WHERE name='jaitts_natural_timeline_v4'")

    assert db.reset_legacy_timeline_outputs() == [{"job_id": job_id, "reset_cues": 1}]
    reset = db.get_job(job_id)
    assert reset["status"] == "paused"
    assert reset["completed_cues"] == 0
    assert reset["cues"][0]["audio_path"] is None
    assert reset["wait_reason"] == "รีเซ็ตการจัดเวลาเดิม กดทำต่อเพื่อใช้ timeline แบบธรรมชาติ"
    assert db.reset_legacy_timeline_outputs() == []


def test_mismatched_reference_migration_resets_generated_audio(isolated_db, tmp_path):
    job_id = "clipped-reference-job"
    db.create_job(
        job_id,
        "clarity.srt",
        "utf-8",
        MODEL_NAME,
        [],
        [ParsedCue(1, "1", 0, 2000, "มาประกอบเข้าด้วยกัน", [])],
    )
    audio = tmp_path / "unclear.wav"
    audio.write_bytes(b"unclear generated audio")
    job = db.get_job(job_id)
    db.update_job(job_id, status="paused")
    db.update_cue(
        job["cues"][0]["id"],
        status="completed",
        audio_path=str(audio),
        original_duration_ms=1013,
        final_duration_ms=1013,
    )
    with db.connect() as conn:
        conn.execute("DELETE FROM migrations WHERE name='jaitts_matched_reference_v5'")

    assert db.reset_mismatched_reference_outputs() == [{"job_id": job_id, "reset_cues": 1}]
    reset = db.get_job(job_id)
    assert reset["status"] == "paused"
    assert reset["completed_cues"] == 0
    assert reset["cues"][0]["audio_path"] is None
    assert reset["wait_reason"] == ("รีเซ็ตเสียงที่ reference กับ transcript ไม่ตรงกัน กดทำต่อเพื่อสร้างใหม่")
    assert db.reset_mismatched_reference_outputs() == []
