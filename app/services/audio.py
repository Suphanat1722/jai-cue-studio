from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import wave
from array import array
from pathlib import Path

from ..core.config import CHANNELS, MAX_SPEED, SAMPLE_RATE, SAMPLE_WIDTH, ffmpeg_path


class AudioError(RuntimeError):
    pass


INLINE_FILTER_LIMIT = 4000


def _filter_complex_args(filter_graph: str, filter_file: Path) -> list[str]:
    """Return portable FFmpeg filter arguments without exceeding Windows command limits."""
    if len(filter_graph) <= INLINE_FILTER_LIMIT:
        return ["-filter_complex", filter_graph]
    filter_file.write_text(filter_graph, encoding="utf-8")
    return ["-filter_complex_script", str(filter_file)]


def normalize_reference(source: Path, target: Path) -> tuple[int, str, list[str]]:
    binary = ffmpeg_path()
    if not binary:
        raise AudioError("ไม่พบ FFmpeg ใน PATH")
    target.parent.mkdir(parents=True, exist_ok=True)
    audio_filter = (
        "silenceremove=start_periods=1:start_duration=0.1:start_threshold=-45dB:"
        "stop_periods=-1:stop_duration=0.2:stop_threshold=-45dB,"
        "loudnorm=I=-20:TP=-2:LRA=7"
    )
    result = subprocess.run(
        [
            binary,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-af",
            audio_filter,
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-sample_fmt",
            "s16",
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AudioError(result.stderr.strip() or "แปลงไฟล์เสียงอ้างอิงไม่สำเร็จ")
    duration = wav_duration_ms(target)
    if duration < 3000 or duration > 30000:
        target.unlink(missing_ok=True)
        raise AudioError("เสียงอ้างอิงหลังตัด silence ต้องยาวระหว่าง 3–30 วินาที")
    warnings = []
    if duration < 5000 or duration > 15000:
        warnings.append("แนะนำให้ใช้เสียงอ้างอิงที่ยาว 5–15 วินาทีเพื่อผลลัพธ์ที่ดี")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return duration, digest, warnings


def write_pcm_wav(path: Path, pcm: bytes) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(CHANNELS)
        output.setsampwidth(SAMPLE_WIDTH)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(pcm)
    return wav_duration_ms(path)


def wav_duration_ms(path: Path) -> int:
    with wave.open(str(path), "rb") as source:
        return round(source.getnframes() * 1000 / source.getframerate())


def has_active_audio_tail(path: Path, tail_ms: int = 120, threshold_db: float = -35.0) -> bool:
    """Detect speech-like energy reaching the generated boundary, which suggests truncation."""
    with wave.open(str(path), "rb") as source:
        if source.getsampwidth() != 2:
            raise AudioError("ตรวจปลายเสียงได้เฉพาะ WAV PCM 16-bit")
        sample_rate = source.getframerate()
        channels = source.getnchannels()
        tail_frames = min(source.getnframes(), max(1, round(sample_rate * tail_ms / 1000)))
        source.setpos(source.getnframes() - tail_frames)
        samples = array("h")
        samples.frombytes(source.readframes(tail_frames))
    if channels > 1:
        samples = array("h", samples[::channels])
    if not samples:
        return False
    normalized_rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768
    tail_rms_db = 20 * math.log10(max(normalized_rms, 1e-12))
    return tail_rms_db > threshold_db


def fit_before_next_start(source: Path, target: Path, available_ms: int | None) -> tuple[int, float, bool]:
    """Speed up only when natural speech would reach the next cue start."""
    original_ms = wav_duration_ms(source)
    if available_ms is None or original_ms <= available_ms:
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
        return original_ms, 1.0, False
    required = original_ms / available_ms if available_ms > 0 else float("inf")
    speed = min(required, MAX_SPEED)
    binary = ffmpeg_path()
    if not binary:
        raise AudioError("ไม่พบ FFmpeg ใน PATH")
    result = subprocess.run(
        [
            binary,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-filter:a",
            f"atempo={speed:.8f}",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            str(CHANNELS),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AudioError(result.stderr.strip() or "FFmpeg ปรับความเร็วไม่สำเร็จ")
    final_ms = wav_duration_ms(target)
    return final_ms, speed, final_ms > available_ms + 20


def plan_timeline(cues: list[dict], max_start_delay_ms: int) -> list[dict]:
    """Delay each cue only enough to avoid prior speech, capped relative to its SRT start."""
    timeline = []
    latest_end_ms = 0
    for cue in sorted(cues, key=lambda item: item["position"]):
        if cue["status"] != "completed" or not cue.get("audio_path"):
            continue
        requested_start_ms = int(cue["start_ms"])
        audio_ms = int(cue.get("final_duration_ms") or wav_duration_ms(Path(cue["audio_path"])))
        required_delay_ms = max(0, latest_end_ms - requested_start_ms)
        applied_delay_ms = min(required_delay_ms, max_start_delay_ms)
        actual_start_ms = requested_start_ms + applied_delay_ms
        overlap_ms = max(0, latest_end_ms - actual_start_ms)
        actual_end_ms = actual_start_ms + audio_ms
        latest_end_ms = max(latest_end_ms, actual_end_ms)
        timeline.append(
            {
                "cue": cue,
                "requested_start_ms": requested_start_ms,
                "actual_start_ms": actual_start_ms,
                "actual_end_ms": actual_end_ms,
                "audio_ms": audio_ms,
                "delay_ms": applied_delay_ms,
                "overlap_ms": overlap_ms,
            }
        )
    return timeline


def assemble(
    job_dir: Path, cues: list[dict], max_start_delay_ms: int = 1000
) -> tuple[Path, Path, int, list[dict]]:
    binary = ffmpeg_path()
    if not binary:
        raise AudioError("ไม่พบ FFmpeg ใน PATH")
    timeline = plan_timeline(cues, max_start_delay_ms)
    if not timeline:
        raise AudioError("ไม่มีเสียงที่พร้อมประกอบ")

    wav_out = job_dir / "output.wav"
    mp3_out = job_dir / "output.mp3"
    filter_file = job_dir / "mix-filter.txt"
    args = [binary, "-y", "-v", "error"]
    filters = []
    for index, item in enumerate(timeline):
        cue = item["cue"]
        args.extend(["-i", str(Path(cue["audio_path"]).resolve())])
        filters.append(f"[{index}:a]adelay={item['actual_start_ms']}:all=1[a{index}]")
    labels = "".join(f"[a{i}]" for i in range(len(timeline)))
    filters.append(
        f"{labels}amix=inputs={len(timeline)}:duration=longest:normalize=0,"
        f"alimiter=limit=0.95:attack=5:release=50,aresample={SAMPLE_RATE}[out]"
    )
    filter_args = _filter_complex_args(";\n".join(filters), filter_file)
    args.extend(
        [
            *filter_args,
            "-map",
            "[out]",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(wav_out),
        ]
    )
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise AudioError(result.stderr.strip() or "FFmpeg ประกอบเสียงไม่สำเร็จ")
    result = subprocess.run(
        [binary, "-y", "-v", "error", "-i", str(wav_out), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_out)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AudioError(result.stderr.strip() or "FFmpeg สร้าง MP3 ไม่สำเร็จ")
    return wav_out, mp3_out, wav_duration_ms(wav_out), timeline


def write_report(job_dir: Path, job: dict, output_duration_ms: int, timeline: list[dict]) -> None:
    timing = [
        {
            "position": item["cue"]["position"],
            "source_index": item["cue"]["source_index"],
            "text": item["cue"]["text"],
            "requested_start_ms": item["requested_start_ms"],
            "subtitle_end_ms": item["cue"]["end_ms"],
            "actual_start_ms": item["actual_start_ms"],
            "actual_end_ms": item["actual_end_ms"],
            "audio_ms": item["audio_ms"],
            "delay_ms": item["delay_ms"],
            "overlap_ms": item["overlap_ms"],
            "speed_factor": item["cue"]["speed_factor"],
        }
        for item in timeline
    ]
    report = {
        "job_id": job["id"],
        "source": job["filename"],
        "voice_profile": job.get("voice_profile_name"),
        "model": job["model"],
        "nfe_step": job.get("nfe_step"),
        "inference_speed": job.get("inference_speed"),
        "max_start_delay_ms": job.get("max_start_delay_ms"),
        "output_duration_ms": output_duration_ms,
        "timeline": timing,
        "delayed_cues": [item for item in timing if item["delay_ms"] > 0],
        "overlapping_cues": [item for item in timing if item["overlap_ms"] > 0],
        "warnings": job["warnings"],
    }
    (job_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "position,source_index,requested_start_ms,subtitle_end_ms,actual_start_ms,"
        "actual_end_ms,audio_ms,delay_ms,overlap_ms,speed_factor,text"
    ]
    for item in timing:
        safe = item["text"].replace('"', '""')
        lines.append(
            f"{item['position']},{item['source_index']},{item['requested_start_ms']},"
            f"{item['subtitle_end_ms']},{item['actual_start_ms']},{item['actual_end_ms']},"
            f"{item['audio_ms']},{item['delay_ms']},{item['overlap_ms']},"
            f'{item["speed_factor"]:.4f},"{safe}"'
        )
    (job_dir / "report.csv").write_text("\ufeff" + "\n".join(lines), encoding="utf-8")
