import math
import struct
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import MODEL_NAME, SAMPLE_RATE
from app.main import app
from app.repositories import database as db
from app.services.audio import write_pcm_wav
from app.services.srt import ParsedCue


def make_job(tmp_path: Path, job_id: str = "hard-job") -> tuple[str, str]:
    reference = tmp_path / "reference.wav"
    write_pcm_wav(reference, tone(4000))
    profile = db.create_voice_profile(
        "hard-profile", "voice", "reference", str(reference), "a" * 64, 4000, []
    )
    db.create_job(job_id, "sample.srt", "utf-8", MODEL_NAME, [], [ParsedCue(1, "1", 0, 1000, "hello", [])])
    return job_id, profile["id"]


def tone(duration_ms: int) -> bytes:
    frames = int(SAMPLE_RATE * duration_ms / 1000)
    return b"".join(
        struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE))) for i in range(frames)
    )


def test_start_locks_configuration_after_completed_cue(isolated_db, monkeypatch, tmp_path):
    job_id, profile_id = make_job(tmp_path)
    monkeypatch.setattr("app.api.jobs.ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr("app.api.jobs.inference_service.status", lambda: {"state": "ready", "device": "cuda"})
    monkeypatch.setattr("app.api.jobs.worker.wake", lambda: None)
    with TestClient(app) as client:
        started = client.post(
            f"/api/jobs/{job_id}/start", json={"voice_profile_id": profile_id, "nfe_step": 16, "speed": 1.0}
        )
        assert started.status_code == 200
        cue = db.get_job(job_id)["cues"][0]
        db.update_cue(cue["id"], status="completed", audio_path="jobs/hard-job/cues/00001.wav")
        db.update_job(job_id, status="paused")
        changed = client.post(
            f"/api/jobs/{job_id}/start", json={"voice_profile_id": profile_id, "nfe_step": 32, "speed": 1.0}
        )
        assert changed.status_code == 409


def test_control_endpoints_and_invalid_retry(isolated_db, monkeypatch, tmp_path):
    job_id, profile_id = make_job(tmp_path)
    monkeypatch.setattr("app.api.jobs.worker.wake", lambda: None)
    monkeypatch.setattr("app.main.worker.start", lambda: None)
    db.update_job(job_id, voice_profile_id=profile_id, status="queued")
    with TestClient(app) as client:
        paused = client.post(f"/api/jobs/{job_id}/pause")
        assert paused.json()["status"] == "paused"
        invalid = client.post(f"/api/jobs/{job_id}/cues/999/retry", json={"duration_mode": "normal"})
        assert invalid.status_code == 409
        resumed = client.post(f"/api/jobs/{job_id}/resume")
        assert resumed.json()["status"] == "queued"
        cancelled = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancelled.json()["status"] == "cancelled"
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409


def test_output_requires_active_atomic_revision(isolated_db, monkeypatch, tmp_path):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr("app.api.jobs.JOBS_DIR", jobs)
    job_id, _ = make_job(tmp_path)
    with TestClient(app) as client:
        assert client.get(f"/api/jobs/{job_id}/outputs/wav").status_code == 404
        revision = "a" * 32
        output = jobs / job_id / "outputs" / revision
        output.mkdir(parents=True)
        (output / "output.wav").write_bytes(b"RIFF-test")
        db.update_job(job_id, status="completed", active_output_revision=revision)
        assert client.get(f"/api/jobs/{job_id}/outputs/wav").content == b"RIFF-test"
        assert client.get(f"/api/jobs/{job_id}/outputs/exe").status_code == 404
        db.update_job(job_id, active_output_revision="../escape")
        assert client.get(f"/api/jobs/{job_id}/outputs/wav").status_code == 400


def test_security_rejects_external_origin_and_host(isolated_db):
    with TestClient(app) as client:
        forbidden = client.post(
            "/api/jobs", headers={"Origin": "https://evil.example"}, files={"file": ("x.srt", b"")}
        )
        assert forbidden.status_code == 403
    with TestClient(app, base_url="http://evil.example") as client:
        assert client.get("/api/health").status_code == 400


def test_profile_validation_duplicate_and_delete(isolated_db, monkeypatch, tmp_path):
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    monkeypatch.setattr("app.api.profiles.PROFILES_DIR", profiles)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/voice-profiles",
                data={"name": "x", "transcript": "x"},
                files={"file": ("bad.exe", b"x")},
            ).status_code
            == 422
        )
        reference = tmp_path / "reference.wav"
        write_pcm_wav(reference, tone(4000))
        payload = reference.read_bytes()
        first = client.post(
            "/api/voice-profiles",
            data={"name": "same", "transcript": "x"},
            files={"file": ("r.wav", payload)},
        )
        assert first.status_code == 201
        duplicate = client.post(
            "/api/voice-profiles",
            data={"name": "same", "transcript": "x"},
            files={"file": ("r.wav", payload)},
        )
        assert duplicate.status_code == 409
        assert client.delete(f"/api/voice-profiles/{first.json()['id']}").status_code == 204
