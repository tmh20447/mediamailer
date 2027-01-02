"""Overseerr/Seerr/SeerrNG notifications -> email to the people involved.

Point Overseerr at:  Settings -> Notifications -> Webhook
  URL: http://<this-app>:8484/webhook/overseerr
  JSON payload: use the default template (this app reads notification_type,
  subject, message, image, and the request, issue and comment fields).
"""
import re
import time

from .. import db, emailmeta, mailer, media, posters, userdir
from ..integrations.extras import iso_epoch
from ..integrations.overseerr import Overseerr


def _email_for(cfg: dict, email, username, source: str = "") -> str:
    """The address from the webhook, else whatever we know for that user name."""
    if email and not cfg.get("merges"):
        return email
    who = userdir.person(cfg, username, email)
    if email:       # their address in the request app may not be the one they want email at
        return who["email"] if who and who.get("merged") and who["email"] else email
    if not username:
        return ""
    if who and who["email"]:
        return who["email"]
    if source == "ombi":
        try:
            from ..integrations import registry
            o = registry.client(cfg, "ombi")
            if o.configured:
                return o.user_email_map().get(str(username).lower()) or ""
        except Exception:  # noqa: BLE001
            pass
    return ""


def _seerr(cfg: dict) -> Overseerr:
    return Overseerr(cfg["overseerr"].get("url"), cfg["overseerr"].get("api_key"))


def _seerr_url(cfg: dict) -> str:
    return (cfg["overseerr"].get("public_url") or cfg["overseerr"].get("url") or "").rstrip("/")


def _is_auto_request(cfg: dict, payload: dict) -> bool:
    """Seerr never sends MEDIA_AUTO_REQUESTED to webhooks, only the pending or
    auto-approved event for the same request, so ask its API which kind it was."""
    rid = (payload.get("request") or {}).get("request_id")
    o = _seerr(cfg)
    if not rid or payload.get("_source") == "ombi" or not o.configured:
        return False
    try:
        return bool(o.request(rid).get("isAutoRequest"))
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Could not look up request {rid}: {e}")
        return False


def _deliver(cfg: dict, ntype: str, recipients: list[str], *, kind: str = "request", media_title: str,
             seerr_message=None, user: str = "", quote: str = "", poster="", backdrop="", year="",
             media_url="", requested_by="", extra=(), action_label="View request",
             footer_note="", bcc=None) -> dict:
    tvars = {"media_title": media_title, "user": user or "Someone"}
    headline = emailmeta.text(cfg, "request", f"{ntype}_headline", **tvars)
    # A customized message overrides whatever Seerr sent; otherwise prefer
    # Seerr's own text, falling back to our default.
    if seerr_message and not emailmeta.is_customized(cfg, "request", f"{ntype}_message"):
        message = seerr_message
    else:
        message = emailmeta.text(cfg, "request", f"{ntype}_message", headline=headline, **tvars)
    html = mailer.render(
        "request.html", server_name=cfg.get("server_name", "Media Server"),
        theme=emailmeta.theme_for(cfg, f"request_{ntype}"),
        headline=headline, media_title=media_title, year=year, status_label=headline,
        badge_color=emailmeta.BADGE.get(ntype), message=message, quote=quote,
        poster=poster, backdrop=backdrop, media_url=media_url, requested_by=requested_by,
        extra=list(extra), action_label=action_label, footer_note=footer_note)
    subject = emailmeta.request_subject(cfg, ntype, headline=headline, **tvars)
    ok = [mailer.send(cfg, kind, to, subject, html, bcc=bcc) for to in recipients]
    return {"sent": all(ok), "to": ", ".join(recipients)}


def _unique(emails) -> list[str]:
    seen: dict[str, str] = {}
    for e in emails:
        if e:
            seen.setdefault(e.strip().lower(), e.strip())
    return list(seen.values())


def _admin_copies(cfg: dict) -> list[str]:
    return list(cfg["admin"]["admin_emails"]) if cfg["requests"].get("admin_copies", True) else []


