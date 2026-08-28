"""Strict SRT parsing and validation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from charset_normalizer import from_bytes

TIME_RE = re.compile(
    r"^(?P<sh>\d{1,3}):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})\s*-->\s*"
    r"(?P<eh>\d{1,3}):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})(?:\s+.*)?$"
)
TAG_RE = re.compile(r"</?(?:b|i|u|font)(?:\s+[^>]*)?>", re.IGNORECASE)


@dataclass(slots=True)
class ParsedCue:
    position: int
    source_index: str
    start_ms: int
    end_ms: int
    text: str
    warnings: list[str]


@dataclass(slots=True)
class ParsedSrt:
    encoding: str
    cues: list[ParsedCue]
    warnings: list[str]


class SrtValidationError(ValueError):
    pass


def _to_ms(h: str, m: str, s: str, ms: str) -> int:
    minute, second = int(m), int(s)
    if minute > 59 or second > 59:
        raise SrtValidationError("นาทีหรือวินาทีใน timecode เกิน 59")
    return ((int(h) * 60 + minute) * 60 + second) * 1000 + int(ms)


def decode_srt(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        match = from_bytes(data).best()
        if match is None or match.encoding is None:
            raise SrtValidationError("ไม่สามารถตรวจหา encoding ของไฟล์ได้") from None
        return str(match), match.encoding


def parse_srt(data: bytes) -> ParsedSrt:
    text, encoding = decode_srt(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise SrtValidationError("ไฟล์ SRT ว่าง")

    blocks = re.split(r"\n\s*\n", text)
    cues: list[ParsedCue] = []
    global_warnings: list[str] = []
    previous_end = -1

    for block_no, block in enumerate(blocks, 1):
        lines = [line.strip() for line in block.split("\n")]
        if not any(lines):
            continue
        time_line = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_line is None:
            raise SrtValidationError(f"บล็อก {block_no}: ไม่พบ timecode")
        source_index = lines[0] if time_line > 0 else str(block_no)
        match = TIME_RE.match(lines[time_line])
        if not match:
            raise SrtValidationError(f"บล็อก {block_no}: timecode ไม่ถูกต้อง")
        values = match.groupdict()
        start = _to_ms(values["sh"], values["sm"], values["ss"], values["sms"])
        end = _to_ms(values["eh"], values["em"], values["es"], values["ems"])
        if end <= start:
            raise SrtValidationError(f"บล็อก {block_no}: เวลาจบต้องมากกว่าเวลาเริ่ม")
        spoken = " ".join(line for line in lines[time_line + 1 :] if line).strip()
        spoken = TAG_RE.sub("", spoken)
        if not spoken:
            raise SrtValidationError(f"บล็อก {block_no}: ไม่มีข้อความ")
        cue_warnings: list[str] = []
        if start < previous_end:
            cue_warnings.append("ช่วงเวลาทับกับ cue ก่อนหน้า")
            global_warnings.append(f"Cue {source_index} มีช่วงเวลาทับกัน")
        if time_line == 0:
            cue_warnings.append("ไม่มีหมายเลข cue; ระบบกำหนดตำแหน่งให้อัตโนมัติ")
        cues.append(ParsedCue(len(cues) + 1, source_index, start, end, spoken, cue_warnings))
        previous_end = max(previous_end, end)

    if not cues:
        raise SrtValidationError("ไม่พบ subtitle cue")
    return ParsedSrt(encoding, cues, global_warnings)
