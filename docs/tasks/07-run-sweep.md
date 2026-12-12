# โจทย์ 7 — `run_sweep` (เจ้าของเขียนเอง)

ไฟล์ที่ต้องเขียน:
1. `src/dime_transaction_email_pipeline/pipeline.py` → เพิ่ม `SweepSummary` (ให้ไว้ข้างล่าง) และ `run_sweep` ต่อท้ายไฟล์เดิม

นิยามของ "เสร็จ": เปิด Docker (migration 001 + 002 แล้ว) แล้ว `python -m pytest tests/test_run_sweep.py -v -rs` ผ่านครบ **10 เคส** **โดยไม่แก้ test** · ไม่มีเคสไหน skip · แล้วรันทั้งชุด `python -m pytest -v` ต้องยังผ่านหมดเหมือนเดิม

> ต่างจากโจทย์ 06: `run_sweep` **commit จริง** → test rollback ทิ้งไม่ได้ · ทุกแถวที่ test สร้างใช้ `message_id` ขึ้นต้น `test-sweep-` และ order id `3000xx` แล้ว fixture ลบทิ้งทั้งก่อนและหลังทุกเคส · ถ้า test ค้างกลางทาง (เช่นกด Ctrl+C) รอบถัดไปจะลบให้เอง

## `run_sweep` อยู่ตรงไหน

```
iter_eml_emails / iter_gmail_emails ──RawEmail──▶ run_sweep ──▶ process_email ──▶ DB
            (Extract — ทีหลัง)                  (วน + commit/rollback)  (ทีละฉบับ)
```

- `run_sweep` **ไม่รู้** ว่าอีเมลมาจากไหน รับ iterable ของ `RawEmail` อะไรก็ได้ (list, generator) · คนที่ต่อแหล่งอีเมลกับ `run_sweep` คือชั้นนอกสุด (คำสั่งรัน) ซึ่งเป็นงานถัดไป
- `run_sweep` **ไม่เปิดและไม่ปิด connection** รับ `conn` ที่เปิดแล้วมาใช้ คนเปิดเป็นคนปิด
- นี่คือคนที่โจทย์ 06 พูดถึงว่า "ผู้เรียก commit/rollback" → **1 DB transaction ต่ออีเมล**

## ให้ไว้แล้ว (คัดลอกไปใส่ได้เลย)

```python
@dataclass
class SweepSummary:
    parsed: int = 0
    failed: int = 0
    possible_duplicate: int = 0
    skipped: int = 0
    errors: int = 0        # exception ที่ process_email ไม่จับ → rollback แล้ว ไม่เหลืออะไรใน DB


def run_sweep(conn, emails: Iterable[RawEmail], password: str) -> SweepSummary: ...
```

- `failed` ≠ `errors`: `failed` = stage ปฏิเสธ ถูกบันทึกลง DB แล้วพร้อมรหัส · `errors` = พังแบบไม่คาดคิด (เช่น DB error) ถูก rollback **ไม่เหลือร่องรอยใน DB** มีแค่ใน log กับตัวเลขนี้
- ต้อง import เพิ่ม: `logging`, `Iterable` (จาก `collections.abc`), `dataclass`

## ลำดับในฟังก์ชัน (ต่ออีเมล 1 ฉบับ)

| ขั้น | ทำอะไร |
|---|---|
| 1 | เรียก `process_email(conn, email, password)` |
| 2 | ได้ผลกลับมา (ทุกค่า **รวม `FAILED`**) → `conn.commit()` → นับ → log |
| 3 | เจอ exception → `conn.rollback()` → นับ `errors` → log → ไปฉบับถัดไป |

ทำครบทุกฉบับแล้วคืน `SweepSummary`

## ตัดสินแล้ว (12 ธ.ค.)

| เรื่อง | ตัดสิน | เหตุผล |
|---|---|---|
| `FAILED` commit ไหม | **commit** | สถานะ `failed` + รหัสคือข้อมูลที่อยากเก็บ (ตัดสินไว้ในโจทย์ 06) |
| จับ exception แบบไหน | `except Exception` **ไม่ใช่** `BaseException` | Ctrl+C (`KeyboardInterrupt`) ต้องหยุดทั้งรอบ ไม่ใช่ถูกนับเป็น error แล้ววนต่อ |
| connection ตายกลางทาง | ปล่อย exception ออกไป หยุดทั้งรอบ | วนต่อก็มีแต่ error ทุกฉบับ · ฉบับที่ commit แล้วยังอยู่ รันใหม่ก็ SKIPPED แล้วไปต่อจากที่ค้าง |
| แหล่งอีเมลพังระหว่างวน | ปล่อยออกไป (ไม่จับ) | error นี้เกิดที่บรรทัด `for` ซึ่งอยู่นอก `try` อยู่แล้ว · เหตุผลเดียวกับข้อบน |
| log อะไร | `message_id` + ผลลัพธ์ / `message_id` + **ชื่อ class** ของ exception | หาได้ว่าฉบับไหนพังโดยไม่ต้องเปิดเอกสาร · `message_id` ของ Gmail เป็นรหัสสุ่ม ไม่ใช่ข้อมูลส่วนตัว |

## ข้อบังคับ

