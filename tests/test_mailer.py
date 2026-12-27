"""Plain-text alternative and List-Unsubscribe headers (no network).

Run: pip install pytest respx && pytest tests/test_mailer.py
"""
import copy
import email
import smtplib

import pytest

from app import config, db, mailer, push


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(db._local, "conn", None, raising=False)
    if hasattr(db, "init"):
        db.init()
    c = copy.deepcopy(config.DEFAULTS)
    c["smtp"].update(host="smtp.test", port=25, from_email="server@x.test",
                     from_name="Server", use_ssl=False, use_tls=False,
                     username="", password="")
    return c


class _FakeSMTP:
    sent: dict = {}

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, *a):
        pass

    def sendmail(self, frm, to, body):
        _FakeSMTP.sent = {"from": frm, "to": to, "body": body}


@pytest.fixture
def capture(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setattr(push, "route", lambda *a, **k: False)
    _FakeSMTP.sent = {}
    return _FakeSMTP


HTML = ('<html><body><h1>Hi</h1><p>New this week.</p>'
        '<a href="https://mail.example.com/prefs?t=abc123">Email preferences</a>'
        '</body></html>')


def test_plaintext_and_list_unsubscribe(cfg, capture):
    assert mailer.send(cfg, "digest", "user@x.test", "New this week", HTML, queue=False)
    msg = email.message_from_string(capture.sent["body"])
    assert msg["List-Unsubscribe"] == (
        "<mailto:server@x.test?subject=unsubscribe>, "
        "<https://mail.example.com/prefs?t=abc123>")
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    plain = next(p for p in msg.walk() if p.get_content_type() == "text/plain")
    text = plain.get_payload(decode=True).decode()
    assert "New this week." in text          # real content, not a placeholder
    assert "HTML-capable" not in text


def test_no_unsubscribe_header_without_prefs_link(cfg, capture):
    assert mailer.send(cfg, "admin", "admin@x.test", "Alert", "<p>disk full</p>", queue=False)
    msg = email.message_from_string(capture.sent["body"])
    assert msg["List-Unsubscribe"] is None
