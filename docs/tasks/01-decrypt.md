# โจทย์ 1 — Decrypt PDF (เจ้าของเขียนเอง)

ไฟล์ที่ต้องเขียน: `src/dime_transaction_email_pipeline/decrypt.py` → ฟังก์ชัน `decrypt_pdf`
นิยามของ "เสร็จ": `pytest tests/test_decrypt.py` ผ่านครบ 11 เคส **โดยไม่แก้ test**

## Input / Output

| Input | ผลที่ต้องได้ |
|---|---|
| PDF เข้ารหัส + รหัสถูก | `bytes` ของ PDF ที่เปิดได้โดยไม่ต้องใช้รหัส และข้อความในหน้าไม่เปลี่ยน |
| PDF ไม่เข้ารหัส (รหัสเป็นอะไรก็ได้ รวมถึง `""`) | `bytes` ของ PDF เดิมที่ใช้งานได้ |
| PDF เข้ารหัส + รหัสผิด | `DecryptError` ที่มี `reason == WRONG_PASSWORD` |
| PDF เข้ารหัส + รหัส `""` | `DecryptError(MISSING_PASSWORD)` |
| bytes ว่าง / ไม่ใช่ PDF / ไฟล์เสียจนกู้ไม่ได้ | `DecryptError(NOT_A_PDF)` |

## กติกา
- ทำทั้งหมดในหน่วยความจำ **ห้ามเขียนไฟล์ลงดิสก์** (มีเทสต์ตรวจ)
- ข้อความ error **ห้ามมีรหัสผ่าน** (มีเทสต์ตรวจ)
- ห้ามกลืน error เงียบ ๆ แล้วคืน `None` ต้อง raise เสมอ (ภายหลัง `reason` จะถูกเก็บเป็นสาเหตุใน `parse_status = failed`)

## Hint (ลองเองก่อนค่อยเปิด)
<details><summary>1. เปิดไฟล์จาก bytes</summary>

`pikepdf.open(...)` รับ file-like object ได้ ลองดู `io.BytesIO`
</details>
<details><summary>2. แยกประเภท error</summary>

pikepdf มี exception สำหรับรหัสผิดแยกจาก exception ของไฟล์เสีย ดูว่าตัวไหนเป็น subclass ของตัวไหน แล้วเรียง `except` ให้ถูกลำดับ
แล้วจะรู้ได้ยังไงว่าเป็น MISSING หรือ WRONG
</details>
<details><summary>3. คืนค่าเป็น bytes</summary>

`Pdf.save()` เขียนลง `BytesIO` ได้ และถ้าไม่ส่ง `encryption=` ไฟล์ที่ได้จะไม่เข้ารหัส อย่าลืมปิด `Pdf` (ใช้ `with`)
</details>
<details><summary>4. กับดัก</summary>

qpdf (ที่อยู่ข้างหลัง pikepdf) พยายาม "ซ่อม" ไฟล์เสียเอง บางกรณีเลยเปิดได้แต่ไม่มีหน้า ไฟล์แบบนี้ควรนับว่าเป็น PDF ที่ใช้ได้ไหม
</details>

## คำถามไว้ตอบตอนสัมภาษณ์
- ทำไมปลดรหัสในหน่วยความจำ ไม่เขียนไฟล์ชั่วคราว
- ถ้า Dime เปลี่ยนรหัส PDF กลางทาง pipeline จะเป็นยังไง แล้วรู้ตัวได้ยังไง
