from __future__ import annotations

import shutil
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .audio import AudioError, normalize_reference
from .config import (ALLOWED_REFERENCE_EXTENSIONS, JOBS_DIR, MODEL_NAME, PROFILES_DIR,
                     STATIC_DIR, ensure_directories, ffmpeg_path, hf_token)
from .inference_service import inference_service, read_model_status
from .srt_parser import SrtValidationError, parse_srt
from .worker import worker

MAX_SRT_BYTES = 10 * 1024 * 1024
MAX_REFERENCE_BYTES = 50 * 1024 * 1024


class StartRequest(BaseModel):
    voice_profile_id: str
    nfe_step: int = Field(default=32)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class LocalSettings(BaseModel):
    nfe_step: int = Field(default=32)
    inference_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    allow_cpu: bool = True

    def validate_nfe(self) -> "LocalSettings":
        if self.nfe_step not in {16, 32}:
            raise ValueError("nfe_step ต้องเป็น 16 หรือ 32")
        return self


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_directories()
    db.init_db()
    inference_service.start()
    worker.start()
    yield
    worker.stop()
    inference_service.stop()


app = FastAPI(title="JaiTTS SRT Studio", version="2.0.0", lifespan=lifespan)


def require_job(job_id: str) -> dict:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "ไม่พบงาน")
    return job


def require_profile(profile_id: str) -> dict:
    profile = db.get_voice_profile(profile_id)
    if not profile:
        raise HTTPException(404, "ไม่พบโปรไฟล์เสียง")
    return profile


@app.get("/api/health")
def health() -> dict:
    status = read_model_status()
    return {"ok": bool(ffmpeg_path()) and status.get("state") != "error",
            "ffmpeg_available": bool(ffmpeg_path()), "model": status,
            "hf_token_configured": bool(hf_token()), "engine": "jaitts-local"}


@app.get("/api/model/status")
def model_status() -> dict:
    return read_model_status()


@app.get("/api/voice-profiles")
def voice_profiles() -> list[dict]:
    return db.list_voice_profiles()


@app.post("/api/voice-profiles", status_code=201)
async def create_voice_profile(name: str = Form(..., min_length=1, max_length=80),
                               transcript: str = Form(..., min_length=1, max_length=2000),
                               file: UploadFile = File(...)) -> dict:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_REFERENCE_EXTENSIONS:
        raise HTTPException(422, "รองรับเฉพาะ WAV, MP3, M4A, FLAC และ OGG")
    raw = await file.read(MAX_REFERENCE_BYTES + 1)
    if len(raw) > MAX_REFERENCE_BYTES:
        raise HTTPException(413, "ไฟล์เสียงใหญ่เกิน 50 MB")
    profile_id = str(uuid.uuid4())
    profile_dir = PROFILES_DIR / profile_id
    profile_dir.mkdir(parents=True)
    source = profile_dir / f"source{extension}"
    normalized = profile_dir / "reference.wav"
    source.write_bytes(raw)
    try:
        duration, digest, warnings = normalize_reference(source, normalized)
        profile = db.create_voice_profile(profile_id, name.strip(), transcript.strip(), str(normalized),
                                          digest, duration, warnings)
    except sqlite3.IntegrityError as exc:
        shutil.rmtree(profile_dir)
        raise HTTPException(409, "ชื่อโปรไฟล์นี้มีอยู่แล้ว") from exc
    except AudioError as exc:
        shutil.rmtree(profile_dir)
        raise HTTPException(422, str(exc)) from exc
    return profile


@app.get("/api/voice-profiles/{profile_id}/audio")
def voice_profile_audio(profile_id: str):
    profile = require_profile(profile_id)
    path = Path(profile["audio_path"])
    if not path.is_file():
        raise HTTPException(404, "ไม่พบไฟล์เสียงอ้างอิง")
    return FileResponse(path, media_type="audio/wav", filename=f"{profile['name']}.wav")


@app.delete("/api/voice-profiles/{profile_id}", status_code=204)
def delete_voice_profile(profile_id: str):
    require_profile(profile_id)
    try:
        path = db.delete_voice_profile(profile_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if path:
        profile_dir = Path(path).resolve().parent
        if profile_dir.is_dir() and profile_dir.is_relative_to(PROFILES_DIR.resolve()):
            shutil.rmtree(profile_dir)


@app.get("/api/jobs")
def jobs() -> list[dict]:
    return db.list_jobs()


@app.post("/api/jobs", status_code=201)
async def create_job(file: UploadFile = File(...)) -> dict:
    raw = await file.read(MAX_SRT_BYTES + 1)
    if len(raw) > MAX_SRT_BYTES:
        raise HTTPException(413, "ไฟล์ใหญ่เกิน 10 MB")
    try:
        parsed = parse_srt(raw)
    except SrtValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    job_id = str(uuid.uuid4())
    original_name = Path(file.filename or "subtitle.srt").name
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "source.srt").write_bytes(raw)
    db.create_job(job_id, original_name, parsed.encoding, MODEL_NAME, parsed.warnings, parsed.cues)
    return require_job(job_id)


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: str) -> dict:
    result = require_job(job_id)
    result["model_status"] = read_model_status()
    return result


