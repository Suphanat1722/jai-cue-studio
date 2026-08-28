import math
import struct
import wave
from io import BytesIO

from fastapi.testclient import TestClient

from app.main import app


def wav_bytes(duration_ms=4000):
    data = BytesIO()
    with wave.open(data, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        frames = int(24000 * duration_ms / 1000)
        out.writeframes(
            b"".join(
                struct.pack("<h", int(5000 * math.sin(2 * math.pi * 440 * i / 24000))) for i in range(frames)
            )
        )
    return data.getvalue()


def test_profile_upload_audio_and_srt_job(isolated_db, monkeypatch, tmp_path):
    jobs, profiles = tmp_path / "jobs", tmp_path / "profiles"
    jobs.mkdir()
    profiles.mkdir()
    monkeypatch.setattr("app.api.jobs.JOBS_DIR", jobs)
    monkeypatch.setattr("app.api.profiles.PROFILES_DIR", profiles)
    with TestClient(app) as client:
        response = client.post(
            "/api/voice-profiles",
            data={"name": "เสียงหลัก", "transcript": "นี่คือเสียงอ้างอิง"},
            files={"file": ("ref.wav", wav_bytes(), "audio/wav")},
        )
        assert response.status_code == 201, response.text
        profile = response.json()
        assert 3900 <= profile["duration_ms"] <= 4100
        assert len(client.get("/api/voice-profiles").json()) == 1
        assert client.get(f"/api/voice-profiles/{profile['id']}/audio").status_code == 200
        raw = "1\n00:00:00,000 --> 00:00:01,000\nทดสอบระบบ".encode()
        job_response = client.post("/api/jobs", files={"file": ("thai.srt", raw, "application/x-subrip")})
        assert job_response.status_code == 201
        assert job_response.json()["total_cues"] == 1


def test_rejects_bad_reference_and_nfe(isolated_db, monkeypatch, tmp_path):
    jobs, profiles = tmp_path / "jobs", tmp_path / "profiles"
    jobs.mkdir()
    profiles.mkdir()
    monkeypatch.setattr("app.api.jobs.JOBS_DIR", jobs)
    monkeypatch.setattr("app.api.profiles.PROFILES_DIR", profiles)
    monkeypatch.setattr("app.api.jobs.read_model_status", lambda: {"state": "ready", "device": "cuda"})
    with TestClient(app) as client:
        bad = client.post(
            "/api/voice-profiles",
            data={"name": "bad", "transcript": "x"},
            files={"file": ("ref.txt", b"not audio", "text/plain")},
        )
        assert bad.status_code == 422
        profile = client.post(
            "/api/voice-profiles",
            data={"name": "ok", "transcript": "เสียง"},
            files={"file": ("ref.wav", wav_bytes(), "audio/wav")},
        ).json()
        raw = b"1\n00:00:00,000 --> 00:00:01,000\nTest"
        job = client.post("/api/jobs", files={"file": ("a.srt", raw)}).json()
        response = client.post(
            f"/api/jobs/{job['id']}/start",
            json={"voice_profile_id": profile["id"], "nfe_step": 24, "speed": 1},
        )
        assert response.status_code == 422
