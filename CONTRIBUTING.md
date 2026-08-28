# Contributing

ขอบคุณที่สนใจช่วยพัฒนา JaiCue Studio โปรเจกต์นี้เน้นความเป็นส่วนตัว การทำงานแบบ local และการไม่ทำให้งานที่ประมวลผลค้างอยู่สูญหาย

## Development setup

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
npm ci
.venv\Scripts\pre-commit install
```

ต้องมี FFmpeg ใน `PATH` ชุดทดสอบปกติไม่ต้องใช้โมเดลหรือ GPU

## Before opening a pull request

```powershell
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
.venv\Scripts\mypy app
.venv\Scripts\pytest
npm run format:check
```

- เพิ่ม test สำหรับพฤติกรรมที่แก้ไข
- ห้าม commit model weights, reference audio, SRT, SQLite หรือไฟล์จาก `data/`
- การแก้ schema ต้องเพิ่ม Alembic revision และทดสอบกับฐานข้อมูลเดิม
- การเปลี่ยน cache key ต้องอธิบายผลต่อการ resume งานเก่า
