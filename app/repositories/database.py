from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from alembic.config import Config

from ..core.config import CACHE_DIR, DB_PATH, IMPORTS_DIR, JOBS_DIR, MODEL_NAME, ROOT, ensure_directories

_lock = threading.RLock()


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_directories()
    with _lock:
        conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_column(conn: sqlite3.Connection, table: str, definition: str) -> None:
    name = definition.split()[0]
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")


def _alembic_configuration() -> Config:
    configuration = Config(str(ROOT / "alembic.ini"))
    configuration.set_main_option("script_location", str(ROOT / "migrations"))
    configuration.set_main_option("sqlalchemy.url", f"sqlite:///{DB_PATH.as_posix()}")
    return configuration


def _has_table(table: str) -> bool:
    if not DB_PATH.is_file():
        return False
    connection = sqlite3.connect(DB_PATH)
    try:
        return (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            is not None
        )
    finally:
        connection.close()


def _run_alembic() -> None:
    """Stamp databases created before Alembic, then apply all future revisions."""
    from alembic import command

    configuration = _alembic_configuration()
    with connect() as conn:
        tracked = "alembic_version" in {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    if not tracked:
        command.stamp(configuration, "head")
    command.upgrade(configuration, "head")


def init_db(run_legacy_migration: bool = True) -> None:
    if not _has_table("jobs"):
        from alembic import command

        ensure_directories()
        command.upgrade(_alembic_configuration(), "head")
    with connect() as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL, details_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS voice_profiles (
                id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, transcript TEXT NOT NULL,
                audio_path TEXT NOT NULL, audio_hash TEXT NOT NULL, duration_ms INTEGER NOT NULL,
                warnings_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, filename TEXT NOT NULL, encoding TEXT NOT NULL, model TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft', warnings_json TEXT NOT NULL DEFAULT '[]', error TEXT,
                wait_reason TEXT, next_attempt_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                started_at TEXT, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS cues (
                id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                position INTEGER NOT NULL, source_index TEXT NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
                text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', warnings_json TEXT NOT NULL DEFAULT '[]',
                audio_path TEXT, original_duration_ms INTEGER, final_duration_ms INTEGER,
                speed_factor REAL NOT NULL DEFAULT 1.0, attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
                UNIQUE(job_id, position)
            );
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id=1), nfe_step INTEGER NOT NULL DEFAULT 32,
                inference_speed REAL NOT NULL DEFAULT 1.0,
                max_start_delay_ms INTEGER NOT NULL DEFAULT 1000,
                allow_cpu INTEGER NOT NULL DEFAULT 1
            );
            INSERT OR IGNORE INTO settings(id) VALUES(1);
            CREATE TABLE IF NOT EXISTS audio_cache (
                cache_key TEXT PRIMARY KEY, path TEXT NOT NULL, duration_ms INTEGER NOT NULL, created_at TEXT NOT NULL
            );
            """
        )
        for definition in (
            "voice_profile_id TEXT REFERENCES voice_profiles(id)",
            "nfe_step INTEGER NOT NULL DEFAULT 32",
            "inference_speed REAL NOT NULL DEFAULT 1.0",
            "seed INTEGER NOT NULL DEFAULT 0",
            "engine TEXT NOT NULL DEFAULT 'jaitts'",
            "max_start_delay_ms INTEGER NOT NULL DEFAULT 1000",
        ):
            _add_column(conn, "jobs", definition)
        _add_column(conn, "cues", "seed INTEGER NOT NULL DEFAULT 0")
        for definition in (
            "nfe_step INTEGER NOT NULL DEFAULT 32",
            "inference_speed REAL NOT NULL DEFAULT 1.0",
            "max_start_delay_ms INTEGER NOT NULL DEFAULT 1000",
            "allow_cpu INTEGER NOT NULL DEFAULT 1",
        ):
            _add_column(conn, "settings", definition)
        conn.execute("DROP TABLE IF EXISTS quota_events")
        conn.execute(
            "UPDATE jobs SET status='queued',wait_reason='กู้คืนงานหลังเปิดโปรแกรมใหม่',next_attempt_at=NULL "
            "WHERE engine='jaitts' AND status IN ('running','retrying','waiting_model')"
        )
        conn.execute(
            "UPDATE cues SET status='pending',error='กู้คืน cue ที่หยุดระหว่างสร้างเสียง' "
            "WHERE status='processing'"
        )
    _run_alembic()
    if run_legacy_migration:
        migrate_gemini_jobs()
        cleanup_legacy_cache()
    reset_reference_leak_outputs()
    reset_legacy_timeline_outputs()
    reset_mismatched_reference_outputs()
    reset_short_articulation_outputs()


def migrate_gemini_jobs() -> list[dict]:
    from ..services.srt import parse_srt

    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name='gemini_to_jaitts_v1'").fetchone():
            return []
        legacy = conn.execute("SELECT * FROM jobs WHERE model LIKE 'gemini%' OR engine!='jaitts'").fetchall()
    migrated: list[dict] = []
    for row in legacy:
        old_id = row["id"]
        source = (JOBS_DIR / old_id / "source.srt").resolve()
        if not source.is_file() or not source.is_relative_to(JOBS_DIR.resolve()):
            raise RuntimeError(f"ไม่พบ SRT ต้นฉบับของงาน {old_id}; ยกเลิก migration เพื่อป้องกันข้อมูลสูญหาย")
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        safe_stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in Path(row["filename"]).stem)[:80]
        backup = IMPORTS_DIR / f"{safe_stem}-{digest[:12]}.srt"
        if not backup.exists():
            shutil.copy2(source, backup)
        if hashlib.sha256(backup.read_bytes()).hexdigest() != digest:
            raise RuntimeError("ตรวจสอบ hash ของ SRT สำรองไม่ผ่าน; ไม่ลบงานเดิม")
        parsed = parse_srt(raw)
        new_id = str(uuid.uuid4())
        new_dir = JOBS_DIR / new_id
        new_dir.mkdir(parents=True, exist_ok=False)
        (new_dir / "source.srt").write_bytes(raw)
        create_job(new_id, row["filename"], parsed.encoding, MODEL_NAME, parsed.warnings, parsed.cues)
        with connect() as conn:
            conn.execute("DELETE FROM jobs WHERE id=?", (old_id,))
        old_dir = (JOBS_DIR / old_id).resolve()
        if old_dir.is_dir() and old_dir.is_relative_to(JOBS_DIR.resolve()):
            shutil.rmtree(old_dir)
        migrated.append(
            {"old_job_id": old_id, "new_job_id": new_id, "source_backup": str(backup), "sha256": digest}
        )
    with connect() as conn:
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            ("gemini_to_jaitts_v1", utc_now(), json.dumps(migrated, ensure_ascii=False)),
        )
    return migrated


def cleanup_legacy_cache() -> None:
    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name='gemini_cache_cleanup_v1'").fetchone():
            return
        migrated = conn.execute(
            "SELECT details_json FROM migrations WHERE name='gemini_to_jaitts_v1'"
        ).fetchone()
        paths = (
            [row["path"] for row in conn.execute("SELECT path FROM audio_cache").fetchall()]
            if migrated
            else []
        )
        conn.execute("DELETE FROM audio_cache")
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            ("gemini_cache_cleanup_v1", utc_now(), json.dumps({"removed_entries": len(paths)})),
        )
    cache_root = CACHE_DIR.resolve()
    for value in paths:
        path = Path(value).resolve()
        if path.is_file() and path.is_relative_to(cache_root):
            path.unlink()


def reset_reference_leak_outputs() -> list[dict]:
    """Reset outputs generated before reference preprocessing and duration used the same audio."""
    migration_name = "jaitts_reference_leak_v3"
    generated_warnings = {
        "เสียงยาวเกินช่วงหลังเร่งถึง 1.35 เท่า",
        "ปลายเสียงยังมีพลังงานสูงหลังลองเพิ่มเวลา 3 ครั้ง กรุณาตรวจฟังและสร้างใหม่",
    }
    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name=?", (migration_name,)).fetchone():
            return []
        rows = conn.execute(
            "SELECT c.id,c.job_id,c.warnings_json FROM cues c JOIN jobs j ON j.id=c.job_id "
            "WHERE j.engine='jaitts' AND j.status!='cancelled' AND c.status='completed'"
        ).fetchall()
        affected: dict[str, int] = {}
        for row in rows:
            warnings = [
                warning for warning in json.loads(row["warnings_json"]) if warning not in generated_warnings
            ]
            conn.execute(
                "UPDATE cues SET status='pending',warnings_json=?,audio_path=NULL,"
                "original_duration_ms=NULL,final_duration_ms=NULL,speed_factor=1.0,attempts=0,error=NULL "
                "WHERE id=?",
                (json.dumps(warnings, ensure_ascii=False), row["id"]),
            )
            affected[row["job_id"]] = affected.get(row["job_id"], 0) + 1
        now = utc_now()
        for job_id in affected:
            conn.execute(
                "UPDATE jobs SET status='paused',error=NULL,"
                "wait_reason='รีเซ็ตเสียงเดิมที่มี reference นำหน้า กดทำต่อเพื่อสร้างใหม่',"
                "next_attempt_at=NULL,completed_at=NULL,updated_at=? WHERE id=?",
                (now, job_id),
            )
        details = [{"job_id": job_id, "reset_cues": count} for job_id, count in affected.items()]
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            (migration_name, now, json.dumps(details, ensure_ascii=False)),
        )
    return details


def reset_legacy_timeline_outputs() -> list[dict]:
    """Reset fitted cue files created before natural-duration timeline scheduling."""
    migration_name = "jaitts_natural_timeline_v4"
    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name=?", (migration_name,)).fetchone():
            return []
        rows = conn.execute(
            "SELECT c.id,c.job_id,c.warnings_json FROM cues c JOIN jobs j ON j.id=c.job_id "
            "WHERE j.engine='jaitts' AND j.status!='cancelled' AND c.status='completed'"
        ).fetchall()
        affected: dict[str, int] = {}
        for row in rows:
            warnings = [
                warning
                for warning in json.loads(row["warnings_json"])
                if "เร่งถึง 1.35 เท่า" not in warning
                and not warning.startswith("เสียงยังทับ cue ถัดไป")
                and not warning.startswith("เสียงยาวถึง cue ถัดไป")
            ]
            conn.execute(
                "UPDATE cues SET status='pending',warnings_json=?,audio_path=NULL,"
                "original_duration_ms=NULL,final_duration_ms=NULL,speed_factor=1.0,attempts=0,error=NULL "
                "WHERE id=?",
                (json.dumps(warnings, ensure_ascii=False), row["id"]),
            )
            affected[row["job_id"]] = affected.get(row["job_id"], 0) + 1
        now = utc_now()
        for job_id in affected:
            conn.execute(
                "UPDATE jobs SET status='paused',error=NULL,"
                "wait_reason='รีเซ็ตการจัดเวลาเดิม กดทำต่อเพื่อใช้ timeline แบบธรรมชาติ',"
                "next_attempt_at=NULL,completed_at=NULL,updated_at=? WHERE id=?",
                (now, job_id),
            )
        details = [{"job_id": job_id, "reset_cues": count} for job_id, count in affected.items()]
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            (migration_name, now, json.dumps(details, ensure_ascii=False)),
        )
    return details


def reset_mismatched_reference_outputs() -> list[dict]:
    """Reset speech generated from clipped reference audio paired with the full transcript."""
    migration_name = "jaitts_matched_reference_v5"
    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name=?", (migration_name,)).fetchone():
            return []
        rows = conn.execute(
            "SELECT c.id,c.job_id,c.warnings_json FROM cues c JOIN jobs j ON j.id=c.job_id "
            "WHERE j.engine='jaitts' AND j.status!='cancelled' AND c.status='completed'"
        ).fetchall()
        affected: dict[str, int] = {}
        for row in rows:
            warnings = [
                warning
                for warning in json.loads(row["warnings_json"])
                if not warning.startswith("ปลายเสียงยังมีพลังงานสูง")
                and not warning.startswith("เสียงยังทับ cue ถัดไป")
                and not warning.startswith("เสียงยาวถึง cue ถัดไป")
            ]
            conn.execute(
                "UPDATE cues SET status='pending',warnings_json=?,audio_path=NULL,"
                "original_duration_ms=NULL,final_duration_ms=NULL,speed_factor=1.0,attempts=0,error=NULL "
                "WHERE id=?",
                (json.dumps(warnings, ensure_ascii=False), row["id"]),
            )
            affected[row["job_id"]] = affected.get(row["job_id"], 0) + 1
        now = utc_now()
        for job_id in affected:
            conn.execute(
                "UPDATE jobs SET status='paused',error=NULL,"
                "wait_reason='รีเซ็ตเสียงที่ reference กับ transcript ไม่ตรงกัน กดทำต่อเพื่อสร้างใหม่',"
                "next_attempt_at=NULL,completed_at=NULL,updated_at=? WHERE id=?",
                (now, job_id),
            )
        details = [{"job_id": job_id, "reset_cues": count} for job_id, count in affected.items()]
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            (migration_name, now, json.dumps(details, ensure_ascii=False)),
        )
    return details


def reset_short_articulation_outputs() -> list[dict]:
    """Reset speech generated without a small end margin for complete articulation."""
    migration_name = "jaitts_articulation_margin_v6"
    with connect() as conn:
        if conn.execute("SELECT 1 FROM migrations WHERE name=?", (migration_name,)).fetchone():
            return []
        rows = conn.execute(
            "SELECT c.id,c.job_id,c.warnings_json FROM cues c JOIN jobs j ON j.id=c.job_id "
            "WHERE j.engine='jaitts' AND j.status!='cancelled' AND c.status='completed'"
        ).fetchall()
        affected: dict[str, int] = {}
        for row in rows:
            warnings = [
                warning
                for warning in json.loads(row["warnings_json"])
                if not warning.startswith("ปลายเสียงยังมีพลังงานสูง")
                and not warning.startswith("เสียงยังทับ cue ถัดไป")
                and not warning.startswith("เสียงยาวถึง cue ถัดไป")
            ]
            conn.execute(
                "UPDATE cues SET status='pending',warnings_json=?,audio_path=NULL,"
                "original_duration_ms=NULL,final_duration_ms=NULL,speed_factor=1.0,attempts=0,error=NULL "
                "WHERE id=?",
                (json.dumps(warnings, ensure_ascii=False), row["id"]),
            )
            affected[row["job_id"]] = affected.get(row["job_id"], 0) + 1
        now = utc_now()
        for job_id in affected:
            conn.execute(
                "UPDATE jobs SET status='paused',error=NULL,"
                "wait_reason='รีเซ็ตเสียงสั้นที่มีเวลาออกเสียงไม่พอ กดทำต่อเพื่อสร้างใหม่',"
                "next_attempt_at=NULL,completed_at=NULL,updated_at=? WHERE id=?",
                (now, job_id),
            )
        details = [{"job_id": job_id, "reset_cues": count} for job_id, count in affected.items()]
        conn.execute(
            "INSERT INTO migrations(name,applied_at,details_json) VALUES(?,?,?)",
            (migration_name, now, json.dumps(details, ensure_ascii=False)),
        )
    return details


def row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row else None


def create_job(
    job_id: str, filename: str, encoding: str, model: str, warnings: list[str], cues: list
) -> None:
    now = utc_now()
    seed = int.from_bytes(uuid.uuid4().bytes[:4], "big") & 0x7FFFFFFF
    with connect() as conn:
        conn.execute(
            "INSERT INTO jobs(id,filename,encoding,model,status,warnings_json,created_at,updated_at,seed,engine) "
            "VALUES(?,?,?,?,?,?,?,?,?,'jaitts')",
            (
                job_id,
                filename,
                encoding,
                model,
                "draft",
                json.dumps(warnings, ensure_ascii=False),
                now,
                now,
                seed,
            ),
        )
        conn.executemany(
            "INSERT INTO cues(job_id,position,source_index,start_ms,end_ms,text,warnings_json,seed) VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    job_id,
                    c.position,
                    c.source_index,
                    c.start_ms,
                    c.end_ms,
                    c.text,
                    json.dumps(c.warnings, ensure_ascii=False),
                    (seed + c.position) & 0x7FFFFFFF,
                )
                for c in cues
            ],
        )


def get_job(job_id: str, include_cues: bool = True) -> dict | None:
    with connect() as conn:
        job = row_dict(
            conn.execute(
                "SELECT j.*,v.name voice_profile_name FROM jobs j LEFT JOIN voice_profiles v ON v.id=j.voice_profile_id WHERE j.id=?",
                (job_id,),
            ).fetchone()
        )
        if not job:
            return None
        job["warnings"] = json.loads(job.pop("warnings_json"))
        if include_cues:
            rows = conn.execute("SELECT * FROM cues WHERE job_id=? ORDER BY position", (job_id,)).fetchall()
            job["cues"] = []
            for row in rows:
                cue = dict(row)
                cue["warnings"] = json.loads(cue.pop("warnings_json"))
                job["cues"].append(cue)
        counts = conn.execute(
            "SELECT status,COUNT(*) count FROM cues WHERE job_id=? GROUP BY status", (job_id,)
        ).fetchall()
        job["counts"] = {r["status"]: r["count"] for r in counts}
        job["total_cues"] = sum(job["counts"].values())
        job["completed_cues"] = job["counts"].get("completed", 0)
        return job


def list_jobs() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT j.*,v.name voice_profile_name,COUNT(c.id) total_cues,"
            "SUM(CASE WHEN c.status='completed' THEN 1 ELSE 0 END) completed_cues "
            "FROM jobs j LEFT JOIN voice_profiles v ON v.id=j.voice_profile_id "
            "LEFT JOIN cues c ON c.job_id=j.id GROUP BY j.id ORDER BY j.created_at DESC"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["warnings"] = json.loads(item.pop("warnings_json"))
            result.append(item)
        return result


def delete_job(job_id: str) -> bool:
    with connect() as conn:
        return bool(conn.execute("DELETE FROM jobs WHERE id=?", (job_id,)).rowcount)


def update_job(job_id: str, **fields) -> None:
    allowed = {
        "voice_profile_id",
        "nfe_step",
        "inference_speed",
        "max_start_delay_ms",
        "status",
        "error",
        "wait_reason",
        "next_attempt_at",
        "started_at",
        "completed_at",
    }
    values = {k: v for k, v in fields.items() if k in allowed}
    if not values:
        return
    values["updated_at"] = utc_now()
    with connect() as conn:
        conn.execute(
            f"UPDATE jobs SET {','.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), job_id)
        )


def next_cue(job_id: str) -> dict | None:
    with connect() as conn:
        return row_dict(
            conn.execute(
                "SELECT * FROM cues WHERE job_id=? AND status IN ('pending','failed') ORDER BY position LIMIT 1",
                (job_id,),
            ).fetchone()
        )


def update_cue(cue_id: int, **fields) -> None:
    allowed = {
        "status",
        "warnings_json",
        "audio_path",
        "original_duration_ms",
        "final_duration_ms",
        "speed_factor",
        "attempts",
        "error",
    }
    values = {k: v for k, v in fields.items() if k in allowed}
    if values:
        with connect() as conn:
            conn.execute(
                f"UPDATE cues SET {','.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), cue_id)
            )


def reset_failed_cues(job_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE cues SET status='pending',error=NULL WHERE job_id=? AND status='failed'", (job_id,)
        )


def recover_processing_cues(job_id: str) -> int:
    """Return interrupted cues to the queue without touching completed audio."""
    with connect() as conn:
        return conn.execute(
            "UPDATE cues SET status='pending',error='กู้คืน cue ที่หยุดระหว่างสร้างเสียง' "
            "WHERE job_id=? AND status='processing'",
            (job_id,),
        ).rowcount


def create_voice_profile(
    profile_id: str, name: str, transcript: str, path: str, digest: str, duration_ms: int, warnings: list[str]
) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO voice_profiles(id,name,transcript,audio_path,audio_hash,duration_ms,warnings_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                profile_id,
                name,
                transcript,
                path,
                digest,
                duration_ms,
                json.dumps(warnings, ensure_ascii=False),
                utc_now(),
            ),
        )
    profile = get_voice_profile(profile_id)
    if profile is None:
        raise RuntimeError("สร้างโปรไฟล์เสียงแล้วแต่ไม่สามารถอ่านข้อมูลกลับได้")
    return profile


def get_voice_profile(profile_id: str) -> dict | None:
    with connect() as conn:
        item = row_dict(conn.execute("SELECT * FROM voice_profiles WHERE id=?", (profile_id,)).fetchone())
    if item:
        item["warnings"] = json.loads(item.pop("warnings_json"))
    return item


def list_voice_profiles() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM voice_profiles ORDER BY name COLLATE NOCASE").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["warnings"] = json.loads(item.pop("warnings_json"))
        result.append(item)
    return result


def delete_voice_profile(profile_id: str) -> str | None:
    with connect() as conn:
        used = conn.execute(
            "SELECT COUNT(*) count FROM jobs WHERE voice_profile_id=?", (profile_id,)
        ).fetchone()["count"]
        if used:
            raise ValueError("โปรไฟล์นี้ถูกใช้อยู่ในงาน จึงยังลบไม่ได้")
        row = conn.execute("SELECT audio_path FROM voice_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM voice_profiles WHERE id=?", (profile_id,))
        return row["audio_path"]


def get_settings() -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT nfe_step,inference_speed,max_start_delay_ms,allow_cpu FROM settings WHERE id=1"
        ).fetchone()
    item = dict(row)
    item["allow_cpu"] = bool(item["allow_cpu"])
    return item


def save_settings(nfe_step: int, inference_speed: float, max_start_delay_ms: int, allow_cpu: bool) -> dict:
    with connect() as conn:
        conn.execute(
            "UPDATE settings SET nfe_step=?,inference_speed=?,max_start_delay_ms=?,allow_cpu=? WHERE id=1",
            (nfe_step, inference_speed, max_start_delay_ms, int(allow_cpu)),
        )
    return get_settings()


def cache_get(cache_key: str) -> dict | None:
    with connect() as conn:
        item = row_dict(conn.execute("SELECT * FROM audio_cache WHERE cache_key=?", (cache_key,)).fetchone())
    return item if item and Path(item["path"]).is_file() else None


def cache_put(cache_key: str, path: str, duration_ms: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO audio_cache(cache_key,path,duration_ms,created_at) VALUES(?,?,?,?)",
            (cache_key, path, duration_ms, utc_now()),
        )
