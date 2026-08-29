from fastapi import APIRouter

from ..core.config import ffmpeg_path
from ..services.inference import inference_service

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health() -> dict:
    status = inference_service.status()
    return {
        "ok": bool(ffmpeg_path()) and status.get("state") != "error",
        "ffmpeg_available": bool(ffmpeg_path()),
        "model": status,
        "engine": "jaitts-local",
    }


@router.get("/model/status")
def model_status() -> dict:
    return inference_service.status()