@app.post("/api/jobs/{job_id}/start")
def start_job(job_id: str, request: StartRequest) -> dict:
    job = require_job(job_id)
    require_profile(request.voice_profile_id)
    if request.nfe_step not in {16, 32}:
        raise HTTPException(422, "nfe_step ต้องเป็น 16 หรือ 32")
    if job["status"] not in {"draft", "paused", "failed"}:
        raise HTTPException(409, "สถานะปัจจุบันไม่สามารถเริ่มงานได้")
    if not ffmpeg_path():
        raise HTTPException(503, "ไม่พบ FFmpeg ใน PATH")
    model = read_model_status()
    if model.get("state") == "error":
        raise HTTPException(503, f"JaiTTS ยังไม่พร้อม: {model.get('error')}")
    settings = db.get_settings()
    if model.get("state") == "ready" and model.get("device") == "cpu" and not settings["allow_cpu"]:
        raise HTTPException(503, "ไม่พบ CUDA และปิดการประมวลผลด้วย CPU ไว้")
    if job["status"] == "failed":
        db.reset_failed_cues(job_id)
    db.update_job(job_id, voice_profile_id=request.voice_profile_id, nfe_step=request.nfe_step,
                  inference_speed=request.speed, status="queued", error=None, wait_reason=None, next_attempt_at=None)
    worker.wake()
    return require_job(job_id)


@app.post("/api/jobs/{job_id}/pause")
def pause_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] not in {"queued", "running", "retrying", "waiting_model"}:
        raise HTTPException(409, "งานนี้หยุดชั่วคราวไม่ได้")
    db.update_job(job_id, status="paused", wait_reason="ผู้ใช้หยุดชั่วคราว", next_attempt_at=None)
    return require_job(job_id)


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] not in {"paused", "failed"}:
        raise HTTPException(409, "งานนี้ทำต่อไม่ได้")
    if job["status"] == "failed":
        db.reset_failed_cues(job_id)
    db.update_job(job_id, status="queued", error=None, wait_reason=None, next_attempt_at=None)
    worker.wake()
    return require_job(job_id)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] in {"completed", "completed_with_warnings", "cancelled"}:
        raise HTTPException(409, "งานนี้ยกเลิกไม่ได้")
    db.update_job(job_id, status="cancelled", wait_reason=None, next_attempt_at=None)
    return require_job(job_id)


@app.post("/api/jobs/{job_id}/cues/{cue_id}/retry")
def retry_cue(job_id: str, cue_id: int) -> dict:
    job = require_job(job_id)
    cue = next((c for c in job["cues"] if c["id"] == cue_id), None)
    if not cue or cue["status"] != "failed":
        raise HTTPException(409, "cue นี้ไม่อยู่ในสถานะที่ลองใหม่ได้")
    db.update_cue(cue_id, status="pending", error=None)
    db.update_job(job_id, status="queued", error=None, wait_reason=None, next_attempt_at=None)
    worker.wake()
    return require_job(job_id)


@app.get("/api/jobs/{job_id}/outputs/{format_name}")
def output(job_id: str, format_name: str):
    job = require_job(job_id)
    allowed = {"wav": "output.wav", "mp3": "output.mp3", "json": "report.json", "csv": "report.csv"}
    if format_name not in allowed:
        raise HTTPException(404, "รูปแบบไฟล์ไม่ถูกต้อง")
    path = JOBS_DIR / job_id / allowed[format_name]
    if not path.is_file():
        raise HTTPException(404, "ไฟล์ผลลัพธ์ยังไม่พร้อม")
    stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in Path(job["filename"]).stem) or "speech"
    return FileResponse(path, filename=f"{stem}.{format_name}")


@app.get("/api/settings/local")
def get_local_settings() -> dict:
    return db.get_settings()


@app.put("/api/settings/local")
def put_local_settings(settings: LocalSettings) -> dict:
    if settings.nfe_step not in {16, 32}:
        raise HTTPException(422, "nfe_step ต้องเป็น 16 หรือ 32")
    return db.save_settings(settings.nfe_step, settings.inference_speed, settings.allow_cpu)


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
