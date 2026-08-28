# JaiCue Studio

โปรเจกต์นี้เริ่มจากปัญหาง่าย ๆ: subtitle มีเป็นพันบรรทัด แต่บริการ TTS แบบมีโควตาไปไม่ถึงปลายทาง ผมเลยทำ **JaiCue Studio** ให้แปลง SRT เป็นเสียงพากย์ไทยบนเครื่องตัวเอง ใช้เสียงอ้างอิงที่เราเลือก หยุดกลางทางได้ และกลับมาทำต่อโดยไม่เสียงานเดิม

ระบบใช้ `JTS-AI/JaiTTS-F5TTS`, F5-TTS และ PyTorch ข้อมูล โปรไฟล์เสียง และผลลัพธ์ไม่ถูกส่งออกจากเครื่อง ตัว JaiTTS checkpoint โหลดจาก workspace เท่านั้น

## ความสามารถหลัก

- สร้างเสียงแยกตาม subtitle cue และวางตาม SRT timecode
- รักษาเวลาเริ่มของ cue โดยไม่บังคับเสียงให้จบตาม subtitle end; เร่งเฉพาะเมื่อชน cue ถัดไปไม่เกิน 1.25x แล้วเลื่อนได้ตามเพดานที่กำหนด
- ทดลองฟังเสียงของ cue ที่สร้างเสร็จแล้วได้จากหน้าเว็บ
- เลียนเสียงจาก reference audio พร้อม transcript ที่ผู้ใช้กรอกเอง
- Pause, Resume, Cancel และทำต่อหลังปิดเครื่องโดยไม่สร้าง cue ที่สำเร็จแล้วซ้ำ
- ตรวจข้อความไทยปนอังกฤษที่เสียงยังดังถึงปลายไฟล์ และสร้างใหม่ด้วยเวลาที่เพิ่มขึ้นเพื่อลดการตัดกลางคำ
- Cache ตามโมเดล โปรไฟล์ seed และ inference settings
- ส่งออก WAV 24 kHz mono, MP3 และรายงาน cue ที่ล้นเวลา
- ลบโปรเจกต์พร้อม SRT เสียงราย cue และไฟล์ผลลัพธ์ได้ โดยไม่กระทบงานอื่น
- ใช้ CUDA โดยอัตโนมัติและ fallback เป็น CPU

## ข้อกำหนด

- Windows, Python 3.12, Git และ FFmpeg
- NVIDIA GTX 1070 Ti 8 GB หรือ GPU ที่รองรับ CUDA; ระบบ fallback เป็น CPU ได้แต่จะช้ามาก
- พื้นที่ว่างหลาย GB สำหรับ PyTorch, โมเดล JaiTTS และ Vocos
- ใช้เพื่อส่วนตัวหรือวิจัยที่ไม่ใช่เชิงพาณิชย์ตาม CC BY-NC 4.0

## ติดตั้งและใช้งาน

1. Clone หรือดาวน์โหลด source code โดยไม่ต้องนำ model weights หรือ `data/` มาจาก repository อื่น
2. ดับเบิลคลิก `setup.bat` หนึ่งครั้ง โปรแกรมจะสร้าง `.venv`, ติดตั้ง PyTorch CUDA 12.6 และ checkout `thonburian-tts` ที่ commit ซึ่งระบุแน่นอน
3. วาง `model.pt` และ `vocab.txt` ใน `models/JaiTTS-F5TTS/` หรือวาง Hugging Face snapshot cache ใน `models--JTS-AI--JaiTTS-F5TTS/snapshots/*`
4. ดับเบิลคลิก `start.bat`
5. เปิด [http://127.0.0.1:8766](http://127.0.0.1:8766)

ระบบอาจดาวน์โหลด Vocos ประมาณ 55 MB ในการโหลดครั้งแรก จากนั้นจะใช้ cache ใน `data/hf-cache` โดยไม่ต้องใช้ token

## สร้างโปรไฟล์เสียง

- ใช้เสียงพูดสะอาด ความยาวแนะนำ 5–15 วินาที
- รองรับ WAV, MP3, M4A, FLAC และ OGG
- กรอก transcript ให้ตรงกับเสียงทุกคำ
- ใช้เฉพาะเสียงของตนเองหรือเสียงที่ได้รับอนุญาต

## ข้อมูลและการทำต่อ

งาน โปรไฟล์เสียง cache และผลลัพธ์อยู่ใน `data/` ระบบบันทึกหลังจบทุก cue จึงปิดเครื่องแล้วกลับมาทำต่อได้ สำหรับฐานข้อมูลจาก Gemini backend รุ่นเดิม migration จะสำรอง SRT ไว้ใน `data/imports/` และตรวจ SHA-256 ก่อนลบเสียงเดิม

แต่ละโปรเจกต์เก็บไฟล์ใน `data/jobs/<UUID>/` แยกจากกัน การประกอบเสียงอ่านเฉพาะ cue ของโปรเจกต์นั้น ส่วน cache กลางจะใช้ซ้ำได้เมื่อโมเดล โปรไฟล์ ข้อความ seed และค่าการสร้างตรงกันทุกค่า จึงไม่มีการนำเสียงต่างโปรเจกต์มาปนกัน

โฟลเดอร์ `.venv`, `data`, `vendor` และ model weights ถูกระบุใน `.gitignore` และไม่ควร commit เพราะอาจมีเสียงบุคคล subtitle ที่มีลิขสิทธิ์ หรือไฟล์ขนาดใหญ่

## ทดสอบ

```powershell
python -m pip install -e ".[dev]"
python -m ruff check .
python -m mypy app
python -m pytest -q
```

ชุดทดสอบปกติใช้ mock inference และไม่ดาวน์โหลดโมเดลจริง

## โครงสร้าง repository

- `app/api/` — FastAPI routers และ request validation
- `app/core/` — configuration และ runtime paths
- `app/repositories/` — SQLite persistence และ data migration
- `app/services/` — inference, worker, audio pipeline และ SRT parser
- `migrations/` — Alembic schema revisions
- `tests/` — unit/integration tests ที่ไม่ต้องใช้ GPU
- `setup.bat` — ติดตั้ง runtime และ checkout inference source ที่ pin commit
- `start.bat` — เริ่มเว็บเซิร์ฟเวอร์บน localhost พอร์ต 8766
- `.github/workflows/tests.yml` — รัน tests อัตโนมัติบน GitHub Actions

อ่านภาพรวมการออกแบบที่ `docs/architecture.md` และแนวทางส่ง pull request ที่ `CONTRIBUTING.md`

## License

ตัว application code ใช้ MIT License ส่วน JaiTTS-F5TTS model weights ใช้ CC BY-NC 4.0 และไม่อนุญาตการใช้งานเชิงพาณิชย์ ดูรายละเอียดใน `THIRD_PARTY_NOTICES.md` ก่อนเผยแพร่หรือแจกจ่ายระบบ
