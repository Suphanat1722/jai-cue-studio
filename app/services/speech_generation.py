from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

GENERATION_END_MARGIN_SECONDS = 0.25
LATIN_LETTER_PRONUNCIATIONS = {
    "a": "เอ",
    "b": "บี",
    "c": "ซี",
    "d": "ดี",
    "e": "อี",
    "f": "เอฟ",
    "g": "จี",
    "h": "เอช",
    "i": "ไอ",
    "j": "เจ",
    "k": "เค",
    "l": "แอล",
    "m": "เอ็ม",
    "n": "เอ็น",
    "o": "โอ",
    "p": "พี",
    "q": "คิว",
    "r": "อาร์",
    "s": "เอส",
    "t": "ที",
    "u": "ยู",
    "v": "วี",
    "w": "ดับเบิลยู",
    "x": "เอ็กซ์",
    "y": "วาย",
    "z": "แซด",
}
STANDALONE_LATIN_LETTER = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z])(?![A-Za-z0-9_])")
CSHARP_TOKEN = re.compile(r"(?<![A-Za-z0-9_])C#(?![A-Za-z0-9_])", re.IGNORECASE)
CPP_TOKEN = re.compile(r"(?<![A-Za-z0-9_])C\+\+(?![A-Za-z0-9_])", re.IGNORECASE)
LETTER_INCREMENT_TOKEN = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z])(\+\+|--)(?![A-Za-z0-9_])")


def prepare_text_for_thai_tts(text: str) -> str:
    """Make short programming tokens explicit without changing the stored subtitle text."""
    prepared = CSHARP_TOKEN.sub("ซีชาร์ป", text)
    prepared = CPP_TOKEN.sub("ซีพลัสพลัส", prepared)
    prepared = LETTER_INCREMENT_TOKEN.sub(
        lambda match: (
            f"{LATIN_LETTER_PRONUNCIATIONS[match.group(1).lower()]}"
            f"{'พลัสพลัส' if match.group(2) == '++' else 'ลบลบ'}"
        ),
        prepared,
    )
    return STANDALONE_LATIN_LETTER.sub(
        lambda match: LATIN_LETTER_PRONUNCIATIONS[match.group(1).lower()], prepared
    )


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
    generated_duration_seconds += GENERATION_END_MARGIN_SECONDS / speech_speed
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
    """Generate only the continuation after preprocessing the reference exactly once."""
    import soundfile as sf
    from f5_tts.model.utils import seed_everything
    from flowtts.infer.utils_infer import infer_process, preprocess_ref_audio_text
    from flowtts.inference import convert_to_wav

    reference_file = reference_audio
    if not reference_audio.lower().endswith(".wav"):
        converted_reference = pipeline.temp_dir / "ref_converted.wav"
        convert_to_wav(reference_audio, str(converted_reference))
        reference_file = str(converted_reference)

    inference_reference, inference_reference_text = preprocess_ref_audio_text(
        reference_file,
        reference_text,
        clip_short=False,
    )
    try:
        reference_info = sf.info(inference_reference)
        reference_duration_seconds = reference_info.frames / reference_info.samplerate
        inference_text = prepare_text_for_thai_tts(text)
        total_duration_seconds = estimate_total_duration_seconds(
            reference_duration_seconds,
            inference_reference_text,
            inference_text,
            speech_speed,
            duration_multiplier,
        )
        seed = int(pipeline.model_config.seed)
        if seed == -1:
            seed = random.randrange(4294967295)
        seed_everything(seed)
        pipeline.model.seed = seed
        waveform, _, _ = infer_process(
            inference_reference,
            inference_reference_text,
            inference_text,
            pipeline.model.ema_model,
            pipeline.model.vocoder,
            pipeline.model.mel_spec_type,
            target_rms=pipeline.audio_config.target_rms,
            cross_fade_duration=pipeline.audio_config.cross_fade_duration,
            nfe_step=pipeline.audio_config.nfe_step,
            cfg_strength=pipeline.audio_config.cfg_strength,
            sway_sampling_coef=0.0,
            speed=speech_speed,
            fix_duration=total_duration_seconds,
            device=pipeline.model.device,
        )
        if waveform is None:
            raise RuntimeError("JaiTTS ไม่คืนข้อมูลเสียง")
        pipeline.model.export_wav(waveform, output_file)
    finally:
        generated_reference = Path(inference_reference)
        if generated_reference.resolve() != Path(reference_file).resolve():
            generated_reference.unlink(missing_ok=True)
    return str(Path(output_file))
