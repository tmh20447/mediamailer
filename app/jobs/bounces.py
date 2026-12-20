"""Read bounce reports (DSNs) from an IMAP mailbox and mark addresses as bounced.

Mail servers often accept a message and only later send back a
"Delivery Status Notification". This reads those from the inbox of the
sending account so bad addresses stop getting mail.
"""
import email
import imaplib
import re
import ssl

from .. import db

_FINAL = re.compile(r"^(?:Final|Original)-Recipient:\s*rfc822;\s*<?([^\s>]+@[^\s>]+)>?", re.I | re.M)
_STATUS = re.compile(r"^Status:\s*([245])\.\d+\.\d+", re.I | re.M)


def parse_dsn(raw: bytes) -> list[tuple[str, str]]:
    """[(address, reason)] for permanent failures (status 5.x.x) in one message."""
    msg = email.message_from_bytes(raw)
    text = ""
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype in ("message/delivery-status", "text/plain"):
            payload = part.get_payload(decode=True)
            if payload is None and isinstance(part.get_payload(), list):
                payload = "\n".join(str(p) for p in part.get_payload()).encode()
            if payload:
                text += payload.decode("utf-8", "replace") + "\n"
    statuses = _STATUS.findall(text)
    if statuses and "5" not in statuses:
        return []  # only delays / successes
    found = []
    for addr in _FINAL.findall(text):
        found.append((addr.lower(), (msg.get("Subject") or "bounce").strip()[:200]))
    return list(dict.fromkeys(found))


def is_bounce_report(raw: bytes) -> bool:
    """A delivery status notification, not ordinary mail that happens to be unread."""
    msg = email.message_from_bytes(raw)
    sender = (msg.get("From") or "").lower()
    if "mailer-daemon" in sender or "postmaster" in sender:
        return True
    return msg.get_content_type() == "multipart/report" or any(
        part.get_content_type() == "message/delivery-status" for part in msg.walk())


def run(cfg: dict) -> int:
    bc = cfg.get("bounces") or {}
    if not bc.get("imap_enabled") or not bc.get("imap_host"):
        return 0
    marked = 0
    try:
        ctx = ssl.create_default_context()
        if not bc.get("imap_verify_tls", True):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        box = imaplib.IMAP4_SSL(bc["imap_host"], int(bc.get("imap_port") or 993),
                                ssl_context=ctx, timeout=30)
        with box:
            box.login(bc.get("imap_user") or cfg["smtp"].get("username", ""),
                      bc.get("imap_password") or cfg["smtp"].get("password", ""))
            box.select(bc.get("imap_folder") or "INBOX")
            # Search unread mail and filter here: servers differ in how FROM searches match.
            # PEEK keeps ordinary mail unread; only bounce reports get marked as read.
            _, data = box.search(None, "UNSEEN")
            for num in (data[0] or b"").split()[-200:]:
                _, parts = box.fetch(num, "(BODY.PEEK[])")
                raw = parts[0][1] if parts and isinstance(parts[0], tuple) else b""
                found = parse_dsn(raw) if is_bounce_report(raw) else []
                for addr, reason in found:
                    db.bounce_add(addr, reason)
                    db.applog("warn", f"Bounce report: {addr} ({reason})")
                    marked += 1
                if found:
                    box.store(num, "+FLAGS", "\\Seen")
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Bounce mailbox check failed: {e}")
    return marked
