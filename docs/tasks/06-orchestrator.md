# โจทย์ 6 — Orchestrator `process_email` (เจ้าของเขียนเอง)

ไฟล์ที่ต้องเขียน:
1. `src/dime_transaction_email_pipeline/pipeline.py` → `ProcessOutcome` และ `process_email`

นิยามของ "เสร็จ": เปิด Docker (migration 001 + 002 แล้ว) แล้ว `python -m pytest tests/test_process_email.py -v -rs` ผ่านครบ **16 เคส** **โดยไม่แก้ test** · ไม่มีเคสไหน skip · แล้วรันทั้งชุด `python -m pytest -v` ต้องยังผ่านหมดเหมือนเดิม

> test ใช้ stage จริงทุกขั้น: สร้าง PDF สังเคราะห์ที่เข้ารหัสด้วย `make_dime_pdf(password=...)` แล้วส่งผ่าน decrypt → parse → validate → load จริง ไม่มีการ mock ยกเว้นเคสเดียวที่จำลอง DB error ตอน load · ทุก test rollback ตอนจบ ไม่ทิ้งแถวไว้ใน DB

## Orchestrator อยู่ตรงไหน

ทุกฟังก์ชันก่อนหน้า "รับของ → คืนของ" และไม่เรียกขั้นถัดไปเอง · `process_email` เป็นคนเดียวที่รู้ลำดับทั้งสายและเป็นคนตั้ง `parse_status`

```
insert_raw_email → SELECT id,status → decrypt → parse → validate → load_transactions → UPDATE parse_status
                                       └──────── ไม่แตะ DB ────────┘
```

### Commit: `process_email` ไม่ commit (ตัดสิน 11 ธ.ค.)

- `process_email` เขียนลง DB ใน transaction ของผู้เรียก แต่ **ไม่ `commit()` และไม่ `rollback()`**
- ตอนใช้จริง ฟังก์ชันแม่ `run_sweep` (ยังไม่เขียน ทำตอนโหมด `.eml`/Gmail) วนอีเมลทีละฉบับ: `process_email` สำเร็จ → `commit()` · เจอ exception → `rollback()` แล้วไปฉบับถัดไป = **1 DB transaction ต่ออีเมล**
- ตอน test ไม่มีใคร commit แล้ว fixture rollback ทิ้ง · โค้ดที่ test ตรวจเป็นโค้ดเดียวกับที่รันจริงทุกบรรทัด
- อีเมลที่ `failed` ก็ต้อง commit ด้วย (เป็นหน้าที่ผู้เรียก) เพราะสถานะ `failed` + รหัสคือข้อมูลที่เราอยากเก็บ

## ลำดับในฟังก์ชัน

```python
class ProcessOutcome(str, Enum):
    PARSED = "parsed"
    FAILED = "failed"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    SKIPPED = "skipped"        # ไม่ใช่ pending แล้ว ไม่ทำอะไร

def process_email(conn, email: RawEmail, password: str) -> ProcessOutcome: ...
```

| ขั้น | ทำอะไร | ถ้าพัง |
|---|---|---|
| 1 | `insert_raw_email(conn, email)` (ไม่ใช้ค่าที่คืน) | — |
| 2 | `SELECT id, parse_status FROM dime.raw_emails WHERE message_id = %s FOR UPDATE` | — |
| 3 | `parse_status != 'pending'` → คืน `SKIPPED` ทันที **ไม่แตะแถวเลย** | — |
| 4 | `decrypt_pdf` → `parse_confirmation` → `validate_confirmation` | จับ `DecryptError` / `ParseError` / `ValidationError` → ตั้ง `failed` + รหัส → คืน `FAILED` |
| 5 | `load_transactions(conn, raw_email_id, parsed)` | error จาก DB **ปล่อยออกไป** ไม่ต้องจับ |
| 6 | ตั้งสถานะตามผล load | — |

