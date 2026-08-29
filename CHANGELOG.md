# Changelog

รูปแบบเอกสารนี้อิงแนวทาง Keep a Changelog และโปรเจกต์ใช้ Semantic Versioning

## [0.7.1] - 2026-08-29

### Fixed

- แก้ข้อความยาวที่ FlowTTS แบ่งหลาย batch แล้วได้รับ `fix_duration` ของทั้งประโยคซ้ำทุก batch
- คำนวณระยะเวลาแยกต่อ batch, ประมวลผลตามลำดับ และ crossfade เฉพาะเสียงผลลัพธ์
- เปลี่ยน cache/pipeline revision เพื่อไม่ใช้เสียงยาวที่สร้างด้วยสูตรเดิมซ้ำ

## [0.7.0] - 2026-08-29

### Added

- Alembic hardening revision, portable relative paths, cue quality/timing metadata, cache cleanup และ glossary ต่อโปรเจกต์
- Compact status API, cue pagination/search/filter, output revision และ Host/Origin/path validation
- หน้าเว็บอัปเดตเฉพาะสถานะระหว่าง poll, เพิ่มตัวกรอง cue ที่มีคำเตือน และจำกัด cache ตามอายุ/ขนาด
- บันทึกเวลาแยกต่อ inference pass และป้องกัน output revision traversal กับ glossary replacement พิเศษ
- เพิ่ม typed response schema ให้ status, cue pagination, glossary และ local settings ใน OpenAPI
- Test coverage ขั้นต่ำ 85% พร้อม lifecycle, adaptive retry, migration และ security tests

### Changed

- หน้าเว็บ poll เฉพาะสถานะและแสดง cue ครั้งละ 100 รายการ แทนการสร้าง DOM 1,305 แถวใหม่ทุก 1.5 วินาที
- SRT validation ตรวจ index ซ้ำ/ขาด, timecode ย้อนหลัง, encoding confidence, control character และล้าง markup ก่อนส่ง TTS
- Reference normalization ตัด silence เฉพาะหัว/ท้ายโดยรักษาช่วงหยุดภายใน

## [0.6.0] - 2026-08-29

### Changed

- Automatic cutoff retry เหลือสูงสุดสองรอบ (1.10 และ 1.35) และเลือก candidate จาก tail metrics
- Manual Retry เพิ่ม generation revision/seed ใหม่ พร้อมโหมด normal หรือ longer 1.65
- Preprocess reference ครั้งเดียวต่อ profile ใน inference process และเพิ่ม timing/ETA ต่อ cue
- ยกเลิกการแปลงภาษาอังกฤษอัตโนมัติทั้งหมด; การออกเสียงพิเศษใช้ glossary ที่ผู้ใช้กำหนดเท่านั้น

## [0.5.0] - 2026-08-29

### Fixed

- เพิ่ม worker-acknowledged `pausing`/`cancelling` ป้องกัน Resume ข้าม cue และป้องกันลบขณะประมวลผล
- ล็อก voice/NFE/speed หลังมี cue สำเร็จ และตรวจไฟล์ทุก cue ก่อนประกอบ
- แบ่ง FFmpeg เป็น stem ละ 64 cue เพื่อให้ command line ต่ำกว่า 20,000 ตัวอักษรบน Windows
- สร้าง output revision แบบ atomic และเติม master ให้ครอบคลุม timecode สุดท้าย

## [0.4.4] - 2026-08-29

### Fixed

- อ่านตัวอักษรอังกฤษที่ยืนเดี่ยวด้วยชื่อออกเสียงภาษาไทยก่อนส่ง JaiTTS เช่น `i` เป็น `ไอ` และ `x` เป็น `เอ็กซ์`
- เก็บข้อความ SRT ต้นฉบับไว้ตามเดิม และเปลี่ยน cache revision เพื่อไม่ใช้เสียงที่เคยละตัวอักษรเดี่ยวซ้ำ

## [0.4.3] - 2026-08-29

### Fixed

- กู้คืน cue ที่ค้างในสถานะ `processing` เมื่อกดทำต่อหรือเปิดโปรแกรมใหม่ โดยไม่รีเซ็ต cue ที่สร้างสำเร็จแล้ว
- ป้องกันข้อผิดพลาดที่ไม่คาดคิดใน inference ทิ้ง cue ค้างและถูกข้ามในการประมวลผลรอบถัดไป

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
