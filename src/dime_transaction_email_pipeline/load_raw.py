import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone

@dataclass(frozen=True, kw_only=True)
class RawEmail:
    message_id: str
    thread_id: str
    received_at: datetime | None
    sender: str | None
    subject: str | None
    attachment_filename: str
    attachment_bytes: bytes = field(repr=False)

def insert_raw_email(conn , email : RawEmail) -> bool:
    sha256 = hashlib.sha256(email.attachment_bytes).hexdigest()
    size = len(email.attachment_bytes)
    fetched_at = datetime.now(timezone.utc)
    sql = """
        INSERT INTO dime.raw_emails (message_id, thread_id, received_at, sender, subject, attachment_filename, attachment_sha256, attachment_size, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s ,%s ,%s)
        ON CONFLICT (message_id) DO NOTHING
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(sql, (
            email.message_id,
            email.thread_id,
            email.received_at,
            email.sender,
            email.subject,
            email.attachment_filename,
            sha256,
            size,
            fetched_at,
        ))
        row = cur.fetchone()
        if(row): return True
        else: return False