ผล load → สถานะ: `INSERTED` และ `ALREADY_LOADED` → `parsed` (คืน `PARSED`) · `POSSIBLE_DUPLICATE` → `possible_duplicate` (คืน `POSSIBLE_DUPLICATE`)

> ทำไมไม่ใช้ค่าที่ `insert_raw_email` คืน: มันคืนแค่ True/False และไม่คืน id · แก้มันจะกระทบ `test_load_raw` · การ SELECT หลัง insert ได้ทั้ง id และสถานะ ใช้ได้ทั้งอีเมลใหม่และอีเมลที่เคยเข้ามา

> `FOR UPDATE` ล็อกแถวไว้จนกว่าผู้เรียก commit/rollback · ถ้ามีสองรอบรันพร้อมกันแล้วเจออีเมลเดียวกัน รอบที่สองจะรอ แล้วเห็นสถานะใหม่และข้ามไป · **test ไม่ได้ตรวจเรื่องนี้** (test รันทีละ connection) เป็นตัวกันไว้เฉย ๆ

## ตัดสินแล้ว (11 ธ.ค.)

| เรื่อง | ตัดสิน | เหตุผล |
|---|---|---|
| `parse_error` เก็บอะไร | `reason.value` ตามด้วย ` ` + `detail` ถ้ามี เช่น `missing_fx field=tax_fx_rate` · `row_arithmetic_mismatch row=2 field=total_usd` | รู้ว่าพังตรงไหนโดยไม่ต้องเปิดเอกสารจริง · detail ของ parse/validate เป็น `row=` / `field=` เท่านั้น ไม่มีค่าเงินหรือชื่อ |
| `parsed_at` | ตั้ง `now()` **ทุกครั้งที่ออกจาก `pending`** (parsed, failed, possible_duplicate) | รู้ว่าลองประมวลผลเมื่อไหร่แม้จะล้ม · ความหมายจริงคือ "เวลาที่ประมวลผลรอบล่าสุดจบ" ไม่ใช่เฉพาะตอนสำเร็จ |
| สถานะที่ไม่ใช่ `pending` | ข้าม (`SKIPPED`) ไม่ลองใหม่เอง | `failed` และ `possible_duplicate` ต้องมีคนตัดสิน ห้ามกลับมาประมวลผลเงียบ ๆ |

- **รีเซ็ต `failed` → `pending` ต้องล้างทั้ง `parse_error` และ `parsed_at` เป็น NULL** ไม่งั้นแถว pending จะมีเวลาเก่าค้าง (test เคส "reset" ทำแบบนี้) · ยังไม่มีฟังก์ชันรีเซ็ต ตอนนี้ทำด้วย SQL มือ
- เก็บ `parsed_at` ได้แค่รอบล่าสุด ถ้าอยากรู้ประวัติทุกครั้งที่ลองต้องมีตาราง log แยก (นอกขอบเขต)

## ข้อบังคับ

- SQL ส่งค่าเป็น parameter (`%s`) เท่านั้น
- ไม่ `commit()` · ไม่ `rollback()` · ไม่ print/log เนื้อหาอีเมล/PDF/ค่าเงิน/รหัสผ่าน
- `parse_error` เป็นรหัสเท่านั้น: ห้ามใส่ `str(e)` ทั้งก้อน ห้ามใส่รหัสผ่าน ห้ามใส่ค่าจากเอกสาร (test เช็ก)
- ถ้า stage ไหนปฏิเสธ แถวใน `raw_emails` **ต้องยังอยู่** เป็น `failed` (ห้ามลบ ห้าม rollback เอง) และ `dime.transactions` ต้องไม่มีแถวใหม่
- exception ที่ไม่ใช่ 3 ตัวนี้ (เช่น DB error) ห้ามจับ ปล่อยให้ผู้เรียก rollback

## Hint (เปิดอ่านเมื่อติด)

<details><summary>ฟังก์ชันช่วยตั้งสถานะ</summary>

