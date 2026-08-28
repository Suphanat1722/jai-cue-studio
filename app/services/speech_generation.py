from __future__ import annotations

from pathlib import Path
from typing import Any


def count_spoken_characters(text: str) -> int:
    """Count Unicode characters instead of UTF-8 bytes for mixed-script speech timing."""
    return max(1, sum(not character.isspace() for character in text))


def legacy_byte_timing_ratio(reference_text: str, generated_text: str) -> float:
    """Compare the old UTF-8 byte estimate with the Unicode character estimate."""
    byte_ratio = len(generated_text.encode("utf-8")) / max(1, len(reference_text.encode("utf-8")))
    character_ratio = count_spoken_characters(generated_text) / count_spoken_characters(reference_text)
    return byte_ratio / character_ratio


def needs_mixed_script_duration_retry(reference_text: str, generated_text: str) -> bool:
    """Identify text the former byte-based formula would under-allocate by at least 10%."""
    return legacy_byte_timing_ratio(reference_text, generated_text) < 0.90


def estimate_total_duration_seconds(
    reference_duration_seconds: float,
    reference_text: str,
    generated_text: str,
    speech_speed: float,
    duration_multiplier: float = 1.0,
) -> float:
    """Estimate the total reference-plus-generated duration expected by F5-TTS."""
    if reference_duration_seconds <= 0:
        raise ValueError("reference_duration_seconds must be greater than zero")
    if speech_speed <= 0:
        raise ValueError("speech_speed must be greater than zero")
    if duration_multiplier <= 0:
        raise ValueError("duration_multiplier must be greater than zero")
    reference_units = count_spoken_characters(reference_text)
    generated_units = count_spoken_characters(generated_text)
    generated_duration_seconds = (
        reference_duration_seconds * generated_units / reference_units / speech_speed * duration_multiplier
    )
    return reference_duration_seconds + generated_duration_seconds


def generate_speech(
    pipeline: Any,
    *,
    text: str,
    reference_audio: str,
    reference_text: str,
    output_file: str,
    speech_speed: float,
    duration_multiplier: float,
) -> str:
    """Generate speech with an explicit Unicode-aware duration instead of FlowTTS byte timing."""
    from flowtts.inference import convert_to_wav, remove_silence_edges
    from pydub import AudioSegment

    reference_file = reference_audio
    if not reference_audio.lower().endswith(".wav"):
        converted_reference = pipeline.temp_dir / "ref_converted.wav"
        convert_to_wav(reference_audio, str(converted_reference))
        reference_file = str(converted_reference)

    prepared_reference = pipeline.temp_dir / "temp_short_ref.wav"
    reference_segment = AudioSegment.from_file(reference_file)
    non_silent_reference = pipeline._process_audio_silence(reference_segment)
    prepared_segment = remove_silence_edges(non_silent_reference) + AudioSegment.silent(
        duration=pipeline.audio_config.silence_padding
    )
    prepared_segment.export(str(prepared_reference), format="wav")

    total_duration_seconds = estimate_total_duration_seconds(
        len(prepared_segment) / 1000,
        reference_text,
        text,
        speech_speed,
        duration_multiplier,
    )
    pipeline.model.infer(
        ref_file=str(prepared_reference),
        ref_text=reference_text,
        gen_text=text,
        target_rms=pipeline.audio_config.target_rms,
        cross_fade_duration=pipeline.audio_config.cross_fade_duration,
        nfe_step=pipeline.audio_config.nfe_step,
        cfg_strength=pipeline.audio_config.cfg_strength,
        sway_sampling_coef=0.0,
        speed=speech_speed,
        fix_duration=total_duration_seconds,
        file_wave=output_file,
        seed=pipeline.model_config.seed,
    )
    return str(Path(output_file))
