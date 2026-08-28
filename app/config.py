from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("JAI_TTS_DATA_DIR", ROOT / "data")).resolve()
JOBS_DIR = DATA_DIR / "jobs"
PROFILES_DIR = DATA_DIR / "voice-profiles"
IMPORTS_DIR = DATA_DIR / "imports"
CACHE_DIR = DATA_DIR / "cache"
HF_CACHE_DIR = DATA_DIR / "hf-cache"
DB_PATH = DATA_DIR / "app.db"
MODEL_STATUS_PATH = DATA_DIR / "model-status.json"
STATIC_DIR = ROOT / "app" / "static"
FLOWTTS_ROOT = ROOT / "vendor" / "thonburian-tts"

MODEL_NAME = "JTS-AI/JaiTTS-F5TTS"
MODEL_REMOTE_REVISION = "c361d31"
MODEL_LOCAL_ROOT = Path(
    os.getenv("JAI_TTS_MODEL_DIR", ROOT / "models--JTS-AI--JaiTTS-F5TTS")
).resolve()


def _find_local_model_snapshot() -> Path | None:
    candidates = [MODEL_LOCAL_ROOT]
    snapshots = MODEL_LOCAL_ROOT / "snapshots"
    if snapshots.is_dir():
        candidates.extend(
            sorted(
                (path for path in snapshots.iterdir() if path.is_dir()),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
        )
    for candidate in candidates:
        if (candidate / "model.pt").is_file() and (candidate / "vocab.txt").is_file():
            return candidate
    return None


MODEL_LOCAL_SNAPSHOT = _find_local_model_snapshot()
MODEL_REVISION = MODEL_LOCAL_SNAPSHOT.name if MODEL_LOCAL_SNAPSHOT else MODEL_REMOTE_REVISION
MODEL_CHECKPOINT = str(MODEL_LOCAL_SNAPSHOT / "model.pt") if MODEL_LOCAL_SNAPSHOT else "hf://JTS-AI/JaiTTS-F5TTS/model.pt"
MODEL_VOCAB = str(MODEL_LOCAL_SNAPSHOT / "vocab.txt") if MODEL_LOCAL_SNAPSHOT else "hf://JTS-AI/JaiTTS-F5TTS/vocab.txt"
MODEL_SOURCE = "local" if MODEL_LOCAL_SNAPSHOT else "huggingface"
FLOWTTS_COMMIT = "032fe7e51674afe066a98e6d3cf47fc96d04b290"

SAMPLE_RATE = 24_000
SAMPLE_WIDTH = 2
CHANNELS = 1
MAX_SPEED = 1.35
ALLOWED_REFERENCE_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}


def ensure_directories() -> None:
    for path in (DATA_DIR, JOBS_DIR, PROFILES_DIR, IMPORTS_DIR, CACHE_DIR, HF_CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def hf_token() -> str | None:
    return os.getenv("HF_TOKEN")
