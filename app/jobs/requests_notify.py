"""Overseerr webhook -> email to the requesting user.

Point Overseerr at:  Settings -> Notifications -> Webhook
  URL: http://<this-app>:8484/webhook/overseerr
  JSON payload: use the default template (this app reads notification_type,
  subject, message, image, and the request/requestedBy fields).
"""
import re
from .. import db, emailmeta, mailer, posters, userdir


def handle_webhook(cfg: dict, payload: dict) -> dict:
    if not cfg["requests"]["enabled"]:
        return {"skipped": "requests notifications disabled"}

    ntype = payload.get("notification_type", "")
    if ntype == "TEST_NOTIFICATION":
        db.applog("info", "Received Overseerr test notification")
        return {"ok": "test received"}
    if ntype not in cfg["requests"]["notify_on"]:
        return {"skipped": f"{ntype} not in notify_on"}

    media_title = payload.get("subject") or "Your request"
    poster = payload.get("image")
    badge = emailmeta.BADGE.get(ntype, "#6366f1")
    headline = emailmeta.text(cfg, "request", f"{ntype}_headline",
                              media_title=media_title)
    # A customized message overrides whatever Overseerr sent; otherwise prefer
    # Overseerr's own text, falling back to our default.
    if emailmeta.is_customized(cfg, "request", f"{ntype}_message"):
        message = emailmeta.text(cfg, "request", f"{ntype}_message",
                                 media_title=media_title, headline=headline)
    else:
        message = payload.get("message") or emailmeta.text(
            cfg, "request", f"{ntype}_message",
            media_title=media_title, headline=headline)

    # Find requester email: webhook payload -> unified user directory fallback
    req = payload.get("request") or {}
    requested_by = (req.get("requestedBy_email")
                    or (payload.get("requestedBy") or {}).get("email"))
    username = (req.get("requestedBy_username")
                or (payload.get("requestedBy") or {}).get("username")
                or (payload.get("requestedBy") or {}).get("plexUsername"))

    if not requested_by and username:
        for u in userdir.get_users(cfg):
            if u["username"].lower() == str(username).lower() and u["email"]:
                requested_by = u["email"]
                break

    if not requested_by and username and payload.get("_source") == "ombi":
        try:
            from ..integrations import registry
            o = registry.client(cfg, "ombi")
            if o.configured:
                requested_by = o.user_email_map().get(str(username).lower())
        except Exception:  # noqa: BLE001
            pass

    if not requested_by:
        db.applog("warn", f"Overseerr webhook {ntype} for '{media_title}': no requester email found")
        return {"error": "no requester email"}

    server_name = cfg.get("server_name", "Plex")
    media = payload.get("media") or {}
    mtype, tmdb = media.get("media_type") or "movie", media.get("tmdbId")
    if (mtype == "tv" and username and cfg.get("follows", {}).get("auto_follow_requests", True)
            and ntype in ("MEDIA_PENDING", "MEDIA_APPROVED", "MEDIA_AUTO_APPROVED", "MEDIA_AVAILABLE")):
        show = re.sub(r"\s*\(\d{4}\)\s*$", "", str(media_title)).strip()
        if show:
            db.follow_add(str(username), show)
    info = posters.details(cfg, mtype, tmdb) if tmdb else {}
    poster = posters.cdn(cfg, poster or info.get("poster", ""), "poster")
    backdrop = posters.cdn(cfg, info.get("backdrop", ""), "backdrop")
    if payload.get("_source") == "ombi":
        ombi_url = ((cfg.get("ombi") or {}).get("url") or "").rstrip("/")
        media_url = f"{ombi_url}/details/movie/{tmdb}" if tmdb and ombi_url and mtype == "movie" else ""
    else:
        seerr_url = (cfg["overseerr"].get("public_url") or cfg["overseerr"].get("url") or "").rstrip("/")
        media_url = f"{seerr_url}/{'movie' if mtype == 'movie' else 'tv'}/{tmdb}" if tmdb else ""
    extra = [x for x in (payload.get("extra") or []) if isinstance(x, dict) and x.get("name") and x.get("value")]
    html = mailer.render(
        "request.html",
        server_name=server_name,
        theme=emailmeta.theme_for(cfg, f"request_{ntype}"),
        headline=headline,
        media_title=media_title,
        year=info.get("year", ""),
        status_label=headline,
        badge_color=badge,
        message=message,
        poster=poster,
        backdrop=backdrop,
        media_url=media_url,
        requested_by=username or "",
        extra=extra,
        action_label="Watch on Plex" if ntype == "MEDIA_AVAILABLE" else "View request",
        footer_note=f"You're receiving this because you made a request on {cfg.get('server_name') or 'Plex'}.",
    )
    bcc = cfg["admin"]["admin_emails"] if cfg["requests"].get("bcc_admin") else None
    subject = emailmeta.request_subject(cfg, ntype, headline=headline, media_title=media_title)
    ok = mailer.send(cfg, "request", requested_by, subject, html, bcc=bcc)
    return {"sent": ok, "to": requested_by}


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
