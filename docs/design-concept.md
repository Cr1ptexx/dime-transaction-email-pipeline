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

บันทึกว่า "ได้อีเมลฉบับนี้มาแล้ว" ลง database **ก่อน** แปลงข้อมูล เพราะ

- parser มีบั๊ก หรือ Dime เปลี่ยน layout → แก้โค้ดแล้วประมวลผลซ้ำได้ทุกฉบับ
- ตรวจย้อนได้เสมอว่ารายการไหนมาจากอีเมลฉบับไหน
- ขั้น Extract กับ Transform พังแยกกันได้ ไม่ลากกันล่ม

> ข้อมูลดิบตัวจริง (ไฟล์ PDF) **ไม่เก็บใน database** · Gmail เป็นที่เก็บต้นฉบับ (source of truth) ส่วน `raw_emails` เก็บแค่ตัวชี้กลับไปหาต้นฉบับ + ลายนิ้วมือไฟล์ (sha256) · เหตุผลอยู่ที่ข้อ 11

## 3. Flow และทางของ error

```
Extract email → Load raw (raw_emails: metadata + sha256) → Decrypt PDF → Parse → Validate + dedupe → Load (transactions)
                                                              ↓ fail        ↓ fail     ↓ ซ้ำ
                                                      parse_status = failed (+ สาเหตุ) / possible_duplicate
```

- PDF อยู่ในหน่วยความจำตลอดทาง ตั้งแต่ดึงจาก Gmail จนถึง Parse · จบรอบแล้วทิ้ง ไม่ลง DB และไม่ลงดิสก์
- ประมวลผลซ้ำ → ดึงอีเมลจาก Gmail อีกครั้งด้วย `message_id` → เทียบ sha256 ว่าเป็นไฟล์เดิม → ทำต่อตามปกติ

- ทุกขั้นที่พังต้องบันทึกสถานะ + สาเหตุ **ห้ามข้ามเงียบ**
- รายการที่สงสัยว่าซ้ำ → `possible_duplicate` ให้คนตรวจยืนยัน **ห้ามลบเอง**
- Scheduler สั่งรันทั้งหมด · รันซ้ำกี่รอบผลต้องเท่าเดิม (idempotent)
- รายละเอียด Validate อยู่ข้อ 12 · ใครร้อยขั้นและใคร commit อยู่ข้อ 13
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
| `raw_emails` | อีเมล 1 ฉบับ | เก็บแค่ metadata + sha256 ของไฟล์แนบ (ไม่เก็บ PDF / body) · ไม่แก้ไขหลังเข้า ยกเว้นคอลัมน์สถานะ · กันซ้ำด้วย `message_id` |
| `transactions` | การซื้อขาย 1 รายการ | มี foreign key กลับไป `raw_emails` · กันซ้ำด้วย `source_ref` |

- อีเมล 1 ฉบับอาจมีหลายรายการ หรือไม่มีเลย (parse ไม่ผ่าน) → ความสัมพันธ์ 1 ต่อ 0..n
- **ตารางทั้งหมดอยู่ใน schema `dime`** เช่น `dime.raw_emails`, `dime.transactions` · เหตุผล:
  - กันชื่อชนเมื่ออยู่ DB เดียวกับ Polyfi (Polyfi อาจมี `transactions` ของตัวเอง)
  - เห็นชัดว่าตารางไหนเป็นของ pipeline
  - คุมสิทธิ์ตามสัญญาได้: Polyfi ได้แค่ `USAGE` + `SELECT` บน `dime` → อ่านได้ เขียนไม่ได้ (migration 003 · ข้อ 17)
  - migration สร้างด้วย `CREATE SCHEMA IF NOT EXISTS dime` · ใน SQL เขียนชื่อเต็ม `dime.<table>` ไม่พึ่ง `search_path`

### `raw_emails` — คอลัมน์ (migration 001)

| คอลัมน์ | ใช้ทำอะไร |
|---|---|
| `id` | primary key (surrogate key) · `BIGINT GENERATED ALWAYS AS IDENTITY` · ใช้ภายใน DB และให้ `transactions` อ้างอิง |
| `message_id` | ID จาก Gmail (natural key) · `NOT NULL UNIQUE` · ใช้กับ `ON CONFLICT` · ใช้ดึงต้นฉบับกลับมาตอนประมวลผลซ้ำ |
| `thread_id` | ID ของ thread ใน Gmail · ช่วย debug |
| `received_at` | เวลาที่อีเมลเข้า (`TIMESTAMPTZ`) |
| `sender`, `subject` | กรอง + debug · ไม่มีข้อมูลส่วนตัว |
| `attachment_filename` | ชื่อไฟล์แนบ · ใช้หา part ที่ถูกต้องตอนดึงซ้ำ |
| `attachment_sha256` | ลายนิ้วมือไฟล์ · ยืนยันว่าไฟล์ที่ดึงซ้ำคือไฟล์เดิม · ย้อนกลับเป็นเนื้อหาไม่ได้ |
| `attachment_size` | ขนาดไฟล์ (ไบต์) · เช็กความผิดปกติ |
| `fetched_at` | เวลาที่ pipeline ดึงมา |
| `parse_status` | สถานะ (ดูข้อ 5) |
| `parse_error` | **รหัส**สาเหตุที่พัง เช่น `wrong_password` · ห้ามใส่ข้อความที่ดึงจาก PDF |
| `parsed_at` | เวลาที่ประมวลผลรอบล่าสุดจบ · ตั้งทุกครั้งที่ออกจาก `pending` ทั้งสำเร็จและล้ม |

**ตัดออกโดยตั้งใจ:** `body`, `pdf_attachment`, header อื่น (`To:`, `Received:` ฯลฯ) — ดูข้อ 11

- **ทำไมมีทั้ง `id` และ `message_id`**: `id` สั้น query ง่าย และ foreign key ใน `transactions` เล็กกว่าการอ้างอิงด้วยสตริง · แต่ `id` เป็นแค่เลขภายใน DB ล้าง DB แล้วดึงใหม่จะได้เลขใหม่ → การกันซ้ำและการดึงต้นฉบับซ้ำต้องใช้ `message_id` เสมอ (`ON CONFLICT (message_id)` ไม่ใช่ `(id)`)
  - ใช้ `IDENTITY` แทน `SERIAL` เพราะเป็นมาตรฐาน SQL · `ALWAYS` กันการใส่ `id` เองโดยไม่ตั้งใจ
  - `id` **กระโดดได้** (เช่น 1, 2, 3, 47): `INSERT ... ON CONFLICT DO NOTHING` ที่ชนแถวเดิมก็ใช้เลขจาก sequence ไปแล้ว เป็นพฤติกรรมปกติของ Postgres · ห้ามใช้ `id` นับจำนวนอีเมล