- commit **หลังแต่ละฉบับ** ไม่ใช่ครั้งเดียวตอนจบ (test เช็กว่าตอนขอฉบับที่ 2 ฉบับที่ 1 ต้อง commit แล้ว)
- ห้าม log `str(e)` หรือ `repr(e)` · ห้าม log รหัสผ่าน · ห้าม log ค่าอะไรจากเอกสาร · ใช้ `logging.getLogger(__name__)` ไม่ใช้ `print`
- ห้ามตั้งค่า logging (`basicConfig`) ใน `src/` · ห้ามปิด `conn`
- ห้ามกลืน error ของ `rollback()` (ห้ามครอบด้วย `try/except: pass`)

> ⚠️ เจอระหว่างทำโจทย์: ถ้าเปิด log ระดับ DEBUG ให้ทุก logger, **pdfminer (ที่อยู่ใน pdfplumber) จะ log ข้อความในตัว PDF ออกมาด้วย** · ตอนเขียนคำสั่งรัน (งานถัดไป) ให้ตั้งระดับ INFO หรือเปิด DEBUG เฉพาะ logger ของเราเท่านั้น

## Hint (เปิดอ่านเมื่อติด)

<details><summary>ทำไมต้อง rollback ก่อนไปฉบับถัดไป</summary>

ใน psycopg 3 พอคำสั่ง SQL พังครั้งหนึ่ง transaction จะค้างอยู่ในสถานะ error และทุกคำสั่งหลังจากนั้นจะพังด้วย `InFailedSqlTransaction` จนกว่าจะ `rollback()` · ถ้าลืม ฉบับเดียวที่พังจะลากทุกฉบับหลังจากนั้นพังไปด้วย
</details>

<details><summary>นับผลลัพธ์โดยไม่ต้องเขียน if 4 ชั้น</summary>

ค่าของ `ProcessOutcome` (`"parsed"`, `"failed"`, ...) ตรงกับชื่อช่องใน `SweepSummary` พอดี → `getattr(summary, outcome.value)` อ่านค่า · `setattr(...)` เขียนค่ากลับ
</details>

<details><summary>connection ตาย — ต้องเขียนอะไรเพิ่มไหม</summary>

ไม่ต้อง · ถ้า connection ปิดไปแล้ว ตัว `conn.rollback()` เองจะ raise `OperationalError` ออกมา และเพราะมันอยู่ใน `except` แล้ว exception นั้นจะทะลุออกจาก `run_sweep` เอง · ขอแค่อย่ากลืนมัน (ข้อบังคับข้อสุดท้าย)
</details>

<details><summary>วาง commit / นับ / log ไว้ใน try หรือนอก try</summary>

ใน `try` ใส่แค่สิ่งที่อยากให้ rollback ถ้าพัง: `process_email` + `commit()` · การนับและ log ไว้หลัง try (หรือใน `else:`) ได้ ไม่งั้นถ้า log พัง (แทบไม่เกิด) จะโดนนับซ้ำเป็น error ทั้งที่ commit ไปแล้ว
</details>

## Test มีอะไรบ้าง (10 เคส)

| กลุ่ม | เคส |
|---|---|
| นับ | ไม่มีอีเมล → summary ว่าง · ชุดปนกัน (ผ่าน / ไม่ใช่ PDF / order ซ้ำ / ผ่าน) → `parsed=2 failed=1 possible_duplicate=1` และ connection ยังไม่ถูกปิด |
| commit ต่อฉบับ | อีก connection เห็นทุกผลรวม `failed` + รหัส · ฉบับที่ 1 commit แล้วก่อนขอฉบับที่ 2 · รันชุดเดิมซ้ำ → `skipped=4` ไม่มีอะไรเปลี่ยน |
| error ฉบับเดียว | DB error ตอน load ฉบับกลาง → ฉบับนั้นไม่เหลือแม้แต่ใน `raw_emails` · ฉบับก่อน/หลังผ่านปกติ · `errors=1` |
| log | บรรทัด ERROR มี `message_id` + `CheckViolation` · log ของเราไม่มีรหัสผ่าน / ข้อความใน exception / ticker / order id / ยอดเงิน |
| ต้องหยุดทั้งรอบ | connection ตาย → `OperationalError` ทะลุออก ไม่ลองฉบับถัดไป · Ctrl+C ทะลุออก · แหล่งอีเมลพัง → ทะลุออก แต่ฉบับที่ commit แล้วยังอยู่ |

## Commit

- **commit test พร้อมโค้ด** (test import `SweepSummary`, `run_sweep` ตั้งแต่ตอนเก็บรายการ ถ้ายังไม่มี CI จะแดงด้วย ImportError)
- CI ยังไม่มี Postgres service → ชุดนี้ skip บน GitHub จนกว่าจะเพิ่ม service ใน `ci.yml`
- ขอเช็กความปลอดภัยก่อน commit ตามปกติ

## นอกขอบเขตโจทย์นี้

- `iter_eml_emails` + `.eml` สังเคราะห์ + คำสั่งรัน (`python -m ...`) ที่เปิด connection จาก `load_settings()` → โหมดเดโม งานถัดไป
- `iter_gmail_emails` (Gmail API) · ตรรกะ incremental
- exit code ≠ 0 เมื่อ `errors > 0` (ทำในคำสั่งรัน) · แจ้งเตือน · scheduler
