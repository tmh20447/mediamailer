"""Public availability monitor: Plex + Cloudflare-fronted external URL.

When the service is down for N consecutive checks, email every user a friendly
"we're down, back shortly" notice (once per outage, with cooldown). When it
recovers, send "we're back". Also feeds the uptime history.
"""
import time

import httpx

from .. import db, emailmeta, mailer, userdir
from ..integrations.plexping import plex_up

SERVICE = "public"


def _external_up(url: str) -> bool:
    """Any HTTP response that isn't a Cloudflare origin-down error counts as up
    (Plex answers 401 without a token — that still means it's reachable)."""
    try:
        r = httpx.get(url, timeout=12, follow_redirects=True)
        return r.status_code not in (502, 503, 520, 521, 522, 523, 524, 526)
    except Exception:
        return False


def _recipients(cfg: dict) -> list[str]:
    emails = {u["email"] for u in userdir.get_users(cfg)
              if u["email"] and u.get("is_active", True)}
    emails.update(cfg["admin"]["admin_emails"])
    return sorted(emails)


def _notify(cfg: dict, which: str, kind_up: bool) -> int:
    sm = cfg["status_monitor"]
    name = sm.get("external_name") or cfg.get("server_name", "Media Server")
    subject = emailmeta.text(cfg, "outage", f"{which}_subject", name=name)
    message = emailmeta.text(cfg, "outage", f"{which}_message", name=name)
    html = mailer.render(
        "outage.html", server_name=cfg.get("server_name", "Media Server"),
        theme=emailmeta.theme_for(cfg, f"outage_{which}"),
        headline=subject, message=message, recovered=kind_up,
        footer_note="Service status notice — you're receiving this because you have access to this server.")
    sent = 0
    for email in _recipients(cfg):
        if mailer.send(cfg, "status", email, subject, html):
            sent += 1
    return sent


def run(cfg: dict) -> dict:
    sm = cfg["status_monitor"]
    if not sm["enabled"]:
        return {"skipped": True}

    checks = []
    if sm.get("external_url"):
        checks.append(_external_up(sm["external_url"]))
    if cfg["plex"]["url"] not in ("", "http://"):
        checks.append(plex_up(cfg["plex"]["url"], cfg["plex"]["token"]))
    if not checks:
        return {"error": "Nothing to check — set an external URL or Plex URL"}

    up = all(checks)
    db.record_health(SERVICE, up)

    state = db.get_outage(SERVICE)
    now = time.time()
    fails = (state["fail_count"] if state else 0)
    notified = bool(state and state["users_notified"])
    last_notice = (state and state["last_notice_ts"]) or 0

    if up:
        if state and state["down_since"]:
            mins = int((now - state["down_since"]) / 60)
            db.applog("info", f"Public service recovered after ~{mins} min")
            if notified and sm.get("notify_users") and sm.get("send_recovery", True):
                n = _notify(cfg, "up", kind_up=True)
                db.applog("info", f"Recovery notice sent to {n} recipients")
        db.set_outage(SERVICE, down_since=None, fail_count=0, users_notified=0)
        return {"status": "up"}

    fails += 1
    down_since = (state and state["down_since"]) or now
    db.set_outage(SERVICE, down_since=down_since, fail_count=fails)
    db.applog("warn", f"Public service check failed ({fails} consecutive)")

    if (fails >= int(sm.get("fails_before_notice", 2))
            and not notified
            and sm.get("notify_users")
            and now - last_notice > float(sm.get("cooldown_hours", 6)) * 3600):
        n = _notify(cfg, "down", kind_up=False)
        db.set_outage(SERVICE, users_notified=1, last_notice_ts=now)
        db.applog("info", f"Outage notice sent to {n} recipients")
    return {"status": "down", "fails": fails}
