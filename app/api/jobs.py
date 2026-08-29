import json
import re
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse

from ..core.config import (
    JOBS_DIR,
    MANUAL_LONG_DURATION_MULTIPLIER,
    MODEL_NAME,
    PIPELINE_REVISION,
    ffmpeg_path,
    resolve_data_path,
)
from ..repositories import database
from ..services.inference import inference_service
from ..services.speech_generation import apply_glossary
from ..services.srt import SrtValidationError, parse_srt
from ..services.worker import worker
from .dependencies import require_job, require_profile
from .schemas import (
    CuePageResponse,
    GlossaryRequest,
    GlossaryResponse,
    JobStatusResponse,
    RetryCueRequest,
    StartRequest,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
MAX_SRT_BYTES = 10 * 1024 * 1024


@router.get("")
def jobs() -> list[dict]:
    return database.list_jobs()


@router.post("", status_code=201)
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
    database.create_job(job_id, original_name, parsed.encoding, MODEL_NAME, parsed.warnings, parsed.cues)
    return require_job(job_id)


@router.get("/{job_id}")
def job_detail(job_id: str) -> dict:
    result = require_job(job_id)
    result["model_status"] = inference_service.status()
    return result


@router.get("/{job_id}/status", response_model=JobStatusResponse)
def job_status(job_id: str) -> dict:
    return require_job(job_id, include_cues=False)


@router.get("/{job_id}/cues", response_model=CuePageResponse)
def job_cues(
    job_id: str,
    offset: int = 0,
    limit: int = 100,
    status: str | None = None,
    q: str = "",
    warning: bool = False,
) -> dict:
    job = require_job(job_id, include_cues=False)
    if offset < 0 or not 1 <= limit <= 200:
        raise HTTPException(422, "offset/limit ไม่ถูกต้อง")
    cues, total = database.list_cues(
        job_id, offset=offset, limit=limit, status=status, query=q, warning=warning
    )
    for cue in cues:
        if cue["status"] != "completed":
            cue["inference_text"] = apply_glossary(cue["text"], job.get("glossary", []))
    return {"items": cues, "offset": offset, "limit": limit, "total": total}


@router.delete("/{job_id}", status_code=204)
def delete_job(job_id: str) -> Response:
    job = require_job(job_id)
    if job["status"] in {
        "queued",
        "running",
        "pausing",
        "cancelling",
        "assembling",
        "retrying",
        "waiting_model",
    } or job["counts"].get("processing"):
        raise HTTPException(409, "กรุณาหยุดงานชั่วคราวก่อนลบโปรเจกต์")

    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    if not job_dir.is_relative_to(jobs_root):
        raise HTTPException(400, "เส้นทางโปรเจกต์ไม่ถูกต้อง")

    staged_dir: Path | None = None
    try:
        if job_dir.is_dir():
            staged_dir = jobs_root / f".deleting-{job_id}-{uuid.uuid4().hex}"
            job_dir.rename(staged_dir)
        if not database.delete_job(job_id):
            raise RuntimeError("ไม่พบโปรเจกต์ในฐานข้อมูล")
    except Exception as exc:
        if staged_dir and staged_dir.exists() and not job_dir.exists():
            staged_dir.rename(job_dir)
        raise HTTPException(500, f"ลบโปรเจกต์ไม่สำเร็จ: {exc}") from exc

    if staged_dir:
        try:
            shutil.rmtree(staged_dir)
        except OSError as exc:
            raise HTTPException(500, f"ลบข้อมูลโปรเจกต์แล้ว แต่ลบโฟลเดอร์ไม่สำเร็จ: {exc}") from exc
    return Response(status_code=204)


@router.post("/{job_id}/start", response_model=JobStatusResponse)
def start_job(job_id: str, request: StartRequest) -> dict:
    job = require_job(job_id)
    require_profile(request.voice_profile_id)
    if job["status"] not in {"draft", "paused", "failed"}:
        raise HTTPException(409, "สถานะปัจจุบันไม่สามารถเริ่มงานได้")
    if not ffmpeg_path():
        raise HTTPException(503, "ไม่พบ FFmpeg ใน PATH")
    model = inference_service.status()
    if model.get("state") == "error":
        raise HTTPException(503, f"JaiTTS ยังไม่พร้อม: {model.get('error')}")
    settings = database.get_settings()
    if model.get("state") == "ready" and model.get("device") == "cpu" and not settings["allow_cpu"]:
        raise HTTPException(503, "ไม่พบ CUDA และปิดการประมวลผลด้วย CPU ไว้")
    if job["completed_cues"] and (
        job.get("voice_profile_id") != request.voice_profile_id
        or int(job.get("nfe_step") or 32) != request.nfe_step
        or float(job.get("inference_speed") or 1.0) != request.speed
    ):
        raise HTTPException(409, "งานที่มีเสียงสำเร็จแล้วล็อก voice, NFE และ speed; สร้างโปรเจกต์ใหม่หากต้องการเปลี่ยน")
    if job["status"] == "failed":
        database.reset_failed_cues(job_id)
    database.update_job(
        job_id,
        voice_profile_id=request.voice_profile_id,
        nfe_step=request.nfe_step,
        inference_speed=request.speed,
        max_start_delay_ms=settings["max_start_delay_ms"],
        pipeline_revision=PIPELINE_REVISION,
        status="queued",
        active_output_revision=None,
        error=None,
        wait_reason=None,
        next_attempt_at=None,
    )
    worker.wake()
    return require_job(job_id, include_cues=False)


@router.post("/{job_id}/pause", response_model=JobStatusResponse)
def pause_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] not in {"queued", "running", "retrying", "waiting_model"}:
        raise HTTPException(409, "งานนี้หยุดชั่วคราวไม่ได้")
    if job["status"] == "running" or job["counts"].get("processing"):
        database.update_job(
            job_id,
            status="pausing",
            control_requested="pause",
            wait_reason="กำลังจบ cue ปัจจุบัน",
            next_attempt_at=None,
        )
    else:
        database.update_job(
            job_id, status="paused", control_requested=None, wait_reason="ผู้ใช้หยุดชั่วคราว", next_attempt_at=None
        )
    return require_job(job_id, include_cues=False)


