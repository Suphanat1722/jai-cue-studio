from fastapi import APIRouter

from ..core.config import ffmpeg_path
from ..services.inference import read_model_status

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health() -> dict:
    status = read_model_status()
    return {
        "ok": bool(ffmpeg_path()) and status.get("state") != "error",
        "ffmpeg_available": bool(ffmpeg_path()),
        "model": status,
        "engine": "jaitts-local",
    }


@router.get("/model/status")
def model_status() -> dict:
    return read_model_status()
