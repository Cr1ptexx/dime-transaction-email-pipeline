# โจทย์ 4 — Validate ข้อมูลก่อนโหลด (เจ้าของเขียนเอง)

ไฟล์ที่ต้องเขียน: `src/dime_transaction_email_pipeline/validate.py` → `half_step` และ `validate_confirmation`
นิยามของ "เสร็จ": `python -m pytest tests/test_validate.py -v` ผ่านครบ 42 เคส **โดยไม่แก้ test** + ลองกับ PDF จริงบนเครื่อง (decrypt → parse → validate) แล้วไม่ล้ม

> test สร้าง `ParsedConfirmation` ตรง ๆ จาก Decimal ไม่ผ่าน PDF → รันเร็ว และไม่ต้องรอ parser · ข้อมูลทุกตัวเป็นค่าสังเคราะห์ (ACME/WIDG, FX 33.0000)

## Validate อยู่ตรงไหน

```
parse_confirmation ──► validate_confirmation ──► load (+ เช็กซ้ำ) ──► commit
      │ ParseError             │ ValidationError
      └────────────┬───────────┘
                   ▼
     rollback → parse_status = failed + รหัส
```

- **parser** เช็กว่า "อ่านค่าออกไหม" (แปลงเป็น Decimal ได้ไหม type รู้จักไหม) · **validate** เช็กว่า "ค่าที่อ่านได้สมเหตุสมผลกันไหม"
- validate เป็น **pure function**: ไม่แตะ DB ไม่ print ไม่แก้ input · ผ่าน → คืน `None` · ไม่ผ่าน → raise `ValidationError` ตัวแรกที่เจอ ล้มทั้งฉบับ
- การเช็กซ้ำกับข้อมูลใน DB (`possible_duplicate`) **ไม่อยู่ในโจทย์นี้** อยู่ในขั้น load เพราะต้องใช้ DB

## แนวคิด tolerance: ตัวเลขที่พิมพ์ถูกปัดมาแล้ว

`150.00` ที่เห็นอาจมาจาก 149.995–150.005 จริง ๆ → ค่าคลาดได้ **ครึ่งหนึ่งของหลักสุดท้ายที่พิมพ์** เรียกว่า `h(x)` (`half_step`)

| ค่าที่พิมพ์ | h(x) |
|---|---|
| `150.00` | 0.005 |
| `1.5000000` | 0.00000005 |
| `33.0000` | 0.00005 |

พอเอาค่าที่ปัดแล้วมาคำนวณต่อ ความคลาดก็สะสม จึงไม่ใช้ 0.01 ตายตัว แต่คำนวณจากกฎ 2 ข้อ:
- **บวก/ลบ**: `tol = h ของทุกค่าที่เกี่ยวข้องรวมกัน`
- **คูณ** `a × b ≈ c`: `tol = |b|·h(a) + |a|·h(b) + h(c)`

ผ่านเมื่อ `|ค่าที่คำนวณ − ค่าที่พิมพ์| ≤ tol` (เท่ากับขอบพอดีถือว่าผ่าน)

> ตัวอย่าง: gross 150.00 USD × FX 33.0000 → tol = 33 × 0.005 + 150 × 0.00005 + 0.005 ≈ **0.18 บาท** ถ้าใช้ 0.01 ตายตัว เอกสารจริงที่ถูกต้องจะล้ม

## กฎ (ลำดับที่ต้องเช็ก)

1. ทั้งฉบับ: V0 → V1 · 2. ทีละแถวตามลำดับเอกสาร: V2 → V3 → V4 → V5 · 3. สรุปหน้า 2: V6 → V7 → V8 → V9
(`tax_fx_rate` ≤ 0 เช็กก่อนวนแถว)

| # | เช็ก | ไม่ผ่าน → reason | detail |
|---|---|---|---|
| V0 | `transaction_type` อยู่ใน `VERIFIED_TYPES` (BUY, SEL) | `UNVERIFIED_TYPE` | `row=n field=transaction_type` |
| V1 | `order_id` ไม่ซ้ำในฉบับ | `DUPLICATE_ORDER_IN_DOCUMENT` | `row=<แถวที่ซ้ำ (ตัวที่ 2)> field=order_id` |
| V2 | units, unit_price, gross_*, total_* > 0 · fee_*, wht_* ≥ 0 · `tax_fx_rate` > 0 (ถ้ามี) | `INVALID_AMOUNT` | `row=n field=<ช่อง>` / `field=tax_fx_rate` |
| V3 | units × unit_price ≈ gross_usd | `ROW_ARITHMETIC_MISMATCH` | `row=n field=gross_usd` |
| V4 | BUY: gross + fee − wht ≈ total · **SEL: gross − fee − wht ≈ total** (เช็ก USD ก่อน THB) | `ROW_ARITHMETIC_MISMATCH` | `row=n field=total_usd` / `total_thb` |
| V5 | ถ้ามี FX: gross_usd × rate ≈ gross_thb แล้ว fee_usd × rate ≈ fee_thb · ไม่มี FX → ข้าม (parser ล้มด้วย `MISSING_FX` ไปก่อนแล้ว การข้ามตรงนี้กันแค่กรณีเรียกฟังก์ชันตรง ๆ ด้วย `None`) | `FX_MISMATCH` | `row=n field=gross_thb` / `fee_thb` |
| V6 | Σ total_thb ของแถว BUY ≈ `total_buy` แล้ว Σ total_thb ของแถว SEL ≈ `total_sell` (ไม่มีแถวประเภทนั้น → ต้องเป็น 0) | `SUMMARY_MISMATCH` | `summary field=total_buy` / `total_sell` |
| V7 | total_fee_ex_vat − discount ≈ fee_after_discount | `SUMMARY_MISMATCH` | `summary field=fee_after_discount` |
| V8 | fee_after_discount + vat ≈ Σ fee_thb | `SUMMARY_MISMATCH` | `summary field=vat` |
| V9 | Σ wht_thb ≈ `wht` | `SUMMARY_MISMATCH` | `summary field=wht` |

