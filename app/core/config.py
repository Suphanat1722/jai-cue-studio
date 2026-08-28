from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = (ROOT / "data").resolve()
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
MODEL_LOCAL_ROOTS = (
    ROOT / "models" / "JaiTTS-F5TTS",
    ROOT / "models--JTS-AI--JaiTTS-F5TTS",
)


def _find_local_model_snapshot() -> Path | None:
    candidates: list[Path] = []
    for model_root in MODEL_LOCAL_ROOTS:
        candidates.append(model_root)
        snapshots = model_root / "snapshots"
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
MODEL_REVISION = MODEL_LOCAL_SNAPSHOT.name if MODEL_LOCAL_SNAPSHOT else "not-installed"
MODEL_CHECKPOINT = str(MODEL_LOCAL_SNAPSHOT / "model.pt") if MODEL_LOCAL_SNAPSHOT else ""
MODEL_VOCAB = str(MODEL_LOCAL_SNAPSHOT / "vocab.txt") if MODEL_LOCAL_SNAPSHOT else ""
MODEL_SOURCE = "local"
FLOWTTS_COMMIT = "032fe7e51674afe066a98e6d3cf47fc96d04b290"

SAMPLE_RATE = 24_000
SAMPLE_WIDTH = 2
CHANNELS = 1
MAX_SPEED = 1.25
CACHE_FORMAT_REVISION = "jaitts-matched-reference-transcript-v4"
GENERATION_DURATION_MULTIPLIERS = (1.10, 1.35, 1.65)
ALLOWED_REFERENCE_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}


def ensure_directories() -> None:
    for path in (DATA_DIR, JOBS_DIR, PROFILES_DIR, IMPORTS_DIR, CACHE_DIR, HF_CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")