def _public_image(url) -> str:
    """The webhook's own image, only if it's a public https address. Fetching
    whatever URL a webhook names would let a sender pull pictures off the LAN."""
    from ..artwork import is_public
    url = str(url or "")
    return url if is_public(url) else ""


def _artwork(cfg: dict, payload: dict) -> tuple[dict, str, object]:
    m = payload.get("media") or {}
    mtype, tmdb = m.get("media_type") or "movie", m.get("tmdbId")
    info = posters.details(cfg, mtype, tmdb) if tmdb and mtype in ("movie", "tv") else {}
    return ({"poster": posters.cdn(cfg, _public_image(payload.get("image")) or info.get("poster", ""), "poster"),
             "backdrop": posters.cdn(cfg, info.get("backdrop", ""), "backdrop"),
             "year": info.get("year", "")}, mtype, tmdb)


def _extra(payload: dict) -> list[dict]:
    return [x for x in (payload.get("extra") or []) if isinstance(x, dict) and x.get("name") and x.get("value")]


def _handle_issue(cfg: dict, ntype: str, payload: dict) -> dict:
    """Same audience as Seerr's own emails: admins for every issue event, plus the
    reporter for comments, resolved and reopened. Never the author of a comment."""
    issue, comment = payload.get("issue") or {}, payload.get("comment") or {}
    title = payload.get("subject") or "a title"
    reporter = issue.get("reportedBy_username") or ""
    commenter = comment.get("commentedBy_username") or ""
    reporter_email = _email_for(cfg, issue.get("reportedBy_email"), reporter)
    author = ""
    if ntype == "ISSUE_COMMENT":
        author = _email_for(cfg, comment.get("commentedBy_email"), commenter)
    elif ntype == "ISSUE_CREATED":
        author = reporter_email
    recipients = [e for e in _unique([reporter_email, *_admin_copies(cfg)])
                  if e.lower() != author.strip().lower()]
    if not recipients:
        db.applog("info", f"{ntype} for '{title}': nobody to email")
        return {"skipped": "no recipients"}
    art, _mtype, _tmdb = _artwork(cfg, payload)
    base, iid = _seerr_url(cfg), issue.get("issue_id")
    extra = []
    if issue.get("issue_type"):
        extra.append({"name": "Issue", "value": str(issue["issue_type"]).capitalize()})
    if reporter:
        extra.append({"name": "Reported by", "value": reporter})
    return _deliver(
        cfg, ntype, recipients, kind="issue", media_title=title,
        user=commenter if ntype == "ISSUE_COMMENT" else reporter,
        quote=(comment.get("comment_message") if ntype == "ISSUE_COMMENT" else payload.get("message")) or "",
        media_url=f"{base}/issues/{iid}" if base and iid else "",
        extra=extra + _extra(payload), action_label="View issue",
        footer_note=f"You're receiving this because of an issue reported on {cfg.get('server_name') or 'Media Server'}.",
        **art)


