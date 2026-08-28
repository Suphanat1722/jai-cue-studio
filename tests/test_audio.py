import math
import struct

from app.core.config import SAMPLE_RATE
from app.services.audio import (
    INLINE_FILTER_LIMIT,
    _filter_complex_args,
    assemble,
    fit_to_duration,
    has_active_audio_tail,
    normalize_reference,
    write_pcm_wav,
)


def tone(duration_ms: int, frequency: int = 440) -> bytes:
    frames = int(SAMPLE_RATE * duration_ms / 1000)
    return b"".join(
        struct.pack("<h", int(5000 * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE)))
        for i in range(frames)
    )


def test_write_and_fit_audio(tmp_path):
    source, output = tmp_path / "raw.wav", tmp_path / "fit.wav"
    assert 990 <= write_pcm_wav(source, tone(1000)) <= 1010
    final_ms, speed, overflow = fit_to_duration(source, output, 800)
    assert 1.20 < speed < 1.30
    assert 780 <= final_ms <= 820
    assert not overflow


def test_caps_speed_and_reports_overflow(tmp_path):
    source, output = tmp_path / "raw.wav", tmp_path / "fit.wav"
    write_pcm_wav(source, tone(2000))
    final_ms, speed, overflow = fit_to_duration(source, output, 800)
    assert speed == 1.35
    assert final_ms > 800
    assert overflow


def test_assemble_timeline_and_mp3(tmp_path):
    first, second = tmp_path / "one.wav", tmp_path / "two.wav"
    write_pcm_wav(first, tone(500))
    write_pcm_wav(second, tone(500, 660))
    cues = [
        {"status": "completed", "audio_path": str(first), "start_ms": 0},
        {"status": "completed", "audio_path": str(second), "start_ms": 1000},
    ]
    wav, mp3, duration = assemble(tmp_path, cues)
    assert wav.is_file() and mp3.is_file()
    assert 1450 <= duration <= 1550


def test_normalize_reference_and_hash(tmp_path):
    source, output = tmp_path / "source.wav", tmp_path / "reference.wav"
    write_pcm_wav(source, tone(6000))
    duration, digest, warnings = normalize_reference(source, output)
    assert 5900 <= duration <= 6100
    assert len(digest) == 64
    assert warnings == []


def test_large_filter_graph_uses_script_file(tmp_path):
    filter_file = tmp_path / "mix-filter.txt"
    graph = "a" * (INLINE_FILTER_LIMIT + 1)
    assert _filter_complex_args(graph, filter_file) == ["-filter_complex_script", str(filter_file)]
    assert filter_file.read_text(encoding="utf-8") == graph


def test_detects_active_audio_at_generated_boundary(tmp_path):
    active = tmp_path / "active.wav"
    quiet = tmp_path / "quiet.wav"
    write_pcm_wav(active, tone(500))
    write_pcm_wav(quiet, tone(400) + bytes(int(SAMPLE_RATE * 0.2) * 2))
    assert has_active_audio_tail(active)
    assert not has_active_audio_tail(quiet)