@router.post("/{job_id}/resume", response_model=JobStatusResponse)
def resume_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] not in {"paused", "failed"}:
        raise HTTPException(409, "งานนี้ทำต่อไม่ได้")
    database.recover_processing_cues(job_id)
    if job["status"] == "failed":
        database.reset_failed_cues(job_id)
    settings = database.get_settings()
    database.update_job(
        job_id,
        max_start_delay_ms=settings["max_start_delay_ms"],
        pipeline_revision=PIPELINE_REVISION,
        status="queued",
        control_requested=None,
        error=None,
        wait_reason=None,
        next_attempt_at=None,
    )
    worker.wake()
    return require_job(job_id, include_cues=False)


@router.post("/{job_id}/cancel", response_model=JobStatusResponse)
def cancel_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] in {"completed", "completed_with_warnings", "cancelled"}:
        raise HTTPException(409, "งานนี้ยกเลิกไม่ได้")
    if job["status"] == "assembling":
        raise HTTPException(409, "กำลังประกอบไฟล์ กรุณารอให้ขั้นตอนนี้จบก่อน")
    if job["status"] == "running" or job["counts"].get("processing"):
        database.update_job(
            job_id, status="cancelling", control_requested="cancel", wait_reason="กำลังจบ cue ปัจจุบัน"
        )
    else:
        database.update_job(
            job_id, status="cancelled", control_requested=None, wait_reason=None, next_attempt_at=None
        )
    return require_job(job_id, include_cues=False)


