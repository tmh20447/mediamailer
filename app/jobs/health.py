"""Server health checks -> admin alert emails on down/up transitions."""
import time
from datetime import datetime

from .. import db, emailmeta, mailer
from ..names import names
from ..integrations.overseerr import Overseerr
from ..integrations.plexping import plex_up, remote_access_ok
from ..integrations.tautulli import Tautulli


def _alert(cfg: dict, service: str, up: bool, extra: str = ""):
    server_name = cfg.get("server_name", "Media Server")
    headline = f"{service} is back up ✅" if up else f"{service} appears to be DOWN ⚠️"
    detail = extra or (f"{service} is responding again." if up
                       else f"{service} did not respond to a health check.")
    html = mailer.render(
        "admin_alert.html",
        server_name=server_name,
        theme=emailmeta.theme_for(cfg, "admin_alert"),
        headline=headline,
        detail=detail,
        recovered=up,
        checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        footer_note="Admin alert from MediaMailer.",
    )
    subject = emailmeta.text(cfg, "admin_alert", "subject", headline=headline)
    for email in cfg["admin"]["admin_emails"]:
        mailer.send(cfg, "admin", email, subject, html)


def run(cfg: dict) -> dict:
    ac = cfg["admin"]
    if not ac["enabled"] or not ac["admin_emails"]:
        return {"skipped": True}

    checks = {}
    if ac["check_plex"] and cfg["media_server"]["type"] == "plex":
        checks["Plex"] = plex_up(cfg["plex"]["url"], cfg["plex"]["token"])
    if ac["check_tautulli"]:
        t = Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])
        if t.configured:
            checks["Tautulli"] = t.ping()
    from .. import media
    if media.is_jelly(cfg):
        jf = media.jellyfin(cfg)
        if jf.configured:
            checks[jf.label] = jf.ping()
        hname = media.history_provider_name(cfg)
        if hname in ("jellystat", "silo") and ac.get("check_tautulli", True):
            hs = media.history_source(cfg)
            if hs.configured:
                checks[media.history_label(cfg) + (" history" if hname == "silo" else "")] = hs.ping()
    # Uptime Kuma: each monitor on the status page becomes a service here, so
    # outages get the same alerts and land in the weekly uptime table.
    from ..integrations import registry
    kuma = registry.client(cfg, "uptime_kuma")
    if kuma.configured:
        try:
            for m in kuma.monitors():
                if m["up"] is not None:
                    checks[f"{m['name']} (Uptime Kuma)"] = m["up"]
        except Exception:  # noqa: BLE001
            checks["Uptime Kuma"] = False
    if ac["check_overseerr"]:
        o = Overseerr(cfg["overseerr"]["url"], cfg["overseerr"]["api_key"])
        if o.configured:
            checks[names(cfg)["seerr"]] = o.ping()

    results = {}
    for service, up in checks.items():
        prev = db.get_health(service)
        prev_up = bool(prev["is_up"]) if prev else True
        alerted = False
        if up != prev_up:
            try:
                from .. import events
                events.emit(cfg, "service.up" if up else "service.down", {"service": service})
            except Exception:  # noqa: BLE001
                pass
            if not up:
                _alert(cfg, service, up=False)
                alerted = True
            elif ac["alert_on_recovery"]:
                _alert(cfg, service, up=True)
                alerted = True
        db.set_health(service, up, alerted=alerted)
        db.record_health(service, up)
        results[service] = "up" if up else "down"

    # Plex remote-access watchdog (server up locally but WAN mapping broken)
    if ac.get("check_remote_access") and checks.get("Plex"):
        ra = remote_access_ok(cfg["plex"]["url"], cfg["plex"]["token"])
        if ra is not None:
            prev = db.get_health("RemoteAccess")
            prev_up = bool(prev["is_up"]) if prev else True
            if ra != prev_up:
                if not ra:
                    _alert(cfg, "Plex remote access", up=False,
                           extra="Plex is running locally but remote access is NOT mapped — users outside your network can't stream.")
                elif ac["alert_on_recovery"]:
                    _alert(cfg, "Plex remote access", up=True,
                           extra="Plex remote access is mapped again.")
            db.set_health("RemoteAccess", ra, alerted=ra != prev_up)
            db.record_health("RemoteAccess", ra)
            results["RemoteAccess"] = "up" if ra else "down"

    # Stream-count alert (rate limited to once per hour via health_state row)
    threshold = ac.get("stream_count_alert", 0)
    if threshold and checks.get("Tautulli"):
        t = Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])
        try:
            act = t.activity()
            count = int(act.get("stream_count", 0))
            results["streams"] = count
            if count >= threshold:
                row = db.get_health("streams")
                last = row["last_alert_ts"] if row else None
                if not last or time.time() - last > 3600:
                    _alert(cfg, "Stream load", up=False,
                           extra=f"{count} concurrent streams right now (threshold {threshold}).")
                    db.set_health("streams", False, alerted=True)
            else:
                db.set_health("streams", True)
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Stream check failed: {e}")

    return results
