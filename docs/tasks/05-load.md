# โจทย์ 5 — Load รายการซื้อขาย + เช็กซ้ำ (เจ้าของเขียนเอง)

ไฟล์ที่ต้องเขียน:
1. `migrations/002_create_transactions.sql` → ตาราง `dime.transactions`
2. `src/dime_transaction_email_pipeline/load_transactions.py` → `LoadOutcome` และ `load_transactions`

นิยามของ "เสร็จ": เปิด Docker + รัน migration 002 แล้ว `python -m pytest tests/test_load_transactions.py tests/test_load_raw.py -v` ผ่านครบ **22 เคส (17 + 5)** **โดยไม่แก้ test** · ไม่มีเคสไหน skip

> test ใช้ `insert_raw_email` ของจริงสร้างแถวใน `raw_emails` แล้วสร้าง `ParsedConfirmation` ตรง ๆ จาก Decimal (ไม่ผ่าน PDF) · ข้อมูลสังเคราะห์ชุดเดียวกับ `test_validate.py` (ACME/WIDG, FX 33.0000) · ทุก test rollback ตอนจบ ไม่ทิ้งแถวไว้ใน DB

## Load อยู่ตรงไหน

```
insert_raw_email ─► decrypt ─► parse ─► validate ─► load_transactions ─► (orchestrator ตั้ง parse_status + commit)
                                                         │
                                       INSERTED / ALREADY_LOADED / POSSIBLE_DUPLICATE
```

- `load_transactions` **ไม่ commit** และ **ไม่แตะ `raw_emails.parse_status`** · มันแค่ใส่แถวแล้วบอกผลว่าเกิดอะไร · ตัวคุมลำดับ (`process_email`, โจทย์ 06) เป็นคนตั้งสถานะและ commit ครั้งเดียวต่ออีเมล
- ข้อมูลที่เข้ามาผ่าน validate แล้ว (type เป็น BUY/SEL · ตัวเลขสมเหตุสมผล · มี FX) แต่ตารางก็ยังต้องกันเองด้วย `CHECK` / `NOT NULL` เป็นด่านที่สอง เผื่อมีโค้ดอื่นเขียนลงตารางโดยไม่ผ่าน validate

## สิ่งที่ตัดสินแล้ว (11 ธ.ค.)

| เรื่อง | ตัดสิน | เหตุผล |
|---|---|---|
| คีย์กันซ้ำ | `source_ref` = `order_id` ตามที่พิมพ์ · `UNIQUE` | order 1 รายการควรเป็นแถวเดียวไม่ว่าจะมาจากอีเมลไหน · ชื่อคอลัมน์เป็นกลาง เผื่อ Polyfi รวมข้อมูลจากหลายแหล่ง |
| FX | `tax_fx_rate` + `tax_fx_date` เป็นคอลัมน์ **ทุกแถว** | Polyfi อ่านแถวเดียวก็รู้ว่าค่า THB คำนวณจากอัตราไหน ไม่ต้อง join · ซ้ำกันในฉบับเดียวกันได้ ยอมรับ |
| กล่องสรุปหน้า 2 | **ไม่เก็บ** | ใช้แค่ตรวจตอน validate · ค่าในกล่องคำนวณจากแถวได้อีก |

> **สมมติฐาน (ยังไม่ยืนยัน):** `order_id` ของ Dime ไม่ซ้ำข้ามเอกสาร · เห็นมาแค่ 2 ฉบับ (BUY 1 ฉบับ + SEL 1 ฉบับ) ถ้าวันหนึ่งพบว่าเลขซ้ำได้ ต้องเปลี่ยน `source_ref` เป็นค่าผสม เช่น order_id + settlement_date

## ส่วนที่ 1 — `002_create_transactions.sql`

เขียนแบบเดียวกับ 001: `BEGIN; ... COMMIT;` · `CREATE TABLE IF NOT EXISTS` · ชื่อเต็ม `dime.transactions`