def handle_webhook(cfg: dict, payload: dict) -> dict:
    if not cfg["requests"]["enabled"]:
        return {"skipped": "requests notifications disabled"}

    ntype = payload.get("notification_type", "")
    notify_on = cfg["requests"]["notify_on"]
    if ntype == "TEST_NOTIFICATION":
        db.applog("info", "Received a request app test notification")
        return {"ok": "test received"}
    if (ntype in ("MEDIA_PENDING", "MEDIA_AUTO_APPROVED") and "MEDIA_AUTO_REQUESTED" in notify_on
            and _is_auto_request(cfg, payload)):
        ntype = "MEDIA_AUTO_REQUESTED"
    if ntype not in notify_on:
        return {"skipped": f"{ntype} not in notify_on"}
    if ntype.startswith("ISSUE_"):
        return _handle_issue(cfg, ntype, payload)

    media_title = payload.get("subject") or "Your request"
    req, by = payload.get("request") or {}, payload.get("requestedBy") or {}
    username = req.get("requestedBy_username") or by.get("username") or by.get("plexUsername")
    requested_by = _email_for(cfg, req.get("requestedBy_email") or by.get("email"), username,
                              payload.get("_source") or "")
    if not requested_by:
        db.applog("warn", f"Request webhook {ntype} for '{media_title}': no requester email found")
        return {"error": "no requester email"}

    art, mtype, tmdb = _artwork(cfg, payload)
    if (mtype == "tv" and username and cfg.get("follows", {}).get("auto_follow_requests", True)
            and ntype in ("MEDIA_PENDING", "MEDIA_APPROVED", "MEDIA_AUTO_APPROVED",
                          "MEDIA_AUTO_REQUESTED", "MEDIA_AVAILABLE")):
        show = re.sub(r"\s*\(\d{4}\)\s*$", "", str(media_title)).strip()
        if show:
            db.follow_add(str(username), show)
    if payload.get("_source") == "ombi":
        ombi_url = ((cfg.get("ombi") or {}).get("url") or "").rstrip("/")
        media_url = f"{ombi_url}/details/movie/{tmdb}" if tmdb and ombi_url and mtype == "movie" else ""
    elif tmdb and mtype in ("movie", "tv"):
        media_url = f"{_seerr_url(cfg)}/{mtype}/{tmdb}"
    else:   # music, books, comics... have no TMDB page
        media_url = f"{_seerr_url(cfg)}/requests" if _seerr_url(cfg) else ""
    extra = _extra(payload)
    if re.search(r"\b4K\b", str(payload.get("event") or "")):
        extra.insert(0, {"name": "Quality", "value": "4K"})
    return _deliver(
        cfg, ntype, [requested_by], media_title=media_title, seerr_message=payload.get("message"),
        user=username or "", media_url=media_url, requested_by=username or "", extra=extra,
        action_label=media.watch_label(cfg) if ntype == "MEDIA_AVAILABLE" and mtype in ("movie", "tv") else "View request",
        footer_note=f"You're receiving this because you made a request on {cfg.get('server_name') or 'Media Server'}.",
        bcc=cfg["admin"]["admin_emails"] if cfg["requests"].get("bcc_admin") else None, **art)


# SeerrNG's software request states -> the email each one belongs to. The states
# between approval and delivery all mean "approved" to the person waiting.
SOFTWARE_CODES = {"pending": "SOFTWARE_PENDING", "approved": "SOFTWARE_APPROVED",
                  "searching": "SOFTWARE_APPROVED", "downloading": "SOFTWARE_APPROVED",
                  "importing": "SOFTWARE_APPROVED", "available": "SOFTWARE_AVAILABLE",
                  "declined": "SOFTWARE_DECLINED", "failed": "SOFTWARE_FAILED"}
SOFTWARE_POLL = "seerr:software_poll"
SOFTWARE_RECENT = 2 * 86400


def software_check(cfg: dict) -> dict:
    """Every connected SeerrNG in turn."""
    from ..instances import views
    results = {iid: _software_check(c, iid) for iid, _n, c in views(cfg, "requests") if not iid or _seerr(c).configured}
    out = results.pop("")
    for r in results.values():
        out = {**r, **out, "sent": out.get("sent", 0) + r.get("sent", 0)}
    return out


