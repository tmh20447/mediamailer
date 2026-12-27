"""/metrics Prometheus endpoint — public, aggregate-only (no network).

Run: pip install pytest && pytest tests/test_metrics.py
"""
import pytest
from fastapi.testclient import TestClient

from app import db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(db._local, "conn", None, raising=False)
    db.conn()  # create schema in the temp DB
    from app import main
    return TestClient(main.app)


def test_metrics_is_public_and_prometheus_formatted(client):
    db.log_email("digest", "a@x.test", "Weekly", "sent")
    db.log_email("digest", "b@x.test", "Weekly", "sent")
    db.log_email("request", "c@x.test", "Ready", "error", "smtp 550")

    r = client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    body = r.text

    # Build info + HELP/TYPE scaffolding present
    assert "# TYPE mediamailer_info gauge" in body
    assert "mediamailer_info{" in body
    assert "# TYPE mediamailer_emails_total counter" in body

    # Grouped email counters
    assert 'mediamailer_emails_total{kind="digest",status="sent"} 2' in body
    assert 'mediamailer_emails_total{kind="request",status="error"} 1' in body

    # Gauges exist
    assert "mediamailer_outbox_pending 0" in body
    assert "mediamailer_bounced_addresses 0" in body

    # Aggregate only — never leaks recipient addresses or subjects
    assert "a@x.test" not in body
    assert "Weekly" not in body


def test_metrics_label_values_are_escaped(client):
    db.log_email('weird"kind', "z@x.test", "S", "sent")
    body = client.get("/metrics").text
    assert 'kind="weird\\"kind"' in body