ตั้งสถานะต้องทำหลายที่ (failed, parsed, possible_duplicate) → แยกเป็นฟังก์ชันเล็ก `_mark(conn, raw_email_id, status, error)` ที่ทำ `UPDATE dime.raw_emails SET parse_status = %s, parse_error = %s, parsed_at = now() WHERE id = %s` · สถานะที่ไม่ใช่ failed ส่ง `error=None`
</details>

<details><summary>ประกอบรหัส error</summary>

ทั้ง 3 error class มี `.reason` (Enum ที่เป็น str) กับ `.detail` เหมือนกัน → `except (DecryptError, ParseError, ValidationError) as e:` ก้อนเดียวได้ · ประกอบ `e.reason.value` กับ `e.detail` (ถ้า detail ว่างอย่าเติมช่องว่างท้าย — test เช็กรูปแบบ `^[a-z_]+( (row|field)=\S+)*$`)
</details>

<details><summary>ดึงค่าจากผล SELECT</summary>

`cur.fetchone()` คืน tuple `(id, parse_status)` → แกะได้ตรง ๆ `raw_email_id, status = cur.fetchone()` · ต้องมีแถวแน่ ๆ เพราะเพิ่ง insert หรือมีอยู่แล้ว
</details>

## Test มีอะไรบ้าง (16 เคส)

| กลุ่ม | เคส |
|---|---|
| ผ่านทั้งสาย | อีเมลถูกต้อง → PARSED, status `parsed`, error NULL, `parsed_at` มีค่า, แถวใน transactions ชี้กลับ raw_email_id · 2 orders → โหลดทั้งคู่ · PDF ไม่เข้ารหัสก็ผ่าน |
| stage ปฏิเสธ | รหัสผ่านผิด · ไม่ใช่ PDF · ไม่มี FX (parse) · แถวตัวเลขไม่ลงตัว (validate) → FAILED + รหัสถูก + แถว raw_emails ยังอยู่ + ไม่มีแถว transactions + error เป็นรหัสล้วน · ฉบับที่พังไม่บังฉบับถัดไป |
| อีเมลเดิมซ้ำ | parsed แล้วเรียกอีก → SKIPPED ไม่มีอะไรเปลี่ยน · failed แล้วเรียกใหม่ด้วยรหัสถูก → ยัง SKIPPED · รีเซ็ตเป็น pending → ประมวลผลใหม่ผ่าน |
| order ซ้ำคนละอีเมล | POSSIBLE_DUPLICATE · status `possible_duplicate` · ไม่ insert · แถวเดิมไม่ถูกแตะ |
| ขอบเขต transaction | ไม่ commit (อีก connection มองไม่เห็น ทั้งกรณีสำเร็จและ failed) · DB error ตอน load ทะลุออกมา และหลัง rollback ไม่เหลืออะไร |
| ความปลอดภัย | `parse_error` ไม่มีรหัสผ่าน / ค่าเงิน / ticker / order_id |

## Commit

- **commit test พร้อมโค้ด** ใน commit เดียวกัน (หรือ test ทีหลัง): test import `pipeline` ตั้งแต่ตอนเก็บรายการ ถ้ายังไม่มีไฟล์ CI จะแดงด้วย ImportError
- CI ยังไม่มี Postgres service → ชุดนี้ skip บน GitHub จนกว่าจะเพิ่ม service ใน `ci.yml`
- ขอเช็กความปลอดภัยก่อน commit ตามปกติ

## นอกขอบเขตโจทย์นี้

- `run_sweep` (วนอีเมล + commit/rollback ทีละฉบับ + log เฉพาะรหัส) → ทำตอนโหมด `.eml` / Gmail
- ฟังก์ชันรีเซ็ต `failed` → `pending` · เทียบ sha256 ตอนดึง Gmail ซ้ำ · สถานะ `source_missing`
- 1 อีเมลมี PDF หลายไฟล์ (`RawEmail` รับไฟล์เดียวอยู่)
