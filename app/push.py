"""Push notifications through Apprise (Discord, Telegram, ntfy, Pushover, Gotify, Slack...).

Users choose per person whether they get email, push or both (Users page).
Admin alerts and reports can also go to admin push URLs (Settings > Push).
"""
import html as _html
import re

from . import db

ADMIN_KINDS = {"admin", "report", "status"}
_TAG_RE = re.compile(r"<(script|style|head)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def to_text(html: str, limit: int = 600) -> str:
    """Rough plain-text version of an email for a push body."""
    text = _TAG_RE.sub(" ", html or "")
    text = _html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    lines = [ln for ln in text.split("\n") if ln.strip()]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _split_urls(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = re.split(r"[\n,]+", str(value or ""))
    return [u.strip() for u in items if u and u.strip()]


def send(urls, title: str, body: str) -> tuple[bool, str]:
    urls = _split_urls(urls)
    if not urls:
        return False, "No push URLs set."
    try:
        import apprise
    except ImportError:
        return False, "Apprise is not installed."
    ap = apprise.Apprise()
    bad = [u for u in urls if not ap.add(u)]
    if bad and len(bad) == len(urls):
        return False, "None of the push URLs are valid Apprise URLs."
    ok = ap.notify(title=title[:250], body=body or title)
    if ok:
        return True, "Sent." + (f" ({len(bad)} URL(s) were invalid and skipped.)" if bad else "")
    return False, "Apprise could not deliver the notification. Check the URL and the service's logs."


def user_pref(cfg: dict, email: str) -> dict | None:
    """The push preference of the user whose saved email is `email`, if any."""
    if not email:
        return None
    em = email.strip().lower()
    for uname, ov in (cfg.get("user_overrides") or {}).items():
        if (ov.get("email") or "").strip().lower() == em and ov.get("push_url"):
            return {"username": uname, "url": ov["push_url"],
                    "via": ov.get("notify_via") or "both"}
    return None


def route(cfg: dict, kind: str, to: str, subject: str, html: str) -> bool:
    """Send the push side of an email. Returns True if email should be SKIPPED
    (the user chose push only and the push went through)."""
    pc = cfg.get("push") or {}
    if not pc.get("enabled"):
        return False
    body = to_text(html)
    if kind in ADMIN_KINDS and pc.get("admin_urls"):
        ok, msg = send(pc["admin_urls"], subject, body)
        if not ok:
            db.applog("warn", f"Admin push failed: {msg}")
    pref = user_pref(cfg, to)
    if not pref or pref["via"] == "email":
        return False
    ok, msg = send(pref["url"], subject, body)
    if ok:
        db.log_email(kind, f"{pref['username']} (push)", subject, "sent", "push")
    else:
        db.applog("warn", f"Push to {pref['username']} failed: {msg}")
    return ok and pref["via"] == "push"