- ไม่เก็บ `attachmentId` ของ Gmail เป็นตัวอ้างอิงถาวร เพราะ ID นี้อาจไม่คงที่ระหว่างการเรียก API แต่ละครั้ง → ตอนดึงซ้ำให้ดึง message แล้วหา part จาก `attachment_filename` + เทียบ `attachment_sha256`
- `parse_status` เป็น `TEXT` + `CHECK` จำกัด 4 ค่า (`pending`, `parsed`, `failed`, `possible_duplicate`) · ไม่ได้บังคับด้วย `CHECK` ว่า `failed` ต้องมี `parse_error` (orchestrator เป็นคนใส่)
- **อีเมล 1 ฉบับมี PDF 1 ไฟล์เสมอ** (ยืนยันจากอีเมลจริง) → เก็บข้อมูลไฟล์แนบเป็นคอลัมน์ใน `raw_emails` ได้ ไม่ต้องแยกตาราง attachment · ถ้าเจอฉบับที่มี 0 หรือมากกว่า 1 ไฟล์ ให้ถือว่าผิดรูปแบบ (ตรงกับ `EmlError` ในข้อ 16)

## 5. สถานะของอีเมล (`parse_status`)

```
pending ──► parsed
   │
   ├──► failed (+ parse_error)
   │
   └──► possible_duplicate
```

- อีเมลเข้าใหม่ = `pending` · ขั้น Transform หยิบเฉพาะ `pending`
- ประมวลผลซ้ำหลังแก้บั๊ก = ตั้ง `failed` กลับเป็น `pending` แล้วรันใหม่ · pipeline ดึง PDF จาก Gmail ใหม่ด้วย `message_id`
- ถ้าอีเมลต้นฉบับถูกลบจาก Gmail ไปแล้ว → `failed` + `source_missing` (ไม่ลบแถว เพราะ `transactions` ที่เคยแยกไว้ยังอ้างถึงอยู่)

## 6. Decrypt

- ปลดรหัส **ในหน่วยความจำ** ไม่เขียนไฟล์ที่ปลดแล้วลงดิสก์ → ไม่มีไฟล์ข้อมูลการเงินค้างในเครื่อง
- รหัสดึง**อัตโนมัติ**จาก `.env` (`DIME_PDF_PASSWORD`) · ห้ามให้คนพิมพ์ทุกรอบ ไม่อย่างนั้น scheduler รันเองไม่ได้
- **วิธีที่ Dime ตั้งรหัส PDF ตั้งใจไม่บันทึกไว้ที่ไหนเลย** (repo, README, เอกสาร) · ถ้าเขียนบอกว่ารหัสตั้งจากข้อมูลอะไร ก็เท่ากับบอกวิธีเดารหัสของทุกคนที่ใช้ Dime · README บอกแค่ให้ใส่รหัสใน `.env`
- **ไม่นับว่า PDF ที่ล็อกไว้ปลอดภัย** · รหัสของโบรกเกอร์มักตั้งจากข้อมูลส่วนตัวที่คนรู้จักเดาได้ → จึงไม่เก็บ PDF ใน DB เลย (ข้อ 11)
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

## 7. Parse

- แยก 2 ชั้น: `parse_confirmation_text(text)` เป็น **pure function** (รับ `str` คืน dataclass ไม่แตะ PDF/ดิสก์/DB) · `parse_confirmation(pdf_bytes)` แค่ใช้ pdfplumber ดึงข้อความทุกหน้าแล้วส่งต่อ
- เหตุผล: test ส่วนใหญ่ป้อนข้อความตรง ๆ ได้ ไม่ต้องสร้าง PDF ทุกเคส → เร็ว อ่านง่าย · ถ้าวันหนึ่งเปลี่ยนตัวดึงข้อความ (เช่นใช้ OCR) ตรรกะ parse ไม่ต้องแก้
- สาเหตุที่ล้มเหลว (ลง `parse_error`): `no_text`, `no_trades`, `malformed_row`, `unknown_transaction_type`, `unsupported_currency`, `missing_summary`, `missing_fx` · รายละเอียดบอกแค่ตำแหน่ง/ชื่อช่อง ไม่มีค่าจริง
- **`missing_fx`**: หาบรรทัด `THB/USD = ...` หรือวันที่ของมันไม่เจอ → ล้มทั้งฉบับ (`field=tax_fx_rate` / `field=tax_fx_date`) · เหตุผล: เอกสารจริงทุกฉบับที่เห็นมีบรรทัดนี้ และการเทียบ FX (V5 ข้อ 12) เป็นข้อเดียวที่ตรวจค่า THB ของแถว BUY ได้ → FX หาย = layout น่าจะเปลี่ยน ห้ามผ่านเงียบ · validate ยังเช็ก `None` ไว้เผื่อมีคนเรียกตรง ๆ

### ดูรูปแบบข้อมูลก่อนเขียน parser (dump แบบเซนเซอร์)

- parser ต้องรู้ว่า pdfplumber ดึงข้อความจาก PDF จริงออกมาเรียงแบบไหน แต่ PDF จริงมีข้อมูลส่วนตัว เอาเข้า repo ไม่ได้
- `scripts/dump_pdf_layout.py` ปลดรหัสในหน่วยความจำ (รหัสจาก `.env` ผ่าน `load_settings()` → `decrypt_pdf`) แล้วพิมพ์ `extract_text()` / `extract_tables()` **ออกจอเท่านั้น** ไม่เขียนไฟล์
- ตัวเลขทุกตัวกลายเป็น `9` แต่รูปแบบยังอยู่ (`9,999.99`) ส่วนหัวหน้า 1 และบรรทัดท้ายกระดาษ (มีชื่อลูกค้า) ถูกซ่อน · ชื่อที่อยู่ที่อื่นปิดอัตโนมัติไม่ได้ ต้องอ่านทวนก่อนส่งต่อทุกครั้ง
- ผล dump ใช้ทำ regex ของ parser, PDF จำลอง (`tests/pdf_factory.py`) ที่หน้าตาเหมือนของจริงแต่ใช้ค่าปลอม และ test case → repo มีแค่**รูปแบบ** ไม่มี**ข้อมูล**

