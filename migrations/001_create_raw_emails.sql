BEGIN;
CREATE SCHEMA IF NOT EXISTS dime;
CREATE TABLE IF NOT EXISTS dime.raw_emails (
    -- ทุกคอลัมน์จากตารางในข้อ 4 ของ design-concept:
    -- ชื่อ + ชนิดข้อมูล + NOT NULL / DEFAULT / UNIQUE / CHECK ตามที่ควรมี
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    message_id TEXT NOT NULL UNIQUE,
    thread_id TEXT NOT NULL,
    received_at TIMESTAMPTZ,
    sender TEXT,
    subject TEXT ,
    attachment_filename TEXT NOT NULL,
    attachment_sha256 TEXT NOT NULL
                CHECK (LENGTH(attachment_sha256) = 64),
    attachment_size BIGINT NOT NULL
                CHECK (attachment_size > 0),
    fetched_at TIMESTAMPTZ NOT NULL,
    parse_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(parse_status in ('failed' , 'possible_duplicate' , 'parsed' , 'pending')),
    parse_error TEXT,
    parsed_at TIMESTAMPTZ

);
COMMIT;