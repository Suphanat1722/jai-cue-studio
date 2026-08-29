import math
import struct
from pathlib import Path

from app.core.config import MODEL_NAME, SAMPLE_RATE
from app.repositories import database as db
from app.services.audio import write_pcm_wav
from app.services.srt import ParsedCue
from app.services.worker import JobWorker


def pcm(duration_ms=500):
    frames = int(SAMPLE_RATE * duration_ms / 1000)
    return b"".join(
        struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE))) for i in range(frames)
    )


class FakeInference:
    def __init__(self):
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        write_pcm_wav(Path(kwargs["output_file"]), pcm(400) + bytes(int(SAMPLE_RATE * 0.2) * 2))
        return kwargs["output_file"]

    @staticmethod
    def status():
        return {"state": "ready", "device": "cuda"}


class UnexpectedFailureInference:
    @staticmethod
    def status():
        return {"state": "ready", "device": "cuda"}

    def generate(self, **kwargs):
        raise KeyError("unexpected inference result")


def test_worker_generates_and_finishes_with_persisted_seed(isolated_db, monkeypatch, tmp_path):
    jobs, cache = tmp_path / "jobs", tmp_path / "cache"
    jobs.mkdir()
    cache.mkdir()
    monkeypatch.setattr("app.services.worker.JOBS_DIR", jobs)
    monkeypatch.setattr("app.services.worker.CACHE_DIR", cache)
    reference = tmp_path / "reference.wav"
    write_pcm_wav(reference, pcm(4000))
    profile = db.create_voice_profile(
        "voice-1", "เสียงทดสอบ", "ข้อความอ้างอิง", str(reference), "a" * 64, 4000, []
    )
    job_id = "job-1"
    db.create_job(job_id, "test.srt", "utf-8", MODEL_NAME, [], [ParsedCue(1, "1", 0, 1000, "สวัสดี", [])])
    db.update_job(job_id, voice_profile_id=profile["id"], nfe_step=16, inference_speed=1.0, status="running")
    fake = FakeInference()
    worker = JobWorker(fake)
    worker._process_one(job_id)
    job = db.get_job(job_id)
    assert job["completed_cues"] == 1 and job["status"] == "queued"
    assert fake.calls[0]["nfe_step"] == 16
    assert fake.calls[0]["seed"] == job["cues"][0]["effective_seed"]
    assert fake.calls[0]["duration_multiplier"] == 1.10
    db.update_job(job_id, status="running")
    worker._process_one(job_id)
    final = db.get_job(job_id)
    assert final["status"] in {"completed", "completed_with_warnings"}
    revision = final["active_output_revision"]
    assert (jobs / job_id / "outputs" / revision / "output.wav").is_file()
    assert (jobs / job_id / "outputs" / revision / "output.mp3").is_file()


def test_unexpected_inference_error_does_not_leave_cue_processing(isolated_db, monkeypatch, tmp_path):
    jobs, cache = tmp_path / "jobs", tmp_path / "cache"
    jobs.mkdir()
    cache.mkdir()
    monkeypatch.setattr("app.services.worker.JOBS_DIR", jobs)
    monkeypatch.setattr("app.services.worker.CACHE_DIR", cache)
    reference = tmp_path / "reference.wav"
    write_pcm_wav(reference, pcm(4000))
    profile = db.create_voice_profile(
        "voice-failure", "เสียงผิดพลาด", "ข้อความอ้างอิง", str(reference), "b" * 64, 4000, []
    )
    job_id = "job-failure"
    db.create_job(job_id, "test.srt", "utf-8", MODEL_NAME, [], [ParsedCue(1, "1", 0, 1000, "ทดสอบ", [])])
    db.update_job(job_id, voice_profile_id=profile["id"], status="running")

    JobWorker(UnexpectedFailureInference())._process_one(job_id)

    job = db.get_job(job_id)
    assert job["status"] == "retrying"
    assert job["cues"][0]["status"] == "pending"