## 8. Load

### ตาราง `transactions` (migration 002)

- 1 แถว = 1 order · อีเมล 1 ฉบับมีได้หลาย order → `raw_email_id` เป็น foreign key ไป `raw_emails(id)` ไม่ใส่ UNIQUE
- `source_ref` = order_id · `TEXT NOT NULL UNIQUE` · เป็นรหัส ไม่ใช่ตัวเลขที่เอาไปคำนวณ เก็บเป็น TEXT กันเลข 0 นำหน้าหาย
- ตัวเลขทุกช่องใช้ `NUMERIC` ไม่กำหนด scale → เก็บตามที่ Dime พิมพ์ ไม่ปัด · `NUMERIC(20,2)` จะปัดราคา 4 ทศนิยมเงียบ ๆ, `BIGINT` จะปัดหุ้นเศษส่วนเป็นจำนวนเต็ม
- `tax_fx_rate` / `tax_fx_date` ใส่ทุกแถว ถึงจะซ้ำในฉบับเดียวกัน → Polyfi อ่านแถวเดียวรู้เลยว่า THB คิดจากอัตราไหน ไม่ต้อง join
- ไม่เก็บกล่องสรุปหน้า 2 · ใช้ตรวจตอน validate แล้ว และคำนวณจากแถวได้อีก
- มี CHECK ซ้ำกับ validate (type BUY/SEL, currency USD, ค่า > 0 / ≥ 0, FX NOT NULL) · validate กันแค่ข้อมูลที่มาทาง pipeline ส่วน CHECK กันทุกทางที่เข้าตารางได้ (สคริปต์อื่น, insert มือ, orchestrator ลืมเรียก validate) · ตารางคือสัญญากับ Polyfi ต้องจริงเสมอ
- index บน `raw_email_id` เพราะ Postgres ไม่สร้างให้ foreign key เอง · ข้อมูลน้อยยังไม่จำเป็น แต่ใส่ไว้ตามหลัก
- migration = ประวัติการเปลี่ยนโครงสร้างของทั้ง DB ไม่ใช่ของตารางเดียว · รันไปแล้วห้ามแก้ อยากเปลี่ยนให้เขียนไฟล์ใหม่

### `load_transactions(conn, raw_email_id, parsed) -> LoadOutcome`

- map `ParsedTrade` → คอลัมน์: `order_id` → `source_ref` · FX จากระดับเอกสารคัดลอกลงทุกแถว · `raw_email_id` มาจากพารามิเตอร์
- ผล 3 แบบ: `INSERTED` (มีแถวใหม่อย่างน้อย 1) · `ALREADY_LOADED` (ทุกแถวมีแล้วจากอีเมลเดียวกัน = รันซ้ำ) · `POSSIBLE_DUPLICATE` (มี order ชนกับอีเมลอื่น)
- เช็กก่อน insert ด้วย `SELECT ... WHERE source_ref = ANY(...)` · `ON CONFLICT DO NOTHING` บอกได้แค่ว่าชน ไม่บอกว่าชนกับอีเมลไหน
- ชนกับอีเมลอื่น → ไม่ insert อะไรเลยจากฉบับนั้น · ให้เราตัดสินทั้งฉบับทีเดียว ไม่ต้องไล่ดูว่าแถวไหนเข้าไปแล้ว
- ยังใส่ `ON CONFLICT (source_ref) DO NOTHING` ไว้เป็นตาข่ายชั้นสุดท้าย
- ไม่ commit · ไม่แตะ `parse_status` · error จาก DB ปล่อยออกไป → orchestrator เป็นคน commit / rollback และตั้งสถานะ
- **1 DB transaction ต่ออีเมล 1 ฉบับ** → พังกลางทางก็ rollback ทั้งฉบับ ไม่มีรายการครึ่ง ๆ กลาง ๆ
- SQL ส่งค่าเป็น parameter เสมอ ห้ามต่อ string เอง (กัน SQL injection)

**ยืนยันแล้ว:** order_id ของ Dime ไม่ซ้ำข้ามเอกสาร → ใช้ order_id เป็น `source_ref` ได้ตรง ๆ · `UNIQUE` บน `source_ref` บังคับกติกานี้ในระดับ DB ถ้าวันหนึ่งเจอ order_id ซ้ำ `ON CONFLICT DO NOTHING` จะไม่ใส่แถวซ้ำ (ไม่ทับข้อมูลเดิม)

## 9. ตัวเลขเงิน

- ใช้ `Decimal` ใน Python และ `NUMERIC` ใน PostgreSQL · ห้าม `float` (ปัดเศษผิดกับเงินและหุ้นเศษส่วน)
- Dime ปัดเศษทีละช่องตอนแสดงผล (คำนวณจากค่าที่ยังไม่ปัด) → ผลบวกของช่องที่ปัดแล้วอาจไม่เท่ายอดที่พิมพ์ · ตัวอย่างแรกพบว่า ค่าธรรมเนียมก่อน VAT + VAT ต่างจากค่าธรรมเนียมรวม VAT อยู่ 0.01
- ขั้น Validate เทียบยอดแบบมี tolerance ไม่เทียบเท่ากันเป๊ะ · **tolerance คิดจากจำนวนทศนิยมที่พิมพ์** ไม่ใช่ค่าคงที่ ±0.01 (รายละเอียดข้อ 12) · เก็บค่าตามที่ Dime พิมพ์ ไม่คำนวณใหม่แทน
- สร้าง `Decimal` จากสตริงเสมอ: `Decimal(0.005)` (สร้างจาก float) ไม่เท่ากับ `Decimal("0.005")` เพราะ float เก็บ 0.005 ตรง ๆ ไม่ได้

## 10. รูปแบบเอกสาร Dime (จากเอกสารจริง บันทึกเฉพาะโครงสร้าง ไม่มีค่าจริง)

