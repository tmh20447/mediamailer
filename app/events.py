"""Outgoing webhooks: POST a JSON event to your URLs when things happen.

Body: {"event": "email.sent", "ts": 1734700000, "data": {...}}
Header X-MediaMailer-Signature: sha256=<HMAC of the body with your secret>
Events: email.sent, email.failed, email.bounced, email.queued, service.down, service.up,
        user.joined, test
"""
import hashlib
import hmac
import json
import re
import threading
import time

import httpx

from . import db

EVENTS = ["email.sent", "email.failed", "email.bounced", "email.queued",
          "service.down", "service.up", "user.joined"]


def _urls(cfg: dict) -> list[str]:
    raw = (cfg.get("webhooks_out") or {}).get("urls") or ""
    return [u.strip() for u in re.split(r"[\n,]+", raw) if u.strip().startswith(("http://", "https://"))]


def _post(url: str, body: bytes, headers: dict):
    try:
        httpx.post(url, content=body, headers=headers, timeout=10)
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Outgoing webhook to {url} failed: {e}")


def emit(cfg: dict, event: str, data: dict, wait: bool = False) -> int:
    wo = cfg.get("webhooks_out") or {}
    allowed = wo.get("events") or EVENTS
    if event != "test" and event not in allowed:
        return 0
    urls = _urls(cfg)
    if not urls:
        return 0
    body = json.dumps({"event": event, "ts": int(time.time()), "data": data}, default=str).encode()
    headers = {"Content-Type": "application/json", "X-MediaMailer-Event": event,
               "User-Agent": "MediaMailer"}
    if wo.get("secret"):
        sig = hmac.new(wo["secret"].encode(), body, hashlib.sha256).hexdigest()
        headers["X-MediaMailer-Signature"] = f"sha256={sig}"
    threads = [threading.Thread(target=_post, args=(u, body, headers), daemon=True) for u in urls]
    for t in threads:
        t.start()
    if wait:
        for t in threads:
            t.join(12)
    return len(urls)
