# Changelog

รูปแบบเอกสารนี้อิงแนวทาง Keep a Changelog และโปรเจกต์ใช้ Semantic Versioning

## [0.2.1] - 2026-08-28

### Fixed

- รองรับ FFmpeg บน Windows ที่ไม่มี `filter_complex_script` สำหรับงานขนาดเล็ก
- คงการใช้ filter script สำหรับงาน SRT ขนาดใหญ่เพื่อไม่ให้คำสั่งยาวเกินข้อจำกัดของ Windows

## [0.2.0] - 2026-08-28

### Added

- โครงสร้าง `api`, `core`, `repositories` และ `services`
- Alembic สำหรับ schema revisions
- Ruff, mypy, pre-commit และ test coverage
- CI บน Ubuntu และ Windows พร้อม Dependabot
- เอกสาร contributing, security และ architecture

### Changed

- เปลี่ยนเป็น local JaiTTS model เท่านั้น
- รวม project metadata และ dependencies ไว้ใน `pyproject.toml`

### Removed

- `.env.example`, `python-dotenv`, `HF_TOKEN` และ remote JaiTTS fallback
- requirements files ที่ซ้ำกับ `pyproject.toml`

## [0.1.0] - 2026-08-27

- Public release แรกของ JaiCue Studio
