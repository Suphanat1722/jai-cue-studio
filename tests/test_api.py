import math
import struct
import wave
from io import BytesIO

from fastapi.testclient import TestClient

from app.main import app
from app.repositories import database as db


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
        job = job_response.json()
        assert job["total_cues"] == 1

        cue_id = job["cues"][0]["id"]
        db.update_job(job["id"], voice_profile_id=profile["id"], status="paused")
        db.update_cue(
            cue_id,
            status="completed",
            audio_path=str(jobs / job["id"] / "cues" / "00001.wav"),
            original_duration_ms=900,
            final_duration_ms=900,
            speed_factor=1.0,
        )
        retry = client.post(f"/api/jobs/{job['id']}/cues/{cue_id}/retry")
        assert retry.status_code == 200
        retried_job = retry.json()
        assert retried_job["status"] == "paused"
        retried_cues = client.get(f"/api/jobs/{job['id']}/cues").json()["items"]
        assert retried_cues[0]["status"] == "pending"
        assert retried_cues[0]["audio_path"] is None


def test_rejects_bad_reference_and_nfe(isolated_db, monkeypatch, tmp_path):
    jobs, profiles = tmp_path / "jobs", tmp_path / "profiles"
    jobs.mkdir()
    profiles.mkdir()
    monkeypatch.setattr("app.api.jobs.JOBS_DIR", jobs)
    monkeypatch.setattr("app.api.profiles.PROFILES_DIR", profiles)
    monkeypatch.setattr("app.api.jobs.inference_service.status", lambda: {"state": "ready", "device": "cuda"})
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


def test_cue_audio_is_isolated_and_project_can_be_deleted(isolated_db, monkeypatch, tmp_path):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr("app.api.jobs.JOBS_DIR", jobs)
    raw = b"1\n00:00:00,000 --> 00:00:01,000\nTest"

    with TestClient(app) as client:
        first = client.post("/api/jobs", files={"file": ("first.srt", raw)}).json()
        second = client.post("/api/jobs", files={"file": ("second.srt", raw)}).json()
        first_audio = wav_bytes(500)
        second_audio = wav_bytes(700)

        for job, audio in ((first, first_audio), (second, second_audio)):
            cue_dir = jobs / job["id"] / "cues"
            cue_dir.mkdir()
            cue_path = cue_dir / "00001.wav"
            cue_path.write_bytes(audio)
            db.update_job(job["id"], status="paused")
            db.update_cue(
                job["cues"][0]["id"],
                status="completed",
                audio_path=str(cue_path),
                original_duration_ms=500,
                final_duration_ms=500,
                speed_factor=1.0,
            )

        first_url = f"/api/jobs/{first['id']}/cues/{first['cues'][0]['id']}/audio"
        second_url = f"/api/jobs/{second['id']}/cues/{second['cues'][0]['id']}/audio"
        assert client.get(first_url).content == first_audio
        assert client.get(second_url).content == second_audio

        outside_audio = tmp_path / "outside.wav"
        outside_audio.write_bytes(wav_bytes(900))
        db.update_cue(second["cues"][0]["id"], audio_path=str(outside_audio))
        assert client.get(second_url).status_code == 400
        db.update_cue(second["cues"][0]["id"], audio_path=str(jobs / second["id"] / "cues" / "00001.wav"))

        db.update_job(first["id"], status="running")
        assert client.delete(f"/api/jobs/{first['id']}").status_code == 409
        db.update_job(first["id"], status="paused")
        assert client.delete(f"/api/jobs/{first['id']}").status_code == 204
        assert db.get_job(first["id"]) is None
        assert not (jobs / first["id"]).exists()
        assert (jobs / second["id"]).is_dir()
        assert client.get(second_url).content == second_audio


def test_updates_and_validates_maximum_start_delay(isolated_db):
    with TestClient(app) as client:
        response = client.put(
            "/api/settings/local",
            json={
                "nfe_step": 32,
                "inference_speed": 1.0,
                "max_start_delay_ms": 1500,
                "allow_cpu": True,
            },
        )
        assert response.status_code == 200
        assert response.json()["max_start_delay_ms"] == 1500
        invalid = client.put(
            "/api/settings/local",
            json={
                "nfe_step": 32,
                "inference_speed": 1.0,
                "max_start_delay_ms": 5001,
                "allow_cpu": True,
            },
        )
        assert invalid.status_code == 422


def test_resume_recovers_processing_cue_without_resetting_completed_audio(isolated_db, monkeypatch):
    monkeypatch.setattr("app.api.jobs.worker.wake", lambda: None)
    cues = b"1\n00:00:00,000 --> 00:00:01,000\nDone\n\n2\n00:00:01,000 --> 00:00:02,000\nInterrupted"
    with TestClient(app) as client:
        job = client.post("/api/jobs", files={"file": ("resume.srt", cues)}).json()
        completed, interrupted = job["cues"]
        db.update_cue(completed["id"], status="completed", audio_path="existing.wav")
        db.update_cue(interrupted["id"], status="processing", attempts=1)
        db.update_job(job["id"], status="paused")

        response = client.post(f"/api/jobs/{job['id']}/resume")

        assert response.status_code == 200
        resumed = response.json()
        assert resumed["status"] == "queued"
        resumed_cues = client.get(f"/api/jobs/{job['id']}/cues").json()["items"]
        assert resumed_cues[0]["status"] == "completed"
        assert resumed_cues[0]["audio_path"] == "existing.wav"
        assert resumed_cues[1]["status"] == "pending"
        assert "กู้คืน cue" in resumed_cues[1]["error"]


def test_pause_during_processing_waits_for_worker_ack(isolated_db):
    raw = b"1\n00:00:00,000 --> 00:00:01,000\nTest"
    with TestClient(app) as client:
        job = client.post("/api/jobs", files={"file": ("pause.srt", raw)}).json()
        cue = job["cues"][0]
        db.update_job(job["id"], status="running", current_cue_id=cue["id"])
        db.update_cue(cue["id"], status="processing")
        response = client.post(f"/api/jobs/{job['id']}/pause")
        assert response.status_code == 200
        assert response.json()["status"] == "pausing"
        assert client.delete(f"/api/jobs/{job['id']}").status_code == 409


def test_glossary_and_cue_pagination(isolated_db):
    raw = b"1\n00:00:00,000 --> 00:00:01,000\ni\n\n2\n00:00:01,000 --> 00:00:02,000\nnext"
    with TestClient(app) as client:
        job = client.post("/api/jobs", files={"file": ("glossary.srt", raw)}).json()
        saved = client.put(
            f"/api/jobs/{job['id']}/glossary",
            json={"rules": [{"source": "i", "spoken": "ไอ"}]},
        )
        assert saved.status_code == 200
        page = client.get(f"/api/jobs/{job['id']}/cues?limit=1&offset=1").json()
        assert page["total"] == 2 and len(page["items"]) == 1
        first_cue = db.get_job(job["id"])["cues"][0]
        db.update_cue(first_cue["id"], warnings_json='["ตรวจเสียง"]')
        warnings = client.get(f"/api/jobs/{job['id']}/cues?warning=true").json()
        assert warnings["total"] == 1 and warnings["items"][0]["source_index"] == "1"
        duplicate = client.put(
            f"/api/jobs/{job['id']}/glossary",
            json={"rules": [{"source": "i", "spoken": "ไอ"}, {"source": "i", "spoken": "อี"}]},
        )
        assert duplicate.status_code == 422