| คอลัมน์ | ชนิด / ข้อบังคับ |
|---|---|
| `id` | surrogate key แบบเดียวกับ `raw_emails` |
| `raw_email_id` | `NOT NULL` · foreign key → `dime.raw_emails(id)` |
| `source_ref` | `TEXT NOT NULL UNIQUE` (= order_id) |
| `settlement_date` | `DATE NOT NULL` |
| `transaction_type` | `TEXT NOT NULL` · `CHECK` ให้เป็น BUY หรือ SEL เท่านั้น (เหมือน `VERIFIED_TYPES`) |
| `symbol`, `exchange` | `TEXT NOT NULL` |
| `currency` | `TEXT NOT NULL` · `CHECK` = USD (parser รับแค่ USD) |
| `units`, `unit_price`, `gross_usd`, `total_usd`, `gross_thb`, `total_thb` | `NUMERIC NOT NULL` · `CHECK > 0` |
| `fee_usd`, `wht_usd`, `fee_thb`, `wht_thb` | `NUMERIC NOT NULL` · `CHECK >= 0` |
| `tax_fx_rate` | `NUMERIC NOT NULL` · `CHECK > 0` |
| `tax_fx_date` | `DATE NOT NULL` |
| `loaded_at` | `TIMESTAMPTZ NOT NULL` · มีค่า default เป็นเวลาตอน insert |

- ทุกช่องที่เป็นตัวเลข: **ห้าม `REAL` / `DOUBLE PRECISION` / `MONEY`** (test เช็ก)
- ระวัง `NUMERIC(p, s)`: ถ้า s เล็กไป Postgres **ปัดเศษเงียบ ๆ** ตอน insert (`NUMERIC(20,2)` รับ 12.3456 แล้วเก็บเป็น 12.35) · test ใส่ราคา 4 ทศนิยมกับ units 7 ทศนิยม · คิดเองว่าจะใช้ `NUMERIC` เปล่า หรือกำหนด scale เท่าไหร่ แล้วเขียนเหตุผลไว้
- แนะนำ (ไม่มี test): index บน `raw_email_id` เพราะ Postgres ไม่สร้างให้เองสำหรับ foreign key · ใช้ตอนถาม "อีเมลนี้มีรายการอะไรบ้าง"

รัน migration (PowerShell ที่โฟลเดอร์ repo):

```powershell
Get-Content migrations\002_create_transactions.sql | docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1'
```

แก้ DDL แล้วอยากรันใหม่: `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP TABLE dime.transactions"'` แล้วรัน migration อีกรอบ (ตอนนี้ยังไม่มีข้อมูลจริงในตาราง ลบได้)

## ส่วนที่ 2 — `load_transactions.py`

```python
class LoadOutcome(str, Enum):
    INSERTED = "inserted"
    ALREADY_LOADED = "already_loaded"
    POSSIBLE_DUPLICATE = "possible_duplicate"   # ตรงกับค่าใน parse_status

def load_transactions(conn, raw_email_id: int, parsed: ParsedConfirmation) -> LoadOutcome: ...
```

### เช็กซ้ำ: ดูว่า order_id ในฉบับนี้มีในตารางแล้วหรือยัง และเป็นของอีเมลไหน

| สถานการณ์ | ทำอะไร | คืน |
|---|---|---|
| ไม่มีสักแถว | insert ทุกแถว | `INSERTED` |
| มีครบทุกแถว และทุกแถวเป็นของ `raw_email_id` นี้ (= รันซ้ำ) | ไม่ insert | `ALREADY_LOADED` |
| มีบางแถวและเป็นของ `raw_email_id` นี้ ที่เหลือยังไม่มี | insert เฉพาะที่ยังไม่มี | `INSERTED` |
| **มีแถวไหนก็ได้เป็นของ `raw_email_id` อื่น** | **ไม่ insert อะไรเลยจากฉบับนี้** | `POSSIBLE_DUPLICATE` |

- กรณีที่ 3 ไม่น่าเกิดถ้า 1 อีเมล = 1 DB transaction แต่ผลยังต้องถูก (test มี)
- กรณีที่ 4 ไม่ insert ทั้งฉบับ เพราะเจ้าของต้องตัดสินทีละ**ฉบับ**ว่าซ้ำจริงไหม (เช่น Dime ส่งอีเมลยืนยันฉบับเดิมซ้ำ) ถ้าใส่ไปครึ่งฉบับ ตอนยืนยันจะต้องไล่ดูว่าแถวไหนเข้าไปแล้วบ้าง
- **ห้ามลบหรือแก้แถวเดิม** ที่ชน (กติกาเดิม: `possible_duplicate` ห้ามลบเอง)

### ข้อบังคับ

