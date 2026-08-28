# Architecture

JaiCue Studio เป็น local-first single-user application ตัว FastAPI, SQLite และ inference process ทำงานในเครื่องเดียวกัน

## Packages

- `app/api` — HTTP routing, request validation และ response files
- `app/core` — paths, constants และ runtime configuration
- `app/repositories` — SQLite access และ data migrations
- `app/services` — SRT parsing, audio processing, queue worker และ model inference
- `app/static` — dependency-free browser interface
- `migrations` — Alembic schema history

## Runtime flow

1. FastAPI เริ่มระบบและอัปเกรด SQLite schema
2. inference process โหลด JaiTTS และ Vocos บน CUDA หรือ CPU หนึ่งครั้ง
3. queue worker ประเมินเวลาจากอักขระ Unicode และสร้างเสียงทีละ cue โดยลองเพิ่มเวลาสำหรับข้อความผสมที่ยังชนขอบไฟล์
4. หลัง cue สำเร็จ ระบบบันทึก cache และ SQLite ก่อนเริ่ม cue ถัดไป
5. เมื่อครบทุก cue ระบบวางเสียงตาม start time โดยไม่ยืดหรือบังคับจบที่ end time หากเสียงชน cue ถัดไปจะเร่งไม่เกิน 1.25x แล้วเลื่อน cue ถัดไปตามเพดานที่ตั้งไว้ ส่วนที่ยังเกินเพดานจึง mix ซ้อนกัน
6. FFmpeg ส่งออก WAV/MP3 และรายงาน requested start, actual start, delay, overlap และ speed ของทุก cue

## Persistence boundaries

`data/` เป็น runtime state และไม่อยู่ใน Git งานแต่ละงานมี UUID directory ของตัวเอง ส่วน `audio_cache` ใน SQLite เป็นดัชนีไปยัง WAV ที่สร้างแล้ว การ resume จึงต้องรักษาทั้งฐานข้อมูลและ `data/cache` ไว้คู่กัน

ไฟล์เสียงราย cue ถูกเสิร์ฟจาก path ที่ตรวจว่าต้องอยู่ใต้ UUID directory ของงานนั้นเท่านั้น การลบงานจะ stage directory ก่อนลบแถวฐานข้อมูลและลบไฟล์จริง ส่วน cache กลางไม่ถูกลบเพราะอาจใช้ร่วมกับงานอื่นที่มี input และ inference configuration ตรงกันทุกค่า

ก่อน inference ระบบ preprocess reference เพียงครั้งเดียว แล้วใช้ไฟล์และ transcript ที่ได้ชุดเดียวกันในการคำนวณ fixed duration และเป็น conditioning input โดยตรง จึงตัดช่วง reference ออกจาก mel output ที่ตำแหน่งเดียวกับที่ใช้สร้างจริง

ระบบปิด `clip_short` ของ FlowTTS เพราะการตัดเสียงโดยไม่ตัด transcript ที่ผู้ใช้กรอกให้ตรงกันจะทำให้อัตราพูดที่ประมาณได้เร็วเกินจริง Reference ที่ normalize แล้วจึงถูกเก็บครบทั้งเสียงและข้อความตลอด inference

ตัวประมาณ duration เพิ่ม articulation margin 250 ms หลังเวลาที่คำนวณตามสัดส่วนตัวอักษร โดยหารตาม speech speed เดียวกัน เพื่อให้คำสั้นมีพื้นที่ปิดพยางค์ครบโดยไม่แก้ waveform ภายหลัง

## Model boundary

JaiTTS weights ไม่รวมอยู่ใน repository ระบบค้นหา `model.pt` และ `vocab.txt` จาก `models/JaiTTS-F5TTS` หรือรูปแบบ Hugging Face cache ที่วางใน workspace เท่านั้น ส่วน Vocos ถูก cache แยกใน `data/hf-cache`
