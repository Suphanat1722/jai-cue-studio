from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

from ..core.config import (
    AUTOMATIC_DURATION_MULTIPLIERS,
    CACHE_DIR,
    CACHE_FORMAT_REVISION,
    JOBS_DIR,
    MODEL_NAME,
    MODEL_REVISION,
    PIPELINE_REVISION,
    data_relative,
    resolve_data_path,
)
from ..repositories import database as db
from .audio import (
    analyze_audio_tail,
    assemble,
    choose_safer_candidate,
    fit_before_next_start,
    wav_duration_ms,
    write_report,
)
from .inference import inference_service
from .speech_generation import apply_glossary

logger = logging.getLogger(__name__)


def derive_effective_seed(job_seed: int, position: int, generation_revision: int) -> int:
    digest = hashlib.sha256(f"{job_seed}:{position}:{generation_revision}".encode()).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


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
                    db.update_job(job_id, status="failed", current_cue_id=None, error=f"Worker error: {exc}")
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
                "UPDATE jobs SET status='running',updated_at=?,started_at=COALESCE(started_at,?) WHERE id=? AND status='queued'",
                (now, now, row["id"]),
            ).rowcount
            return row["id"] if changed else None

    def _acknowledge_control(self, job_id: str) -> bool:
        current = db.get_job(job_id, include_cues=False)
        if not current:
            return True
        if current["status"] == "pausing" or current.get("control_requested") == "pause":
            db.update_job(
                job_id,
                status="paused",
                control_requested=None,
                current_cue_id=None,
                wait_reason="ผู้ใช้หยุดชั่วคราว",
            )
            return True
        if current["status"] == "cancelling" or current.get("control_requested") == "cancel":
            db.update_job(
                job_id, status="cancelled", control_requested=None, current_cue_id=None, wait_reason=None
            )
            return True
        return False

    def _process_one(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job or job["status"] != "running" or self._acknowledge_control(job_id):
            return
        cue = db.next_cue(job_id)
        if cue is None:
            self._finish_job(job_id)
            return
        profile = db.get_voice_profile(job["voice_profile_id"])
        if not profile:
            db.update_job(job_id, status="failed", error="ไม่พบโปรไฟล์เสียงอ้างอิง")
            return
        model = self.inference.status() if hasattr(self.inference, "status") else {"state": "ready"}
        if model.get("state") != "ready":
            next_at = datetime.now(UTC) + timedelta(seconds=5)
            db.update_job(
                job_id,
                status="waiting_model",
                wait_reason=model.get("error") or "กำลังโหลด JaiTTS",
                next_attempt_at=next_at.isoformat(),
            )
            return

        inference_text = apply_glossary(cue["text"], job.get("glossary", []))
        generation_revision = int(cue.get("generation_revision") or 0)
        effective_seed = derive_effective_seed(int(job["seed"]), int(cue["position"]), generation_revision)
        forced_multiplier = cue.get("requested_duration_multiplier")
        multipliers = (
            [float(forced_multiplier)] if forced_multiplier else list(AUTOMATIC_DURATION_MULTIPLIERS)
        )
        cache_key = hashlib.sha256(
            "\0".join(
                (
                    CACHE_FORMAT_REVISION,
                    MODEL_NAME,
                    MODEL_REVISION,
                    profile["audio_hash"],
                    profile["transcript"],
                    inference_text,
                    str(effective_seed),
                    str(job["nfe_step"]),
                    "2.5",
                    str(job["inference_speed"]),
                    str(forced_multiplier or "auto"),
                )
            ).encode()
        ).hexdigest()
        raw_path = JOBS_DIR / job_id / "cues" / f"{cue['position']:05d}-raw.wav"
        final_path = JOBS_DIR / job_id / "cues" / f"{cue['position']:05d}.wav"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        attempts = int(cue["attempts"]) + 1
        db.update_job(job_id, current_cue_id=cue["id"])
        db.update_cue(
            cue["id"],
            status="processing",
            attempts=attempts,
            effective_seed=effective_seed,
            inference_text=inference_text,
            cache_key=cache_key,
            error=None,
        )
        started = time.monotonic()
        try:
            cached = db.cache_get(cache_key)
            passes, selected_multiplier, quality = 0, multipliers[0], {}
            if cached:
                shutil.copy2(cached["path"], raw_path)
                original_ms = int(cached["duration_ms"])
                quality = cached.get("quality", {})
                passes = int(quality.get("generation_passes", 0))
                selected_multiplier = float(quality.get("duration_multiplier", selected_multiplier))
            else:
                candidates: list[dict] = []
                pass_timings_ms: list[int] = []
                for pass_index, multiplier in enumerate(multipliers, 1):
                    candidate_path = raw_path.with_name(f"{raw_path.stem}-pass{pass_index}.wav")
                    pass_started = time.monotonic()
                    self.inference.generate(
                        text=inference_text,
                        reference_audio=str(resolve_data_path(profile["audio_path"])),
                        reference_text=profile["transcript"],
                        output_file=str(candidate_path),
                        nfe_step=job["nfe_step"],
                        speed=job["inference_speed"],
                        seed=effective_seed,
                        duration_multiplier=multiplier,
                    )
                    pass_timings_ms.append(round((time.monotonic() - pass_started) * 1000))
                    metrics = analyze_audio_tail(candidate_path)
                    candidates.append({"path": candidate_path, "metrics": metrics, "multiplier": multiplier})
                    passes = pass_index
                    if forced_multiplier or not metrics["suspected_cutoff"]:
                        break
                selected = (
                    candidates[0]
                    if len(candidates) == 1
                    else choose_safer_candidate(candidates[0], candidates[1])
                )
                selected_multiplier = float(selected["multiplier"])
                quality = {
                    **selected["metrics"],
                    "generation_passes": passes,
                    "duration_multiplier": selected_multiplier,
                    "pass_timings_ms": pass_timings_ms,
                }
                shutil.copy2(selected["path"], raw_path)
                for candidate in candidates:
                    candidate["path"].unlink(missing_ok=True)
                original_ms = wav_duration_ms(raw_path)
                cache_path = CACHE_DIR / f"{cache_key}.wav"
                shutil.copy2(raw_path, cache_path)
                db.cache_put(cache_key, str(cache_path), original_ms, quality)

            next_subtitle = next(
                (item for item in job["cues"] if item["position"] == cue["position"] + 1), None
            )
            available_ms = max(0, next_subtitle["start_ms"] - cue["start_ms"]) if next_subtitle else None
            final_ms, speed_factor, reaches_next = fit_before_next_start(raw_path, final_path, available_ms)
            warnings = [
                w
                for w in json.loads(cue["warnings_json"])
                if not w.startswith(("ปลายเสียง", "เสียงยังทับ", "เสียงยาวถึง"))
            ]
            if quality.get("suspected_cutoff"):
                warnings.append("ปลายเสียงอาจถูกตัดหลังสร้างครบสองรอบ ระบบเลือก candidate ที่ปลอดภัยกว่า")
            max_delay_ms = int(job.get("max_start_delay_ms", 1000))
            if reaches_next and available_ms is not None:
                if final_ms <= available_ms + max_delay_ms:
                    warnings.append(f"เสียงยาวถึง cue ถัดไป ระบบจะเลื่อน cue ถัดไปไม่เกิน {max_delay_ms} ms")
                else:
                    warnings.append(f"เสียงยังทับ cue ถัดไปหลังเร่ง 1.25 เท่าและเลื่อนถึงเพดาน {max_delay_ms} ms")
            db.update_cue(
                cue["id"],
                status="completed",
                audio_path=data_relative(final_path),
                original_duration_ms=original_ms,
                final_duration_ms=final_ms,
                speed_factor=speed_factor,
                warnings_json=json.dumps(warnings, ensure_ascii=False),
                duration_multiplier=selected_multiplier,
                generation_passes=passes,
                tail_metrics_json=json.dumps(quality),
                generation_duration_ms=round((time.monotonic() - started) * 1000),
                requested_duration_multiplier=None,
                pipeline_revision=PIPELINE_REVISION,
                error=None,
            )
            if not self._acknowledge_control(job_id):
                db.update_job(
                    job_id, status="queued", current_cue_id=None, wait_reason=None, next_attempt_at=None
                )
        except Exception as exc:
            message = str(exc)
            current = db.get_job(job_id, include_cues=False)
            if current and current["status"] in {"pausing", "cancelling"}:
                db.update_cue(cue["id"], status="pending", error="หยุดระหว่าง inference; จะสร้าง cue นี้ใหม่")
                self._acknowledge_control(job_id)
            elif attempts < 3 and "out of memory" not in message.lower():
                next_at = datetime.now(UTC) + timedelta(seconds=10 * attempts)
                db.update_cue(cue["id"], status="pending", error=message)
                db.update_job(
                    job_id,
                    status="retrying",
                    current_cue_id=None,
                    wait_reason=f"JaiTTS ขัดข้องชั่วคราว: {message}",
                    next_attempt_at=next_at.isoformat(),
                )
            else:
                db.update_cue(cue["id"], status="failed", error=message)
                db.update_job(
                    job_id,
                    status="failed",
                    current_cue_id=None,
                    error=f"Cue {cue['source_index']}: {message}",
                )

    def _finish_job(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job:
            return
        if db.cue_counts(job_id).get("completed", 0) != job["total_cues"]:
            db.update_job(job_id, status="failed", error="ไม่ประกอบไฟล์เพราะยังมี cue ที่ไม่สำเร็จ")
            return
        try:
            for cue in job["cues"]:
                wav_duration_ms(resolve_data_path(cue["audio_path"]))
            db.update_job(
                job_id, status="assembling", active_output_revision=None, wait_reason="กำลังประกอบ WAV/MP3"
            )
            job_dir = JOBS_DIR / job_id
            revision = uuid.uuid4().hex
            building = job_dir / "outputs" / f".building-{revision}"
            final = job_dir / "outputs" / revision
            _, _, duration, timeline = assemble(
                job_dir, job["cues"], int(job.get("max_start_delay_ms", 1000)), building
            )
            refreshed = db.get_job(job_id)
            if refreshed is None:
                raise RuntimeError("ไม่พบงานหลังประกอบไฟล์เสียง")
            write_report(building, refreshed, duration, timeline)
            required = {"output.wav", "output.mp3", "report.json", "report.csv"}
            if not all((building / name).is_file() for name in required):
                raise RuntimeError("output revision ไม่ครบ")
            final.parent.mkdir(parents=True, exist_ok=True)
            building.replace(final)
            has_warnings = bool(refreshed["warnings"]) or any(cue["warnings"] for cue in refreshed["cues"])
            db.update_job(
                job_id,
                status="completed_with_warnings" if has_warnings else "completed",
                active_output_revision=revision,
                pipeline_revision=PIPELINE_REVISION,
                completed_at=db.utc_now(),
                error=None,
                wait_reason=None,
            )
        except Exception as exc:
            db.update_job(
                job_id, status="failed", active_output_revision=None, error=f"ประกอบไฟล์เสียงไม่สำเร็จ: {exc}"
            )


worker = JobWorker()
