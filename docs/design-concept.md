# Design concept

เหตุผลเบื้องหลังการออกแบบ pipeline — บันทึกการตัดสินใจและที่มา (ไม่ใช่ตารางงาน)

## 1. ขอบเขต

- pipeline **จบที่ database** — ดึงอีเมล Dime → ปลดรหัส PDF → แยกรายการ → บันทึกลง PostgreSQL
- **frontend ไม่ใช่งานของ repo นี้** · Polyfi (financial hub) เข้ามาอ่านตาราง `transactions` เอง pipeline ไม่ส่งข้อมูลไปหา frontend
- สองระบบผูกกันผ่าน **schema ของ database** เท่านั้น → schema คือสัญญา เปลี่ยนต้องผ่าน migration

## 2. ทำไมเป็น ELT ไม่ใช่ ETL

```
Extract → Load raw → Transform (decrypt → parse → validate) → Load
```

เก็บอีเมลดิบลง database **ก่อน** แปลงข้อมูล เพราะ

- parser มีบั๊ก หรือ Dime เปลี่ยน layout → แก้โค้ดแล้วประมวลผลซ้ำจากข้อมูลดิบได้ ไม่ต้องดึงจาก Gmail ใหม่
- ตรวจย้อนได้เสมอว่ารายการไหนมาจากอีเมลฉบับไหน
- ขั้น Extract กับ Transform พังแยกกันได้ ไม่ลากกันล่ม

## 3. Flow และทางของ error

```
Extract email → Load raw (raw_emails) → Decrypt PDF → Parse → Validate + dedupe → Load (transactions)
                                          ↓ fail        ↓ fail     ↓ ซ้ำ
                                  parse_status = failed (+ สาเหตุ) / possible_duplicate
```

- ทุกขั้นที่พังต้องบันทึกสถานะ + สาเหตุ **ห้ามข้ามเงียบ**
- รายการที่สงสัยว่าซ้ำ → `possible_duplicate` ให้เจ้าของยืนยัน **ห้ามลบเอง**
- Scheduler สั่งรันทั้งหมด · รันซ้ำกี่รอบผลต้องเท่าเดิม (idempotent)
- จำว่าดึงอีเมลถึงฉบับไหนแล้ว (incremental) ไม่ดึงทั้งกล่องทุกรอบ

> "scan file" กับ "parse data" รวมเป็นขั้น Parse เดียว: pdfplumber ดึงข้อความ แล้ว regex แยกฟิลด์ · ไม่ใช้ OCR ตราบใดที่ PDF ของ Dime เป็นข้อความ (ยืนยันเมื่อได้ตัวอย่างจริง)
>
> "ingest → turn to sql → save" คือขั้น Load เดียว

## 4. Data model

```
raw_emails  (1) ──────< (0..n)  transactions
  ต้นฉบับอีเมล                       รายการซื้อขายที่แยกแล้ว
```

| ตาราง | 1 แถว = | หลักการ |
|---|---|---|
| `raw_emails` | อีเมล 1 ฉบับ | เก็บตามที่ได้จาก Gmail · ไม่แก้ไขหลังเข้า ยกเว้นคอลัมน์สถานะ · กันซ้ำด้วย `message_id` |
| `transactions` | การซื้อขาย 1 รายการ | มี foreign key กลับไป `raw_emails` · กันซ้ำด้วย `source_ref` |

- อีเมล 1 ฉบับอาจมีหลายรายการ หรือไม่มีเลย (parse ไม่ผ่าน) → ความสัมพันธ์ 1 ต่อ 0..n
- ทางเลือก: แยกไว้ใน schema `dime.*` เพื่อให้เห็นชัดว่าข้อมูลส่วนไหนเป็นของ pipeline เมื่ออยู่ DB เดียวกับ Polyfi — *ยังไม่ตัดสินใจ*

### `raw_emails` — คอลัมน์ที่ต้องมี (ร่าง, DDL ยังไม่เขียน)

