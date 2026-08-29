import math
import struct
from pathlib import Path

from app.core.config import MODEL_NAME, SAMPLE_RATE
from app.repositories import database as db
from app.services.audio import write_pcm_wav
from app.services.srt import ParsedCue
from app.services.worker import JobWorker, derive_effective_seed


def tone(duration_ms=500):
    frames = int(SAMPLE_RATE * duration_ms / 1000)
    return b"".join(
        struct.pack("<h", int(5000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE))) for i in range(frames)
    )


class AdaptiveInference:
    def __init__(self):
        self.calls = []

    @staticmethod
    def status():
        return {"state": "ready", "device": "cuda"}

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        pcm = tone(500) if len(self.calls) == 1 else tone(400) + bytes(int(SAMPLE_RATE * 0.1) * 2)
        write_pcm_wav(Path(kwargs["output_file"]), pcm)
        return kwargs["output_file"]


def setup_job(tmp_path, monkeypatch):
    jobs, cache = tmp_path / "jobs", tmp_path / "cache"
    jobs.mkdir(exist_ok=True)
    cache.mkdir(exist_ok=True)
    monkeypatch.setattr("app.services.worker.JOBS_DIR", jobs)
    monkeypatch.setattr("app.services.worker.CACHE_DIR", cache)
    reference = tmp_path / "voice-profiles" / "voice" / "reference.wav"
    reference.parent.mkdir(parents=True)
    write_pcm_wav(reference, tone(4000))
    profile = db.create_voice_profile(
        "adaptive-profile", "voice", "reference", str(reference), "b" * 64, 4000, []
    )
    db.create_job(
        "adaptive-job", "test.srt", "utf-8", MODEL_NAME, [], [ParsedCue(1, "1", 0, 1000, "hello", [])]
    )
    db.update_job("adaptive-job", voice_profile_id=profile["id"], status="running")
    return jobs, cache


def test_adaptive_generation_uses_at_most_two_passes_and_then_cache(isolated_db, monkeypatch, tmp_path):
    setup_job(tmp_path, monkeypatch)
    inference = AdaptiveInference()
    worker = JobWorker(inference)
    worker._process_one("adaptive-job")
    cue = db.get_job("adaptive-job")["cues"][0]
    assert len(inference.calls) == 2
    assert [call["duration_multiplier"] for call in inference.calls] == [1.1, 1.35]
    assert cue["generation_passes"] == 2
    assert cue["tail_metrics"]["suspected_cutoff"] is False
    assert len(cue["tail_metrics"]["pass_timings_ms"]) == 2
    assert all(value >= 0 for value in cue["tail_metrics"]["pass_timings_ms"])

    db.update_cue(cue["id"], status="pending", audio_path=None)
    db.update_job("adaptive-job", status="running")
    worker._process_one("adaptive-job")
    assert len(inference.calls) == 2
    assert db.get_job("adaptive-job")["cues"][0]["status"] == "completed"


def test_worker_acknowledges_pause_and_cancel(isolated_db, monkeypatch, tmp_path):
    setup_job(tmp_path, monkeypatch)
    worker = JobWorker(AdaptiveInference())
    db.update_job("adaptive-job", status="pausing", control_requested="pause")
    assert worker._acknowledge_control("adaptive-job") is True
    assert db.get_job("adaptive-job", include_cues=False)["status"] == "paused"
    db.update_job("adaptive-job", status="cancelling", control_requested="cancel")
    assert worker._acknowledge_control("adaptive-job") is True
    assert db.get_job("adaptive-job", include_cues=False)["status"] == "cancelled"
    assert worker._acknowledge_control("missing") is True


def test_effective_seed_changes_only_with_generation_revision():
    first = derive_effective_seed(123, 7, 0)
    assert first == derive_effective_seed(123, 7, 0)
    assert first != derive_effective_seed(123, 7, 1)


def test_worker_claims_only_ready_jobs(isolated_db, monkeypatch, tmp_path):
    setup_job(tmp_path, monkeypatch)
    worker = JobWorker(AdaptiveInference())
    db.update_job("adaptive-job", status="queued")
    assert worker._claim_job() == "adaptive-job"
    assert db.get_job("adaptive-job", include_cues=False)["status"] == "running"
    assert worker._claim_job() is None