def _software_check(cfg: dict, iid: str) -> dict:
    """Email game/software request updates. SeerrNG keeps these out of webhooks, so
    compare its request list with what was already handled."""
    o = _seerr(cfg)
    if not cfg["requests"]["enabled"] or not o.configured:
        return {"skipped": True}
    try:
        rows = o.software_requests()
        emails = {u.get("id"): u.get("email") for u in o.users()} if rows else {}
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Game request check failed: {e}")
        return {"error": str(e)}
    now = time.time()
    # First run, or switched off for a while: note where things stand, email nobody.
    baseline = now - (db.kv_ts(SOFTWARE_POLL + iid) or 0) > SOFTWARE_RECENT
    sent = 0
    for r in rows:
        code = SOFTWARE_CODES.get(r.get("status"))
        key = f"{iid}{r['id']}:{r.get('attempt') or 0}:{code}"
        # Old rows are skipped by age because "notified" entries expire after 90 days.
        if not code or now - iso_epoch(r.get("updatedAt")) > SOFTWARE_RECENT or db.was_notified("software", key):
            continue
        db.mark_notified("software", key)
        if baseline or code not in cfg["requests"]["notify_on"]:
            continue
        by = r.get("requestedBy") or {}
        name, title = by.get("displayName") or "", r.get("title") or "Your request"
        admins = _admin_copies(cfg) if code in ("SOFTWARE_PENDING", "SOFTWARE_FAILED") else []
        recipients = _unique([_email_for(cfg, emails.get(by.get("id")), name), *admins])
        if not recipients:
            db.applog("warn", f"Game request '{title}': no requester email found")
            continue
        platform = (r.get("platform") or {}).get("name")
        res = _deliver(
            cfg, code, recipients, media_title=title, user=name, requested_by=name,
            poster=posters.cdn(cfg, r.get("coverUrl") or "", "poster"),
            media_url=f"{_seerr_url(cfg)}/requests/status?softwareRequestId={r['id']}",
            extra=[{"name": "Platform", "value": platform}] if platform else [],
            footer_note=f"You're receiving this because of a request on {cfg.get('server_name') or 'Media Server'}.")
        sent += 1 if res["sent"] else 0
    db.kv_touch(SOFTWARE_POLL + iid)
    return {"checked": len(rows), "sent": sent, "baseline": baseline}


def forward(cfg: dict, payload: dict) -> None:
    """Relay the raw Seerr webhook to another receiver (e.g. Home Assistant).

    Seerr/Overseerr only supports one webhook URL, so MediaMailer takes it and
    passes every event on unchanged. Runs in a thread so a slow or dead
    receiver never delays the email.
    """
    url = (cfg.get("requests", {}).get("forward_url") or "").strip()
    if not url:
        return
    import threading

    import httpx

    def _go():
        try:
            httpx.post(url, json=payload, timeout=10)
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Webhook relay failed: {e}")

    threading.Thread(target=_go, daemon=True).start()


OMBI_TYPES = {"RequestAvailable": "MEDIA_AVAILABLE", "RequestApproved": "MEDIA_APPROVED",
              "RequestDeclined": "MEDIA_DECLINED", "NewRequest": "MEDIA_PENDING",
              "Test": "TEST_NOTIFICATION"}


def from_ombi(payload: dict) -> dict:
    """Ombi's webhook body (camelCase notification fields) in the Overseerr shape
    handle_webhook reads, so both request apps share one email path."""
    p = {str(k)[:1].lower() + str(k)[1:]: v for k, v in (payload or {}).items()}
    ntype = OMBI_TYPES.get(str(p.get("notificationType") or ""), str(p.get("notificationType") or ""))
    title = p.get("title") or "Your request"
    year = str(p.get("year") or "").strip()
    if year and year not in title:
        title = f"{title} ({year})"
    kind = str(p.get("type") or "").lower()
    user = p.get("requestedUser") or p.get("userName") or ""
    tmdb = p.get("providerId")
    try:
        tmdb = int(tmdb) if tmdb and kind in ("movie", "") else None
    except (TypeError, ValueError):
        tmdb = None
    return {
        "notification_type": ntype, "subject": title,
        "message": p.get("denyReason") if ntype == "MEDIA_DECLINED" and p.get("denyReason") else None,
        "image": p.get("posterImage") or None,
        "media": {"media_type": "movie" if kind == "movie" else "tv", "tmdbId": tmdb},
        "request": {"requestedBy_username": user},
        "requestedBy": {"username": user},
        "_source": "ombi",
    }