- 2 หน้า: หน้า 1 = ส่วนหัวข้อมูลลูกค้า (ข้อมูลส่วนตัว) + ตาราง Order History · หน้า 2 = สรุปยอด (THB) + อัตราแลกเปลี่ยน + คำอธิบายรหัสรายการ + เงื่อนไข
- ข้อมูลส่วนตัวอยู่ทั้งส่วนหัว (ชื่อ ที่อยู่ เลขบัตร เลขบัญชี เลขผู้เสียภาษี) **และส่วนท้ายกระดาษ (ชื่อลูกค้า)** → ทำตัวอย่างต้องปิดทั้งสองที่
- ตาราง Order History: 1 แถว = 1 คำสั่ง · 1 ฉบับมีได้หลายแถว

| ฟิลด์ | รูปแบบ |
|---|---|
| Order ID | ตัวเลข |
| Settlement Date | `DD/MM/YYYY` ปี ค.ศ. (อ่านเป็น MM/DD จะผิด) |
| Transaction Type | `BUY` ซื้อ · `SEL` ขาย · `REW` ได้หุ้นเป็นรางวัล · `EXC` / `EXP` ใช้สิทธิ์ call / put options (ตามคำอธิบายรหัสในหน้า 2) |
| Securities | ชื่อหุ้น + ตลาดในวงเล็บ เช่น `[XNAS]` |
| Unit | หุ้นเศษส่วน ทศนิยมถึง 7 ตำแหน่ง |
| Unit Price, Currency | ราคาต่อหุ้นในสกุลของหุ้น (USD) |
| Gross / Fee incl. VAT / WHT / Total | **ช่องละ 2 ค่าซ้อนกัน**: บน = USD, ล่าง = THB |

- สรุปยอด (THB): Total Buy, Total Sell, Total Fee (excl. VAT), Discount, Fee after discount, VAT, Withholding Tax
- อัตราแลกเปลี่ยนไม่อยู่ในตาราง แต่**พิมพ์ไว้ที่หน้า 2** เป็นบรรทัด `THB/USD = x.xxxx` พร้อมวันที่อ้างอิง (บรรทัดไทย พ.ศ. + บรรทัดอังกฤษ ค.ศ. เขียนชื่อเดือนเต็ม เช่น `DD Month YYYY` · มีเลขเชิงอรรถตัวยกนำหน้า)
- **อัตรานี้คืออัตราอ้างอิงเพื่อคำนวณภาษี** (อัตราซื้อถัวเฉลี่ยเงินโอนของ BOT ตามที่เชิงอรรถระบุ) **ไม่ใช่อัตราที่ Dime ใช้แลกเงินจริง** · ช่อง THB ในตาราง = USD × อัตรานี้ → เป็นมูลค่าอ้างอิงทางภาษี ไม่ใช่เงินบาทที่จ่ายจริง · ต้นทุนค่าแลกเงินจริง (spread ตอนแลก THB→USD) อยู่นอกเอกสารนี้
- เอกสารบอกเองว่าการแลกเงินจริงทำกับธนาคารเกียรตินาคินภัทร ตามอัตราที่ธนาคารกำหนด → ต้นทุน FX จริงต้องหาจากแหล่งอื่น ไม่ใช่ PDF นี้
- เอกสารระบุว่า **ไม่รวมค่าธรรมเนียมอื่น** (SEC, TAF, ADR, CAT, ORF, OCC) → ยอดในเอกสารอาจไม่ตรงกับเงินที่ถูกหักจริงทุกบาท

### pdfplumber อ่านออกมาเป็นแบบไหน (ผล dump แบบเซนเซอร์)

- **เป็นข้อความ ไม่ใช่รูปภาพ** → ไม่ต้อง OCR · ภาษาไทยดึงออกมาอ่านได้ปกติ
- **`extract_tables()` ได้ 0 ตารางทั้งสองหน้า** (ตารางไม่มีเส้นขอบ) → parser ใช้ `extract_text()` อย่างเดียว
- หัวตาราง Order History ถูกตัดเป็น 3 บรรทัด → ต้องข้าม ไม่ใช่แถวข้อมูล
- **1 order = 2 บรรทัดติดกัน**:
  - บรรทัดบน: `order_id  DD/MM/YYYY  TYPE  SYMBOL  unit  unit_price  CCY  gross_usd  fee_usd  wht_usd  total_usd`
  - บรรทัดล่าง: `[EXCHANGE]  gross_thb  fee_thb  wht_thb  total_thb`
- ตัวเลขมี comma คั่นหลักพัน · unit ทศนิยม 7 ตำแหน่ง
- **หน้า 2 มีสองคอลัมน์ แล้ว pdfplumber เอามาต่อกันเป็นบรรทัดเดียว**: คอลัมน์ซ้าย (คำอธิบายค่าธรรมเนียม SEC/TAF/... ที่มีตัวเลขเยอะ) + คอลัมน์ขวา (สรุปยอด) → หาตัวเลขแบบกวาดทั้งบรรทัดจะจับผิดตัว
- สรุปยอดทั้ง 7 ช่องเรียงแบบเดียวกัน: **ป้ายภาษาอังกฤษอยู่ท้ายบรรทัด และค่า = ตัวเลขตัวสุดท้ายของบรรทัดก่อนหน้า** (Discount: ค่าอยู่บรรทัดเดี่ยว ๆ) · ป้ายไทยซ้อนกันเอง (`ภาษีมูลค่าเพิ่ม (THB)` อยู่ใน `ไม่รวมภาษีมูลค่าเพิ่ม (THB)`) และ `Total Fee (Exclude VAT)` / `Total Fee After Discount` ขึ้นต้นเหมือนกัน → ยึดป้ายอังกฤษแบบเทียบท้ายบรรทัด
- FX: เลขเชิงอรรถตัวยกออกมาเป็น**บรรทัดเดี่ยว** · วันที่อยู่ท้ายบรรทัดอังกฤษ `... as of DD Month YYYY` · อัตราอยู่บรรทัดของตัวเอง `THB/USD = x.xxxx`
- หน้า 2 มีบรรทัดคำอธิบายรหัส (`BUY ซื้อหลักทรัพย์ (Buy)` ...) → ถ้าค้นหา `BUY` ทั้งเอกสารจะนับเป็น order ผิด ๆ · ต้องจับแถว order ด้วยรูปแบบเต็ม (order id + วันที่ + type)
- หน้า 2 มีเลขบัญชีเพื่อซื้อขายหลักทรัพย์ต่างประเทศ → parser ห้ามดึง
- ท้ายกระดาษทุกหน้า: `<ชื่อลูกค้า> แผ่นที่ / Page n /N` → สคริปต์ dump ซ่อนให้ · parser ไม่ใช้

