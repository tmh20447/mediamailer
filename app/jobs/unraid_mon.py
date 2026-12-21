"""Unraid monitoring: parity-check results + low disk space (via /unraid mount)."""
import time
from datetime import datetime

from .. import db, emailmeta, mailer
from ..integrations import unraid


def _admin_alert(cfg: dict, headline: str, detail: str, ok: bool):
    server_name = cfg.get("server_name", "Media Server")
    html = mailer.render(
        "admin_alert.html", server_name=server_name,
        theme=emailmeta.theme_for(cfg, "admin_alert"),
        headline=headline, detail=detail, recovered=ok,
        checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        footer_note="Unraid monitor from MediaMailer.")
    for email in cfg["admin"]["admin_emails"]:
        mailer.send(cfg, "admin", email, f"[Unraid] {headline}", html)


def run(cfg: dict) -> dict:
    um = cfg["unraid_mon"]
    if not (um["parity_enabled"] or um["disk_enabled"]):
        return {"skipped": True}
    if not unraid.available():
        return {"error": "Unraid state not mounted — map /var/local/emhttp to /unraid (read-only) on the container"}
    if not cfg["admin"]["admin_emails"]:
        return {"skipped": "no admin emails"}
    result = {}

    if um["parity_enabled"]:
        p = unraid.parity_status()
        if p:
            result["parity_running"] = p["running"]
            state = db.get_outage("parity")
            was_running = bool(state and state["fail_count"])
            if p["running"] and not was_running:
                db.set_outage("parity", fail_count=1, down_since=time.time())
                db.applog("info", "Parity check started")
            elif not p["running"] and was_running:
                started = (state and state["down_since"]) or time.time()
                hours = (time.time() - started) / 3600
                errs = p["errors"]
                _admin_alert(
                    cfg,
                    "Parity check finished " + ("✅" if errs == 0 else "with errors ⚠️"),
                    f"Duration: ~{hours:.1f} hours. Sync errors: {errs}.",
                    ok=errs == 0)
                db.set_outage("parity", fail_count=0, down_since=None)
                result["parity_reported"] = True

    if um["disk_enabled"]:
        threshold = float(um.get("disk_threshold_pct", 10))
        low = [d for d in unraid.disks() if d["free_pct"] < threshold]
        result["low_disks"] = [d["name"] for d in low]
        for d in low:
            key = f"{d['name']}:{int(d['free_pct'])}"
            if db.was_notified("disk_low", key):
                continue
            free_gb = d["free_bytes"] / 1e9
            _admin_alert(
                cfg, f"Low disk space: {d['name']} ⚠️",
                f"{d['name']} has {d['free_pct']}% free ({free_gb:.0f} GB). Threshold is {threshold:.0f}%.",
                ok=False)
            db.mark_notified("disk_low", key)

    return result