| คอลัมน์ | ใช้ทำอะไร |
|---|---|
| `message_id` | ID จาก Gmail · unique · ใช้กับ `ON CONFLICT` |
| `received_at` | เวลาที่อีเมลเข้า |
| `sender`, `subject` | กรอง + debug |
| `body` | เผื่อข้อมูลอยู่ในเนื้อหา |
| `pdf_attachment` | ไฟล์ PDF (`BYTEA`) **ยังเข้ารหัส** |
| `fetched_at` | เวลาที่ pipeline ดึงมา |
| `parse_status` | สถานะ (ดูข้อ 5) |
| `parse_error` | สาเหตุที่พัง เช่น `wrong_password` |

## 5. สถานะของอีเมล (`parse_status`)

```
pending ──► parsed
   │
   ├──► failed (+ parse_error)
   │
   └──► possible_duplicate
```

- อีเมลเข้าใหม่ = `pending` · ขั้น Transform หยิบเฉพาะ `pending`
- ประมวลผลซ้ำหลังแก้บั๊ก = ตั้ง `failed` กลับเป็น `pending` แล้วรันใหม่

## 6. Decrypt

- ปลดรหัส **ในหน่วยความจำ** ไม่เขียนไฟล์ที่ปลดแล้วลงดิสก์ → ไม่มีไฟล์ข้อมูลการเงินค้างในเครื่อง
- รหัสดึง**อัตโนมัติ**จาก `.env` (`DIME_PDF_PASSWORD`) · ห้ามให้คนพิมพ์ทุกรอบ ไม่อย่างนั้น scheduler รันเองไม่ได้
- PDF ใน `raw_emails` เก็บแบบ**ยังเข้ารหัส** → ฐานข้อมูลรั่วก็ยังอ่านไม่ได้ เพราะรหัสอยู่นอก DB
- error ไม่มีรหัสผ่านอยู่ในข้อความ
- สาเหตุที่ล้มเหลว (ค่าเดียวกับที่ลง `parse_error`):

| reason | เมื่อไร |
|---|---|
| `wrong_password` | PDF เข้ารหัส + รหัสผิด |
| `missing_password` | PDF เข้ารหัส + ไม่ได้ตั้งรหัส |
| `not_a_pdf` | ไฟล์ว่าง / ไม่ใช่ PDF / เสียจนกู้ไม่ได้ |

- แยก `missing` / `wrong` **หลังเปิดไฟล์** เพราะ PDF ที่ไม่เข้ารหัสต้องผ่านได้แม้รหัสว่าง → เช็กรหัสก่อนเปิดไม่ได้
- จับ `PasswordError` ก่อน `PdfError` (เป็น subclass)
- ผลลัพธ์ save แบบไม่เข้ารหัส

- ข้อสังเกต: qpdf (เบื้องหลัง pikepdf) **ซ่อมไฟล์ที่เสียบางส่วนได้เอง** ไฟล์ที่ถูกตัดครึ่งจึงอาจเปิดได้ · ไฟล์ที่เปิดได้แต่ไม่มีหน้าเลยควรนับเป็น `not_a_pdf`

## 7. Load

- SQL ส่งค่าเป็น **parameter** เสมอ ห้ามต่อ string เอง (กัน SQL injection)
- `INSERT ... ON CONFLICT (...) DO NOTHING` → รันซ้ำไม่เกิดแถวซ้ำ
- **1 DB transaction ต่ออีเมล 1 ฉบับ** → พังกลางทางก็ rollback ทั้งฉบับ ไม่มีรายการครึ่ง ๆ กลาง ๆ

## 8. ตัวเลขเงิน

- ใช้ `Decimal` ใน Python และ `NUMERIC` ใน PostgreSQL · ห้าม `float` (ปัดเศษผิดกับเงินและหุ้นเศษส่วน)

## 9. คำถามที่ยังเปิด

- รหัส PDF ของ Dime ตั้งจากอะไร
- PDF ของ Dime เป็นข้อความหรือรูปภาพ (ตัดสินว่าต้อง OCR ไหม)
- ใช้ schema `dime.*` แยกหรือไม่
- เกณฑ์เช็กซ้ำกับรายการที่กรอกเอง (symbol, ประเภท, จำนวน, วันที่) ต้องคลาดเคลื่อนได้แค่ไหน