## 11. ข้อมูลส่วนตัวและความปลอดภัย

หลักใหญ่: **repo นี้โชว์ concept และวิธีทำ ไม่โชว์ข้อมูล** · คนอ่าน repo ต้องเข้าใจและรันได้ครบโดยไม่เห็นข้อมูลจริงแม้แต่ฉบับเดียว

### ข้อมูลในอีเมล 1 ฉบับ และสิ่งที่เก็บ

| ส่วน | ความเสี่ยง | เก็บไหม |
|---|---|---|
| `message_id`, `thread_id`, เวลา | ต่ำ | เก็บ |
| ผู้ส่ง, หัวเรื่อง | ต่ำ | เก็บ |
| ผู้รับ (`To:`), header อื่น | กลาง | ไม่เก็บ |
| body | สูง (ชื่อ, ลิงก์ที่มี token) | ไม่เก็บ |
| PDF แนบ | สูงมาก (ชื่อ ที่อยู่ เลขบัตร เลขบัญชี ยอดเงิน) | ไม่เก็บ · เก็บแค่ sha256 |
| รายการซื้อขายที่แยกแล้ว | กลาง | เก็บใน `transactions` · **ไม่มีชื่อ / เลขบัญชี** |

### ทำไมไม่เก็บ PDF (เลือกแบบ A)

| แบบ | วิธี | ข้อแลก |
|---|---|---|
| **A (เลือก)** | ไม่เก็บ PDF · Gmail เป็นต้นฉบับ · DB เก็บตัวชี้ + sha256 | DB หลุดก็ไม่มีไฟล์ให้เดารหัส · แต่ลบอีเมลใน Gmail แล้วประมวลผลซ้ำไม่ได้ และต้องต่อเน็ตตอนประมวลผลซ้ำ |
| B | เก็บ PDF แต่เข้ารหัสซ้ำด้วยกุญแจสุ่มของเราเอง (Fernet) | ประมวลผลซ้ำได้โดยไม่พึ่ง Gmail · แต่ต้องดูแลกุญแจ ถ้าหายเปิดไม่ได้อีก |
| C | เก็บ PDF แล้วลบหลัง parse สำเร็จ | ระหว่างรอ parse ยังเสี่ยง · บั๊กที่เจอทีหลังก็ต้องดึง Gmail ใหม่อยู่ดี |

เลือก A เพราะง่ายที่สุด ไม่มีกุญแจให้ดูแล และของที่ไม่ได้เก็บก็หลุดไม่ได้ · ถ้าวันหลังต้องการทำงานโดยไม่พึ่ง Gmail ค่อยขยับไป B

### สิ่งที่อยู่บน GitHub กับสิ่งที่อยู่แค่ในเครื่อง

| บน GitHub (สาธารณะ) | แค่ในเครื่อง (git-ignored) |
|---|---|
| โค้ด, migration, test | `.env` (รหัส PDF, รหัส DB) |
| `.env.example` (ค่าปลอม) | `credentials.json`, `token.json` ของ Gmail |
| PDF **สังเคราะห์**ที่ `tests/pdf_factory.py` สร้างในหน่วยความจำตอนรัน test (รหัสปลอม ชื่อปลอม ตัวเลขแต่งขึ้น) · อีเมลสังเคราะห์ของโหมดเดโมอยู่ใน `tests/fixtures/demo/` (ข้อ 16) | อีเมล / PDF จริง (`samples/private/`) |
| เอกสารออกแบบนี้ (อธิบายรูปแบบเอกสาร ไม่มีค่าจริง) | ข้อมูลใน Postgres และไฟล์ dump |

### กันข้อมูลรั่ว (เรียงตามความสำคัญ)

1. **`token.json` อันตรายกว่า DB** · scope `gmail.readonly` อ่านได้ทุกอีเมลในกล่อง → เก็บนอก git · query กรองเฉพาะผู้ส่งของ Dime
2. **Postgres ฟังแค่ในเครื่อง** · `docker-compose.yml` bind `127.0.0.1` ไม่เปิดให้เครื่องอื่นใน Wi-Fi เดียวกันเข้าถึง · รหัส DB สุ่มยาว
3. **`.gitignore` ครอบไฟล์จริงทั้งหมด** (`.env`, token, `*.eml`, `*.pdf`, dump) ยกเว้น fixture สังเคราะห์ · สแกนด้วย gitleaks ก่อน push เพราะของที่เคย commit แล้วยังค้างใน history แม้ลบทีหลัง
4. **log และ `parse_error` เป็นรหัสเท่านั้น** · log แค่ `message_id` + สถานะ · ไม่พิมพ์เนื้อหาอีเมล ตัวเลขเงิน หรือข้อความจาก PDF (log ของ GitHub Actions เป็นสาธารณะ)
5. **ดิสก์เข้ารหัสด้วย BitLocker** · กันกรณีเครื่องหาย · ไม่ใช้การเข้ารหัสระดับคอลัมน์ (pgcrypto) เพราะเกินจำเป็นเมื่อไม่ได้เก็บ PDF แล้ว
6. *(เสริม)* role ใน DB ของ pipeline มีสิทธิ์แค่ตารางของตัวเอง

## 12. Validate

- parser เช็กแค่ "อ่านออกไหม" · validate เช็ก "ตัวเลขสมเหตุสมผลไหม" · ทำไมสำคัญ: parser ที่จับผิดคอลัมน์ยังได้ตัวเลขหน้าตาปกติ ถ้าไม่ตรวจความสัมพันธ์ของตัวเลขจะไม่มีใครรู้จนข้อมูลผิดไปถึง Polyfi
- `validate_confirmation(parsed) -> None` เป็น pure function · ผ่านคือไม่คืนอะไร · ไม่ผ่าน raise `ValidationError(reason, detail)`
- **เจอข้อผิดแรก → ล้มทั้งฉบับ** · ไม่บันทึกแค่แถวที่ผ่าน เพราะฉบับเดียวกันมาจาก layout เดียวกัน แถวหนึ่งผิดแปลว่าแถวอื่นก็น่าสงสัย
- `detail` บอกแค่ตำแหน่ง: `row=n field=x` / `summary field=x` / `field=tax_fx_rate` · ไม่มีค่าจริง

