# Security policy

## Supported versions

เฉพาะ release ล่าสุดบน branch `main` เท่านั้นที่ได้รับการแก้ไขด้านความปลอดภัย

## Reporting a vulnerability

กรุณาอย่าเปิด public issue หากปัญหาอาจเปิดเผยไฟล์เสียง subtitle path traversal หรือข้อมูลจากเครื่องผู้ใช้ ให้ใช้ GitHub private vulnerability reporting ของ repository นี้แทน พร้อมระบุขั้นตอนทำซ้ำและผลกระทบ

## Local security model

JaiCue Studio bind เฉพาะ `127.0.0.1` และไม่มีระบบยืนยันตัวตน จึงไม่ควรเปลี่ยน host เป็น `0.0.0.0` หรือเปิดพอร์ตออกอินเทอร์เน็ตโดยไม่มี authentication และ reverse proxy ที่เหมาะสม