- SQL ส่งค่าเป็น parameter (`%s`) เท่านั้น
- `INSERT ... ON CONFLICT (source_ref) DO NOTHING` เป็นตาข่ายกันซ้ำชั้นสุดท้าย แม้จะเช็กก่อน insert แล้วก็ตาม
- ไม่ `commit()` · ไม่ `rollback()` · ไม่ print/log ค่าเงิน · ไม่แตะตาราง `raw_emails`
- ถ้า DB ปฏิเสธ (FK, CHECK, NOT NULL) **ปล่อย exception ออกไป** ไม่ต้องจับ · orchestrator จะ rollback แล้วตั้ง `failed`

### Hint (เปิดอ่านเมื่อติด)

<details><summary>ลำดับในฟังก์ชัน</summary>

1. รวม order_id ทุกตัวในฉบับเป็น list
2. `SELECT` หาแถวที่มี `source_ref` อยู่ใน list นั้น เอา `source_ref` กับ `raw_email_id` ออกมา · psycopg แปลง list ของ Python เป็น array ของ Postgres ให้เอง → `WHERE source_ref = ANY(%s)` แล้วส่ง `(list,)`
3. ถ้ามีแถวไหนที่ `raw_email_id` ไม่ใช่ของเรา → คืน `POSSIBLE_DUPLICATE` ทันที (ยังไม่ได้ insert อะไร)
4. วน insert ทีละแถว (`ON CONFLICT ... DO NOTHING RETURNING id`) แล้วนับว่าได้ id กลับมากี่แถว เหมือนที่ทำใน `insert_raw_email`
5. นับได้ > 0 → `INSERTED` · = 0 → `ALREADY_LOADED`
</details>

<details><summary>FX มาจากไหน</summary>

`parsed.tax_fx_rate` / `parsed.tax_fx_date` อยู่ระดับเอกสาร ไม่ใช่ใน `ParsedTrade` → ใส่ค่าเดียวกันลงทุกแถว · ถ้าเป็น `None` ไม่ต้องเช็กเอง ส่งไปตรง ๆ ให้ `NOT NULL` ของตารางล้ม (test คาดว่าได้ `NotNullViolation`)
</details>

## Test มีอะไรบ้าง (17 เคส)

| กลุ่ม | เคส |
|---|---|
| ฉบับใหม่ | insert ครบ + คืน INSERTED · `source_ref` = order_id และชี้กลับ `raw_email_id` · ค่าทุกช่องตรงกับที่ parse (ได้ Decimal กลับมา) · ทศนิยมยาวไม่หาย · FX อยู่ทุกแถว · `loaded_at` มีค่า |
| รันซ้ำ | คืน ALREADY_LOADED ไม่เพิ่มแถว · ขาดบางแถว → เติมเฉพาะที่ขาด |
| ซ้ำกับอีเมลอื่น | คืน POSSIBLE_DUPLICATE แถวเดิมไม่ถูกแตะ · ฉบับที่มีแถวใหม่ปนอยู่ก็ไม่ insert อะไร |
| ไม่ใช่หน้าที่ของ load | `parse_status` ยังเป็น `pending` · ไม่ commit (อีก connection มองไม่เห็นแถว) |
| ตารางกันเอง | `raw_email_id` ที่ไม่มีจริง → ForeignKeyViolation · type REW → CheckViolation · units 0 → CheckViolation · ไม่มี FX → NotNullViolation · ไม่มีคอลัมน์ float |

## Commit

- **commit test พร้อมโค้ด** ใน commit เดียวกัน หรือ commit test ทีหลัง: test import `load_transactions` ตั้งแต่ตอนเก็บรายการ test ถ้ายังไม่มีไฟล์ CI จะแดงด้วย ImportError (ไม่ใช่ skip)
- CI ยังไม่มี Postgres service → test ชุดนี้ skip บน GitHub จนกว่าจะเพิ่ม service ใน `ci.yml` (งานถัดไป)
- ขอเช็กความปลอดภัยก่อน commit ตามปกติ

## นอกขอบเขตโจทย์นี้

- ตั้ง `parse_status` / `parsed_at` / commit → โจทย์ 06 (orchestrator)
- สิทธิ์ของ Polyfi (`GRANT USAGE ... SELECT`) → ทำตอนมี role ของ Polyfi จริง
- เช็กซ้ำกับรายการที่กรอกเองใน Polyfi → ฝั่ง Polyfi