| กฎ | ตรวจอะไร | reason |
|---|---|---|
| V0 | type ∈ {BUY, SEL} (ประเภทที่เห็นในเอกสารจริงแล้ว) | `unverified_type` |
| V1 | order_id ไม่ซ้ำในฉบับ | `duplicate_order_in_document` |
| V2 | ช่วงค่า (ค่าที่ต้อง > 0 / ≥ 0) และ FX > 0 | `invalid_amount` |
| V3 | units × price ≈ gross_usd | `row_arithmetic_mismatch` |
| V4 | total ตาม type ทั้งฝั่ง USD และ THB · BUY: gross + fee − wht · SEL: gross − fee − wht | `row_arithmetic_mismatch` |
| V5 | gross_usd × FX ≈ gross_thb และ fee_usd × FX ≈ fee_thb | `fx_mismatch` |
| V6 | Σ total_thb ของแถว BUY ≈ Total Buy · Σ ของแถว SEL ≈ Total Sell | `summary_mismatch` |
| V7 | Total Fee (excl. VAT) − Discount ≈ Fee after discount | `summary_mismatch` |
| V8 | Fee after discount + VAT ≈ Σ fee_thb | `summary_mismatch` |
| V9 | Σ wht_thb ≈ Withholding Tax | `summary_mismatch` |

- ความสัมพันธ์ใน V4, V6 ยืนยันกับเอกสารจริงทั้ง BUY และ SEL แล้ว
- **ไม่เช็กวันที่** · วันที่ในตารางเป็น Settlement Date (T+1) ไม่ใช่วันที่ส่งคำสั่ง จึงไม่มีอะไรให้เทียบที่เชื่อถือได้

### tolerance คิดจากทศนิยมที่พิมพ์

- ค่าที่พิมพ์ในเอกสารถูกปัดมาแล้ว → ค่าจริงอยู่ห่างจากค่าที่เห็นได้ไม่เกินครึ่งหลักสุดท้าย (`half_step`: พิมพ์ 2 ทศนิยม → 0.005 · พิมพ์ 7 ทศนิยม → 0.00000005)
- บวก/ลบ: tolerance = ผลรวม `half_step` ของทุกค่าที่เกี่ยว
- คูณ a × b ≈ c: tolerance = |b|·h(a) + |a|·h(b) + h(c) (error propagation แบบประมาณ)
- เหตุผลที่ไม่ใช้ ±0.01 ตายตัว: พอคูณด้วย FX (~30+) ค่าที่คลาดแค่ในหลักที่ถูกปัดของ USD ทำให้ THB คลาดได้ราว 0.17 บาท · ±0.01 จะทำให้เอกสารจริงที่ถูกต้องล้ม ส่วนค่ากว้างตายตัวก็จะปล่อยของผิดในยอดเล็ก ๆ

## 13. Orchestrator: `process_email` และ `run_sweep`

- ทุกขั้นก่อนหน้า "รับของ → คืนของ" ไม่เรียกขั้นถัดไปเอง · orchestrator เป็นที่เดียวที่รู้ลำดับทั้งสาย → แต่ละขั้น test แยกได้ และเปลี่ยนลำดับได้ที่เดียว

### `process_email(conn, email, password) -> ProcessOutcome`

- ทำอีเมล 1 ฉบับ: `insert_raw_email` → `SELECT id, parse_status ... FOR UPDATE` → ไม่ใช่ `pending` = `SKIPPED` → decrypt → parse → validate → `load_transactions` → ตั้ง `parse_status`
- หา `id` ด้วย `SELECT ... FOR UPDATE` แทนการแก้ `insert_raw_email` ให้คืน id · `FOR UPDATE` ล็อกแถวไว้ กันสองรอบทำฉบับเดียวกันพร้อมกัน
- `DecryptError` / `ParseError` / `ValidationError` → `failed` + รหัส (แถว `raw_emails` ยังอยู่) · `failed` ไม่ถูกลองซ้ำอัตโนมัติ รอคนตรวจแล้วรีเซ็ตเป็น `pending`
- error จาก DB ไม่จับ ปล่อยออกไปให้ผู้เรียก
- **ไม่ commit / rollback เอง** · test จึงเรียกโค้ดเดียวกับของจริงแล้ว rollback ทิ้งได้ · ของจริงให้ `run_sweep` commit

### `run_sweep(conn, emails, password) -> SweepSummary`

- วนอีเมลทีละฉบับ: `process_email` → `commit()` ทันที · ผลทุกแบบ commit รวมถึง `failed` เพราะสถานะ + รหัสคือข้อมูลที่อยากเก็บ
- **1 DB transaction ต่ออีเมล**: ฉบับที่ 5 พัง ฉบับ 1–4 ที่ commit แล้วยังอยู่ · ไม่ใช่ commit ครั้งเดียวตอนจบ
- exception ที่ `process_email` ไม่จับ (เช่น DB ปฏิเสธข้อมูล) → `rollback()` ฉบับนั้น → นับ `errors` → ไปฉบับถัดไป · ต้อง rollback ก่อนทำต่อ เพราะใน psycopg 3 transaction ที่พังจะทำให้ทุกคำสั่งหลังจากนั้นพังจนกว่าจะ rollback
- `failed` ≠ `errors`: `failed` = stage ปฏิเสธ บันทึกลง DB พร้อมรหัส · `errors` = พังแบบไม่คาดคิด rollback แล้ว ไม่เหลือร่องรอยใน DB มีแค่ใน log กับตัวนับ
- จับ `Exception` ไม่ใช่ `BaseException` → Ctrl+C (`KeyboardInterrupt`) หยุดทั้งรอบ ไม่ถูกนับเป็น error แล้ววนต่อ
- connection ตาย / แหล่งอีเมลพัง → ปล่อยออกไป หยุดทั้งรอบ · วนต่อก็มีแต่ error · รันใหม่แล้วฉบับที่ commit ไปแล้วจะ `SKIPPED` และไปต่อจากที่ค้าง
- ไม่เปิดและไม่ปิด connection (คนเปิดเป็นคนปิด) · ไม่รู้ว่าอีเมลมาจากไหน รับ iterable ของ `RawEmail` อะไรก็ได้ → ใช้ตัวเดียวกันได้ทั้งโหมดเดโม (`.eml`) และ Gmail
- log แค่ `message_id` + ผลลัพธ์ หรือ `message_id` + **ชื่อ class** ของ exception · ไม่ log `str(e)` เพราะข้อความ error ของ DB อาจมีค่าจากเอกสาร · ไม่ตั้งค่า logging ใน `src/` (คำสั่งรันเป็นคนตั้ง)
- ระวัง: ถ้าเปิด DEBUG ให้ทุก logger, pdfminer (ใน pdfplumber) จะ log ข้อความในตัว PDF ออกมา → คำสั่งรันต้องใช้ INFO หรือเปิด DEBUG เฉพาะ logger ของ package นี้