ทุกข้อที่เป็น ≈ ใช้ tolerance ตามกฎบวก/ลบ หรือคูณด้านบน

## ที่มาของกฎ (ยืนยันกับเอกสารจริงแค่ไหน)

- **SEL ใช้ gross − fee** ยืนยันกับเอกสาร SEL จริง 9 ธ.ค. · BUY ใช้ gross + fee จากเอกสาร BUY
- **Total Sell = ยอดสุทธิ (total_thb)** ไม่ใช่ gross · ยืนยันกับ SEL จริง · **Total Buy = ยอดสุทธิเหมือนกัน** · ยืนยันกับ BUY จริง 11 ธ.ค.
- **V8 คลาดได้ 0.01** เพราะ Dime ปัดเศษ fee ก่อน VAT และ VAT แยกกัน (ยังไม่รู้ว่าปัดแบบไหน ปัดปกติหรือปัดขึ้น) · tolerance ตามกฎครอบไว้แล้ว
- **ไม่เช็กวันที่** เพราะคอลัมน์นั้นเป็น Settlement Date (T+1) อยู่ในอนาคตได้ตามปกติ
- **ยังไม่ยืนยัน**: หลาย order ในฉบับเดียว · Discount ≠ 0 · REW/EXC/EXP · BUY ที่มี wht ≠ 0
- ถ้าเจอเอกสารจริงที่ถูกต้องแต่ล้ม → **อย่าขยาย tolerance มั่ว ๆ** กลับมาดูว่าสมมติฐานข้อไหนผิด แล้วบันทึกใน design-concept

## กติกา
- ใช้ `Decimal` ทั้งหมด ห้ามแปลงเป็น `float`
- `detail` บอกแค่ตำแหน่ง/ชื่อช่อง **ห้ามมีค่าจริง** เพราะไปลง `parse_error` และ log
- ไม่ print / log · ไม่แก้ `parsed` (dataclass เป็น frozen อยู่แล้ว)
- เจอข้อผิดแรก raise เลย ไม่ต้องรวบรวมทุกข้อ

## Hint (ลองเองก่อนค่อยเปิด)
<details><summary>1. half_step</summary>

`Decimal("150.00").as_tuple().exponent` ได้ `-2` (ทศนิยม 2 ตำแหน่ง) · `Decimal(1).scaleb(-2)` ได้ `0.01` · แล้วหาร 2
ระวัง: `Decimal("150")` กับ `Decimal("150.00")` มีค่าเท่ากันแต่ exponent ไม่เท่ากัน → h ไม่เท่ากัน (เพราะ parser เก็บตามที่พิมพ์ อันนี้คือสิ่งที่ต้องการ)
</details>
<details><summary>2. ไม่อยากเขียน if/raise ซ้ำ 20 รอบ</summary>

เขียน helper เล็ก ๆ เช่น `_require(ok: bool, reason, detail)` ที่ raise เมื่อ `ok` เป็น False · หรือ `_close(computed, printed, tol) -> bool`
</details>
<details><summary>3. V4 ทั้ง BUY และ SEL ในบรรทัดเดียว</summary>

ต่างกันแค่เครื่องหมายหน้า fee → `sign = 1 if BUY else -1` แล้ว `gross + sign * fee - wht` · ทำทั้ง `_usd` และ `_thb` ด้วยการวนชื่อช่อง + `getattr(t, f"gross_{ccy}")`
</details>
<details><summary>4. ผลรวมของ list Decimal</summary>

`sum(values)` เริ่มจาก `0` (int) ใช้ได้ แต่ถ้า list ว่างจะได้ `0` ไม่ใช่ `Decimal` · `sum(values, Decimal(0))` ชัดกว่า · tolerance ของผลรวม n แถว = h(ค่าสรุป) + h ของแต่ละแถวรวมกัน
</details>
<details><summary>5. ลำดับสำคัญ</summary>

test บางเคสแก้ค่าช่องเดียวแล้วคาดหวัง error ตัวที่เจอก่อน เช่น `units = 0` ต้องได้ `INVALID_AMOUNT` ไม่ใช่ `ROW_ARITHMETIC_MISMATCH` → เช็ก V2 ของแถวนั้นให้ครบก่อนเริ่ม V3
</details>

## คำถามไว้ตอบตอนสัมภาษณ์
- ทำไมแยก validate ออกจาก parser
- ทำไม tolerance ไม่ใช้ 0.01 ตายตัว คิดมาจากอะไร
- ทำไม validate ก่อนโหลด ทั้งที่ ELT ทั่วไปโหลดก่อนแล้วค่อยเช็ก (dbt tests)
- ทำไมเจอ REW/EXC/EXP ถึงให้ล้ม แทนที่จะข้ามการเช็ก
- reconciliation (กระทบยอดแถวกับสรุป) คืออะไร ทำไมสำคัญกับข้อมูลการเงิน
- ถ้า Dime เปลี่ยนวิธีคิดค่าธรรมเนียม pipeline จะรู้ตัวยังไง
