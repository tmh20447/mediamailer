"""One status summary, used by the REST API, MQTT and Home Assistant."""
import time
from datetime import datetime

from . import __version__, db, mailer, scheduler


def summary(cfg: dict) -> dict:
    jobs = scheduler.jobs_summary()
    sends = sorted([j for j in jobs if j["sends"] and j["dt"]], key=lambda j: j["dt"])
    emails = db.recent_emails(500)
    now = time.time()
    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    last = next((e for e in emails if e["status"] == "sent"), None)
    health = {}
    try:
        for row in db.conn().execute("SELECT service, is_up FROM health_state").fetchall():
            health[row["service"]] = bool(row["is_up"])
    except Exception:  # noqa: BLE001
        pass
    return {
        "version": __version__,
        "next_send": ({"name": sends[0]["name"], "at": sends[0]["dt"].isoformat()} if sends else None),
        "scheduled": [{"name": j["name"], "at": j["dt"].isoformat()} for j in sends[:10]],
        "held": len(db.outbox_all()),
        "quiet_hours": mailer.in_quiet_hours(cfg),
        "bounced": len(db.bounces_all()),
        "failed_7d": sum(1 for e in emails if e["status"] in ("error", "bounced") and e["ts"] >= now - 7 * 86400),
        "sent_today": sum(1 for e in emails if e["status"] == "sent" and e["ts"] >= day_start),
        "last_sent": ({"subject": e["subject"], "to": last["recipient"],
                       "at": datetime.fromtimestamp(last["ts"]).isoformat()} if (e := last) else None),
        "services": health,
    }