## 14. Test และ CI

- **ข้อมูล test สังเคราะห์ทั้งหมด**: `tests/pdf_factory.py` (`make_dime_pdf`) สร้าง PDF หน้าตาแบบ Dime ในหน่วยความจำทุกครั้งที่รัน ล็อกด้วยรหัสปลอม ตัวเลขแต่งขึ้นแต่สัมพันธ์กันแบบเอกสารจริง (validate จึงตรวจได้จริง) · บางเคสจงใจทำตัวเลขผิดเพื่อดูว่า validate จับได้ · test ของ parse/validate ส่วนใหญ่ป้อนข้อความหรือ object ตรง ๆ ไม่ต้องสร้าง PDF
- การลองกับ PDF จริงทำบนเครื่องส่วนตัวเท่านั้น (พิมพ์แค่ OK / รหัส error) ไฟล์จริงไม่เข้า git
- **test ที่ใช้ DB ไม่ทิ้งข้อมูลค้าง**: test ของ `process_email` / `load_*` rollback ทิ้งตอนจบ · test ของ `run_sweep` commit จริง (เพราะต้องพิสูจน์ว่า commit) จึงใช้ `message_id` ขึ้นต้น `test-sweep-` และลบทิ้งทั้งก่อนและหลังทุกเคส
- บนเครื่องที่ไม่มี DB / ไม่มีตาราง test กลุ่มนี้ **skip** พร้อมเหตุผล ไม่ fail → คนที่ clone ไปรันได้ทันที
- **CI (GitHub Actions)**: ทุก push สร้างเครื่องใหม่ + Postgres 16 ชั่วคราว (service container) → รัน migration ทุกไฟล์ใน `migrations/` จาก DB ว่าง → `pytest -rs` · รันบน Python 3.11 และ 3.12
  - ได้ทดสอบ DB จริงบน CI ไม่ใช่แค่ unit test · และพิสูจน์ทุกรอบว่า migration สร้าง DB ได้จากศูนย์
  - `-rs` แสดงเคสที่ skip พร้อมเหตุผล · บน CI ไม่ควรมีเคส skip ถ้ามีแปลว่าต่อ DB ไม่ได้
  - user/รหัสของ DB บน CI เป็นค่าทิ้งขว้างที่อยู่แค่ใน container ของรอบนั้น ไม่ใช่ค่าใน `.env`
  - log ของ Actions เป็นสาธารณะ → อีกเหตุผลที่โค้ดไม่ log ค่าจากเอกสาร

## 15. คำถามที่ยังเปิด

- เกณฑ์เช็กซ้ำกับรายการที่กรอกเอง (symbol, ประเภท, จำนวน, วันที่) ต้องคลาดเคลื่อนได้แค่ไหน
- ยังไม่เคยเห็นตัวอย่าง REW / EXC / EXP, หลาย order ในฉบับเดียว และ Discount ≠ 0 (BUY และ SEL เห็นแล้ว) → รูปแบบแถวอาจต่างออกไป (เช่น ราคา 0 ของ REW) · ตอนนี้ V0 ปฏิเสธประเภทที่ยังไม่เคยเห็น
- ยังไม่มีคำสั่งรีเซ็ต `failed` → `pending` (ตอนนี้ต้อง UPDATE เอง และต้องล้าง `parse_error` ด้วย)

## 16. โหมดเดโม (`.eml` สังเคราะห์)

- จุดประสงค์: คนที่ clone repo รัน pipeline ได้ครบทุกขั้นโดยไม่ต้องมีบัญชี Gmail รหัส PDF จริง หรือเอกสารจริง · `python scripts/run_demo.py`
- **แหล่งอีเมลเสียบเปลี่ยนได้**: `eml_source.iter_eml_dir(folder)` อ่านไฟล์ `.eml` แล้วคืน `RawEmail` ทีละฉบับ (lazy) → ส่งเข้า `run_sweep` ตัวเดียวกับที่ Gmail จะใช้ · orchestrator และทุก stage ไม่รู้ว่าอีเมลมาจากไหน · ตาราง `raw_emails` จึงไม่มีคอลัมน์ `source`
- `read_eml`: `message_id` = header `Message-ID` ตัด `<>` (ไม่มี → `EmlError`) · `.eml` ไม่มี thread id ของ Gmail → ใช้ id แรกใน `References` ถ้าไม่มีใช้ `message_id` · ต้องมี PDF แนบ**พอดี 1 ไฟล์** ไม่งั้น `EmlError` (`no_pdf_attachment` / `multiple_pdf_attachments`)
  - `EmlError` ไม่ถูกจับใน `run_sweep` → หยุดทั้งรอบ ตามกติกาข้อ 13 ว่าแหล่งอีเมลพังให้หยุด · ข้อความ error มีแค่ชื่อไฟล์ ไม่มีเนื้อหา
- อีเมลเดโม 5 ฉบับใน `tests/fixtures/demo/` สร้างจาก `scripts/make_demo_emls.py` (ใช้ `make_dime_pdf` ของ `tests/pdf_factory.py`) · แต่ละฉบับพาไปคนละทาง:

| ไฟล์ | ผลที่ต้องได้ | พิสูจน์อะไร |
|---|---|---|
| `01-buy` | `parsed` | ทางปกติ BUY |
| `02-sell` | `parsed` | สูตร SEL (gross − fee − wht) + Total Sell |
| `03-wrong-password` | `failed` `wrong_password` | decrypt พัง → บันทึกสถานะ ไม่ข้ามเงียบ |
| `04-bad-arithmetic` | `failed` `row_arithmetic_mismatch row=1 field=total_thb` | validate จับตัวเลขไม่สัมพันธ์ |
| `05-duplicate-order` | `possible_duplicate` | order เดียวกับ `01-buy` มาจากอีเมลอื่น → ไม่ insert ไม่ลบ |