@router.post("/{job_id}/cues/{cue_id}/retry", response_model=JobStatusResponse)
def retry_cue(job_id: str, cue_id: int, request: RetryCueRequest = RetryCueRequest()) -> dict:
    job = require_job(job_id)
    cue = next((cue for cue in job["cues"] if cue["id"] == cue_id), None)
    if not cue or cue["status"] not in {"failed", "completed"}:
        raise HTTPException(409, "cue นี้ไม่อยู่ในสถานะที่ลองใหม่ได้")
    if job["status"] in {
        "queued",
        "running",
        "pausing",
        "cancelling",
        "assembling",
        "retrying",
        "waiting_model",
    }:
        raise HTTPException(409, "กรุณาหยุดงานชั่วคราวก่อนสร้าง cue ที่เสร็จแล้วใหม่")
    database.update_cue(
        cue_id,
        status="pending",
        audio_path=None,
        original_duration_ms=None,
        final_duration_ms=None,
        speed_factor=1.0,
        generation_revision=int(cue.get("generation_revision") or 0) + 1,
        requested_duration_multiplier=MANUAL_LONG_DURATION_MULTIPLIER
        if request.duration_mode == "longer"
        else None,
        cache_key=None,
        error=None,
    )
    if cue["status"] == "failed":
        database.update_job(job_id, status="queued", error=None, wait_reason=None, next_attempt_at=None)
        worker.wake()
    elif job["status"] in {"completed", "completed_with_warnings"}:
        database.update_job(
            job_id,
            status="paused",
            error=None,
            wait_reason="มี cue ที่รอสร้างใหม่ กดทำต่อเมื่อพร้อม",
            next_attempt_at=None,
            completed_at=None,
            active_output_revision=None,
        )
    return require_job(job_id, include_cues=False)


@router.get("/{job_id}/cues/{cue_id}/audio")
def cue_audio(job_id: str, cue_id: int) -> FileResponse:
    job = require_job(job_id)
    cue = next((cue for cue in job["cues"] if cue["id"] == cue_id), None)
    if not cue or cue["status"] != "completed" or not cue.get("audio_path"):
        raise HTTPException(404, "เสียงของ cue นี้ยังไม่พร้อม")
    job_dir = (JOBS_DIR / job_id).resolve()
    path = resolve_data_path(cue["audio_path"])
    if not path.is_relative_to(job_dir):
        raise HTTPException(400, "เส้นทางไฟล์เสียงไม่ถูกต้อง")
    if not path.is_file():
        raise HTTPException(404, "ไม่พบไฟล์เสียงของ cue")
    return FileResponse(path, media_type="audio/wav")


@router.get("/{job_id}/outputs/{format_name}")
def output(job_id: str, format_name: str) -> FileResponse:
    job = require_job(job_id)
    allowed = {"wav": "output.wav", "mp3": "output.mp3", "json": "report.json", "csv": "report.csv"}
    if format_name not in allowed:
        raise HTTPException(404, "รูปแบบไฟล์ไม่ถูกต้อง")
    if job["status"] not in {"completed", "completed_with_warnings"} or not job.get("active_output_revision"):
        raise HTTPException(404, "ยังไม่มี output revision ที่สำเร็จ")
    outputs_root = (JOBS_DIR / job_id / "outputs").resolve()
    revision = str(job["active_output_revision"])
    path = (outputs_root / revision / allowed[format_name]).resolve()
    if not re.fullmatch(r"[0-9a-f]{32}", revision) or not path.is_relative_to(outputs_root):
        raise HTTPException(400, "เส้นทาง output revision ไม่ถูกต้อง")
    if not path.is_file():
        raise HTTPException(404, "ไฟล์ผลลัพธ์ยังไม่พร้อม")
    stem = "".join(char if char.isalnum() or char in "._-" else "_" for char in Path(job["filename"]).stem)
    return FileResponse(path, filename=f"{stem or 'speech'}.{format_name}")


@router.get("/{job_id}/glossary", response_model=GlossaryResponse)
def get_glossary(job_id: str) -> dict:
    job = require_job(job_id, include_cues=False)
    return {"rules": job.get("glossary", []), "revision": job.get("glossary_revision", 0)}


@router.put("/{job_id}/glossary", response_model=GlossaryResponse)
def put_glossary(job_id: str, request: GlossaryRequest) -> dict:
    job = require_job(job_id, include_cues=False)
    if job["status"] in {
        "queued",
        "running",
        "pausing",
        "cancelling",
        "assembling",
        "retrying",
        "waiting_model",
    }:
        raise HTTPException(409, "หยุดงานก่อนแก้ glossary")
    rules = [rule.model_dump() for rule in request.rules]
    database.update_job(
        job_id,
        glossary_json=json.dumps(rules, ensure_ascii=False),
        glossary_revision=int(job.get("glossary_revision", 0)) + 1,
    )
    return get_glossary(job_id)
