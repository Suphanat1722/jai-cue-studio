# Changelog

รูปแบบเอกสารนี้อิงแนวทาง Keep a Changelog และโปรเจกต์ใช้ Semantic Versioning

## [0.4.2] - 2026-08-28

### Fixed

- เพิ่ม articulation margin 250 ms ในการประมาณเวลาสังเคราะห์ เพื่อให้ข้อความสั้นมีเวลาพูดครบและไม่กลืนคำที่ปลายเสียง
- เปลี่ยน cache revision และรีเซ็ต cue ที่สร้างโดยไม่มี articulation margin

## [0.4.1] - 2026-08-28

### Fixed

- ปิดการตัด reference audio ภายใน FlowTTS เมื่อผู้ใช้มี transcript เต็ม ป้องกันอัตราพูดที่คำนวณสั้นเกินจริงและเสียงกลืนคำ
- เปลี่ยน cache revision และรีเซ็ต cue ที่สร้างด้วย reference ซึ่งถูกตัดไม่ตรงกับ transcript

## [0.4.0] - 2026-08-28

### Added

- ค่า Settings สำหรับกำหนดเพดานเลื่อนเวลาเริ่ม 0–5,000 ms โดยมีค่าเริ่มต้น 1,000 ms
- รายงาน timeline ระบุเวลาเริ่มเดิม เวลาเริ่มจริง delay overlap และอัตราเร่งของทุก cue

### Changed

- ไม่บังคับให้เสียงจบตาม subtitle end time และไม่ยืดเสียงให้เต็มช่องว่าง
- เร่งเสียงเฉพาะเมื่อจะชน cue ถัดไป พร้อมลดเพดานจาก 1.35x เป็น 1.25x
- หากยังชนกันหลังเร่ง จะเลื่อน cue ถัดไปไม่เกินเพดาน และยอม mix เฉพาะส่วนที่เกินเพดาน

## [0.3.1] - 2026-08-28

### Fixed

- ใช้ reference audio หลัง preprocess ชุดเดียวกันทั้งการคำนวณ duration และ inference ป้องกันประโยคอ้างอิงติดนำหน้าทุก cue
- เปลี่ยน cache revision เพื่อไม่โหลดเสียงที่สร้างด้วยเส้นทางเดิมกลับมาใช้
- รีเซ็ต cue ที่ได้รับผลกระทบให้เป็น pending และพักงานไว้จนกว่าผู้ใช้จะกดทำต่อ

## [0.3.0] - 2026-08-28

### Added

- ตัวเล่นเสียงราย cue บนหน้าความคืบหน้า โดยไฟล์ต้องอยู่ใน directory ของงานนั้น
- ปุ่มลบโปรเจกต์จากรายการงาน หน้าความคืบหน้า และหน้าผลลัพธ์ พร้อมกล่องยืนยัน

### Changed

- การลบโปรเจกต์ใช้ staging directory และปฏิเสธงานที่ worker กำลังประมวลผล
- เพิ่มเอกสารอธิบายการแยกไฟล์ตาม UUID และเงื่อนไขใช้ cache ร่วมกัน

## [0.2.3] - 2026-08-28

### Changed

- จำกัดการ retry จากพลังงานปลายไฟล์เฉพาะข้อความที่สูตร UTF-8 เดิมประเมินเวลาต่ำจริง
- หลีกเลี่ยงการสร้างซ้ำโดยไม่จำเป็นสำหรับ cue ภาษาไทยปกติ

## [0.2.2] - 2026-08-28

### Fixed

- ประเมินความยาวเสียงจากอักขระ Unicode เพื่อไม่ให้ข้อความไทยปนอังกฤษถูกตัด
- ตรวจพลังงานช่วงท้ายของข้อความที่สูตร UTF-8 เดิมประเมินต่ำ และสร้างใหม่ด้วยเวลาที่เพิ่มขึ้นสูงสุดสามระดับ
- ไม่ cache เสียงที่ยังมีแนวโน้มถูกตัดหลังการสร้างใหม่

### Changed

- แยก wrapper การสร้างเสียงออกจาก `FlowTTSPipeline.__call__` เพื่อใช้ชื่อ `speech_speed`, `duration_multiplier` และ `total_duration_seconds` ที่สื่อความหมายตรงกว่า
- อนุญาตให้ทำเครื่องหมาย cue ที่สำเร็จแล้วเพื่อสร้างใหม่ขณะงานหยุดอยู่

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