- รันซ้ำ → ทุกฉบับ `skipped` ตารางไม่เปลี่ยน (idempotent) · `--reset` ลบแถว `demo-%` แล้วเริ่มใหม่
- ไฟล์ `.eml` commit ไว้ใน repo (ไม่สร้างใหม่ทุกครั้ง) เพื่อให้เห็นว่า input ของเดโมหน้าตาเป็นอย่างไร · การเข้ารหัส PDF ใช้ salt สุ่ม สร้างใหม่ไบต์จึงเปลี่ยนแต่เนื้อหาเหมือนเดิม
- ข้อมูลปลอมทั้งหมด: โดเมน `example.invalid` (สงวนไว้ ส่งอีเมลจริงไม่ได้) · ชื่อลูกค้า/บัญชีปลอม · รหัส PDF ปลอมเดียวกับ test · header `X-Demo-Expected` บอกผลที่คาดไว้ในตัวไฟล์
- `run_demo.py` ต้องการแค่ `POSTGRES_*` ไม่ต้องใช้ `DIME_PDF_PASSWORD` · ตั้ง log INFO เฉพาะ logger ของ package (pdfminer ที่ DEBUG จะพิมพ์ข้อความใน PDF) · แสดงแค่ `message_id` สถานะ รหัส error และจำนวนรายการ ไม่แสดงตัวเลขเงิน
- test: `tests/test_demo.py` ตรวจ `read_eml` + ผลของแต่ละไฟล์ผ่าน decrypt → parse → validate (ไม่ใช้ DB) และรันทั้งชุดผ่าน `run_sweep` สองรอบ (ใช้ DB) · test กลุ่ม DB ลบแถว `demo-%` ก่อน/หลัง → รัน pytest แล้วผลเดโมที่รันเองไว้จะหายด้วย
- CI รันเดโมสองรอบหลัง `pytest` → พิสูจน์ทุก push ว่าตัวอย่างใน README ยังใช้ได้จริง

## 17. สิทธิ์ของ Polyfi (migration 003)

- **เป้าหมาย: Polyfi อ่าน `dime` ได้อย่างเดียว** ไม่ใช่แค่ "ให้อ่านได้" · ถ้าต่อ DB ด้วย `POSTGRES_USER` ตัวเดียวกับ pipeline ก็อ่านได้อยู่แล้ว แต่ user นั้นเป็นเจ้าของตาราง ทำได้ทุกอย่างรวม `UPDATE` / `DELETE` / `DROP` → ให้สิทธิ์เท่าที่งานต้องใช้ (least privilege)
- เหตุผล:
  - **กันบั๊ก**: โค้ดของ Polyfi ที่เผลอ `UPDATE` / `DELETE` ใส่ `dime.transactions` ถูก DB ปฏิเสธทันที · กติกา "`possible_duplicate` ห้ามลบเอง" จึงถูกบังคับจริง ไม่ได้พึ่งความระวังของโค้ด
  - **จำกัดความเสียหายถ้าโดนเจาะ**: Polyfi เป็นเว็บแอป เปิดรับคนภายนอกมากกว่า pipeline · ถ้ารหัส DB ของ Polyfi หลุด คนร้ายอ่านได้อย่างเดียว แก้หรือลบข้อมูลไม่ได้
  - **"schema คือสัญญา" ถูกบังคับด้วย DB**: pipeline เป็นฝ่ายเขียน Polyfi เป็นฝ่ายอ่าน
- **แยก role กลุ่มออกจาก user ที่ล็อกอิน**:

| role | ล็อกอิน | อยู่ที่ไหน | หน้าที่ |
|---|---|---|---|
| `polyfi_reader` | ไม่ได้ (`NOLOGIN`) | migration 003 | กลุ่มสิทธิ์: `USAGE` บน `dime` + `SELECT` ทุกตาราง |
| `polyfi_app` | ได้ | สร้างมือครั้งเดียว ตามขั้นตอนของ repo Polyfi | user ที่ Polyfi ใช้ต่อ DB · ได้สิทธิ์จาก `IN ROLE polyfi_reader` |

  - migration ไม่มีรหัสผ่านเลย จึง commit ขึ้น GitHub ได้ · รหัสของ `polyfi_app` อยู่ใน `.env` ของ Polyfi เท่านั้น
  - เปลี่ยนรหัสหรือเพิ่มผู้อ่านคนใหม่ (เช่น สคริปต์วิเคราะห์) = สร้าง user แล้ว `GRANT polyfi_reader TO ...` ไม่ต้องแก้สิทธิ์ของตาราง
  - ใน Postgres "user" กับ "role" คือ `ROLE` เหมือนกัน ต่างแค่ `LOGIN` / `NOLOGIN`
- **รันซ้ำได้**: `CREATE ROLE` ไม่มี `IF NOT EXISTS` → ห่อด้วย `DO` block เช็ก `pg_roles` ก่อน · `GRANT` ที่ซ้ำไม่ error อยู่แล้ว
- **ตารางในอนาคต**: `GRANT SELECT ON ALL TABLES` มีผลแค่ตารางที่มีอยู่ตอนรัน · `ALTER DEFAULT PRIVILEGES IN SCHEMA dime GRANT SELECT ON TABLES` ทำให้ตารางที่สร้างทีหลังได้สิทธิ์อ่านอัตโนมัติ
  - มีผลเฉพาะตารางที่ **role ที่รันคำสั่งนี้** สร้าง → ทุก migration ต้องรันด้วย `POSTGRES_USER` ตัวเดียวกัน
- ลำดับไฟล์สำคัญ: 003 ต้องรันหลัง 001/002 เพราะต้องมี schema และตารางก่อน · CI รัน `migrations/*.sql` เรียงตามชื่อไฟล์ จึงไม่ต้องแก้ CI
- ข้อมูลของ Polyfi เอง (รายการที่กรอกเอง, ค่าตั้งค่า) ให้อยู่ใน schema แยกที่ Polyfi เป็นเจ้าของ · `dime` อ่านอย่างเดียวตามเดิม
