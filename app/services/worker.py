from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
from datetime import UTC, datetime, timedelta

from ..core.config import (
    CACHE_DIR,
    CACHE_FORMAT_REVISION,
    GENERATION_DURATION_MULTIPLIERS,
    JOBS_DIR,
    MODEL_NAME,
    MODEL_REVISION,
)
from ..repositories import database as db
from .audio import (
    AudioError,
    assemble,
    fit_before_next_start,
    has_active_audio_tail,
    wav_duration_ms,
    write_report,
)
from .inference import inference_service, read_model_status
from .speech_generation import needs_mixed_script_duration_retry

logger = logging.getLogger(__name__)


class JobWorker:
    def __init__(self, inference=inference_service) -> None:
        self.inference = inference
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="jaitts-job-worker")
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.wake_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def wake(self) -> None:
        self.wake_event.set()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            job_id = None
            try:
                job_id = self._claim_job()
                if job_id:
                    self._process_one(job_id)
                    continue
            except Exception as exc:
                logger.exception("Job worker failed")
                if job_id:
                    db.update_job(job_id, status="failed", error=f"Worker error: {exc}")
            self.wake_event.wait(1)
            self.wake_event.clear()

    def _claim_job(self) -> str | None:
        now = db.utc_now()
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='queued',wait_reason=NULL,next_attempt_at=NULL,updated_at=? "
                "WHERE status IN ('waiting_model','retrying') AND next_attempt_at<=?",
                (now, now),
            )
            row = conn.execute(
                "SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if not row:
                return None
            changed = conn.execute(
                "UPDATE jobs SET status='running',updated_at=?,started_at=COALESCE(started_at,?) "
                "WHERE id=? AND status='queued'",
                (now, now, row["id"]),
            ).rowcount
            return row["id"] if changed else None

    def _process_one(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job or job["status"] != "running":
            return
        cue = db.next_cue(job_id)
        if cue is None:
            self._finish_job(job_id)
            return
        profile = db.get_voice_profile(job["voice_profile_id"])
        if not profile:
            db.update_job(job_id, status="failed", error="ไม่พบโปรไฟล์เสียงอ้างอิง")
            return

        model = read_model_status()
        if model.get("state") != "ready":
            if model.get("state") == "error":
                db.update_job(job_id, status="failed", error=model.get("error") or "โหลด JaiTTS ไม่สำเร็จ")
            else:
                next_at = datetime.now(UTC) + timedelta(seconds=5)
                db.update_job(
                    job_id,
                    status="waiting_model",
                    wait_reason="กำลังดาวน์โหลดหรือโหลด JaiTTS",
                    next_attempt_at=next_at.isoformat(),
                )
            return

        cache_key = hashlib.sha256(
            "\0".join(
                (
                    CACHE_FORMAT_REVISION,
                    MODEL_NAME,
                    MODEL_REVISION,
                    profile["audio_hash"],
                    profile["transcript"],
                    cue["text"],
                    str(cue["seed"]),
                    str(job["nfe_step"]),
                    "2.5",
                    str(job["inference_speed"]),
                )
            ).encode("utf-8")
        ).hexdigest()
        cached = db.cache_get(cache_key)
        raw_path = JOBS_DIR / job_id / "cues" / f"{cue['position']:05d}-raw.wav"
        final_path = JOBS_DIR / job_id / "cues" / f"{cue['position']:05d}.wav"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        attempts = cue["attempts"] + 1
        db.update_cue(cue["id"], status="processing", attempts=attempts, error=None)
        try:
            possible_truncation = False
            if cached:
                shutil.copy2(cached["path"], raw_path)
                original_ms = int(cached["duration_ms"])
            else:
                duration_multipliers = (
                    GENERATION_DURATION_MULTIPLIERS
                    if needs_mixed_script_duration_retry(profile["transcript"], cue["text"])
                    else GENERATION_DURATION_MULTIPLIERS[:1]
                )
                for duration_multiplier in duration_multipliers:
                    self.inference.generate(
                        text=cue["text"],
                        reference_audio=profile["audio_path"],
                        reference_text=profile["transcript"],
                        output_file=str(raw_path),
                        nfe_step=job["nfe_step"],
                        speed=job["inference_speed"],
                        seed=cue["seed"],
                        duration_multiplier=duration_multiplier,
                    )
                    possible_truncation = len(duration_multipliers) > 1 and has_active_audio_tail(raw_path)
                    if not possible_truncation:
                        break
                original_ms = wav_duration_ms(raw_path)
                if not possible_truncation:
                    cache_path = CACHE_DIR / f"{cache_key}.wav"
                    shutil.copy2(raw_path, cache_path)
                    db.cache_put(cache_key, str(cache_path), original_ms)

            next_subtitle = next(
                (item for item in job["cues"] if item["position"] == cue["position"] + 1), None
            )
            available_ms = max(0, next_subtitle["start_ms"] - cue["start_ms"]) if next_subtitle else None
            final_ms, speed_factor, reaches_next_cue = fit_before_next_start(
                raw_path, final_path, available_ms
            )
            generated_timing_warnings = {
                "เสียงยาวเกินช่วงหลังเร่งถึง 1.35 เท่า",
                "เสียงยาวเกินช่วงหลังเร่งถึง 1.25 เท่า",
            }
            warnings = [
                warning
                for warning in json.loads(cue["warnings_json"])
                if warning not in generated_timing_warnings
                and not warning.startswith("เสียงยังทับ cue ถัดไป")
                and not warning.startswith("เสียงยาวถึง cue ถัดไป")
            ]
            truncation_warning = "ปลายเสียงยังมีพลังงานสูงหลังลองเพิ่มเวลา 3 ครั้ง กรุณาตรวจฟังและสร้างใหม่"
            if possible_truncation and truncation_warning not in warnings:
                warnings.append(truncation_warning)
            max_delay_ms = int(job.get("max_start_delay_ms", 1000))
            if reaches_next_cue and available_ms is not None:
                if final_ms <= available_ms + max_delay_ms:
                    warnings.append(f"เสียงยาวถึง cue ถัดไป ระบบจะเลื่อน cue ถัดไปไม่เกิน {max_delay_ms} ms")
                else:
                    warnings.append(f"เสียงยังทับ cue ถัดไปหลังเร่ง 1.25 เท่าและเลื่อนถึงเพดาน {max_delay_ms} ms")
            db.update_cue(
                cue["id"],
                status="completed",
                audio_path=str(final_path),
                original_duration_ms=original_ms,
                final_duration_ms=final_ms,
                speed_factor=speed_factor,
                warnings_json=json.dumps(warnings, ensure_ascii=False),
                error=None,
            )
            current = db.get_job(job_id, include_cues=False)
            if current and current["status"] == "running":
                db.update_job(job_id, status="queued", wait_reason=None, next_attempt_at=None)
        except (RuntimeError, TimeoutError, AudioError, OSError, ValueError) as exc:
            message = str(exc)
            if attempts < 3 and "out of memory" not in message.lower():
                next_at = datetime.now(UTC) + timedelta(seconds=10 * attempts)
                db.update_cue(cue["id"], status="pending", attempts=attempts, error=message)
                db.update_job(
                    job_id,
                    status="retrying",
                    wait_reason=f"JaiTTS ขัดข้องชั่วคราว: {message}",
                    next_attempt_at=next_at.isoformat(),
                )
            else:
                db.update_cue(cue["id"], status="failed", attempts=attempts, error=message)
                db.update_job(job_id, status="failed", error=f"Cue {cue['source_index']}: {message}")

    def _finish_job(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job:
            return
        try:
            job_dir = JOBS_DIR / job_id
            _, _, duration, timeline = assemble(
                job_dir, job["cues"], int(job.get("max_start_delay_ms", 1000))
            )
            refreshed = db.get_job(job_id)
            if refreshed is None:
                raise RuntimeError("ไม่พบงานหลังประกอบไฟล์เสียง")
            write_report(job_dir, refreshed, duration, timeline)
            has_warnings = bool(refreshed["warnings"]) or any(c["warnings"] for c in refreshed["cues"])
            db.update_job(
                job_id,
                status="completed_with_warnings" if has_warnings else "completed",
                completed_at=db.utc_now(),
                error=None,
                wait_reason=None,
            )
        except Exception as exc:
            db.update_job(job_id, status="failed", error=f"ประกอบไฟล์เสียงไม่สำเร็จ: {exc}")


worker = JobWorker()
