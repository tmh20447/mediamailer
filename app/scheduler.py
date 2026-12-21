"""APScheduler wiring — rebuilt whenever config is saved."""
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import config, db
from .jobs import (arr_jobs, digest, follows, forgotten, health, inactivity, reports,
                   requests_notify, status_monitor, unraid_mon, welcome, wrapped)

scheduler = BackgroundScheduler()


def _cfg():
    return config.load()


def _digest_job(did: str):
    digest.run_scheduled(_cfg(), did)


def reschedule():
    cfg = config.load()
    for job in scheduler.get_jobs():
        job.remove()

    for d in cfg.get("digests", []):
        if not d.get("enabled"):
            continue
        if d.get("schedule") == "daily":
            trig = CronTrigger(hour=d["hour"], minute=d["minute"])
        else:
            trig = CronTrigger(day_of_week=d["day_of_week"], hour=d["hour"], minute=d["minute"])
        scheduler.add_job(_digest_job, trig, args=[d["id"]],
                          id=f"digest_{d['id']}", name=f"Digest: {d.get('name', d['id'])}")

    ic = cfg["inactivity"]
    if ic["enabled"]:
        scheduler.add_job(lambda: inactivity.run(_cfg()),
                          CronTrigger(hour=ic["check_hour"], minute=15),
                          id="inactivity", name="Inactivity check")

    ac = cfg["admin"]
    if ac["enabled"]:
        scheduler.add_job(lambda: health.run(_cfg()),
                          IntervalTrigger(minutes=max(1, int(ac["check_interval_min"]))),
                          id="health", name="Health check")

    if cfg["welcome"]["enabled"]:
        scheduler.add_job(lambda: welcome.run(_cfg()), IntervalTrigger(minutes=60),
                          id="welcome", name="New-user welcome check")

    wr = cfg["wrapped"]
    if wr["enabled"]:
        if wr["period"] == "yearly":
            trig = CronTrigger(month=1, day=2, hour=wr["hour"])
        else:
            trig = CronTrigger(day=1, hour=wr["hour"])
        scheduler.add_job(lambda: wrapped.run(_cfg()), trig,
                          id="wrapped", name="User recap (wrapped)")

    rc = cfg["admin_report"]
    if rc["enabled"]:
        scheduler.add_job(lambda: reports.run(_cfg()),
                          CronTrigger(day_of_week=rc["day_of_week"], hour=rc["hour"], minute=5),
                          id="admin_report", name="Weekly admin report")

    sm = cfg["status_monitor"]
    if sm["enabled"]:
        scheduler.add_job(lambda: status_monitor.run(_cfg()),
                          IntervalTrigger(minutes=max(1, int(sm.get("check_interval_min", 2)))),
                          id="status_monitor", name="Public status monitor")

    ar = cfg["arr"]
    if ar["calendar_enabled"]:
        scheduler.add_job(lambda: arr_jobs.calendar_run(_cfg()),
                          CronTrigger(day_of_week=ar["calendar_day"], hour=ar["calendar_hour"], minute=10),
                          id="arr_calendar", name="Release calendar email")
    if ar["failed_alerts"]:
        scheduler.add_job(lambda: arr_jobs.failed_check(_cfg()), IntervalTrigger(minutes=15),
                          id="arr_failed", name="Download problem check")

    if cfg["follows"]["enabled"]:
        scheduler.add_job(lambda: follows.run(_cfg()),
                          IntervalTrigger(minutes=max(5, int(cfg["follows"]["check_interval_min"]))),
                          id="follows", name="Followed-show check")

    if cfg.get("books", {}).get("follow_alerts"):
        scheduler.add_job(lambda: follows.run_authors(_cfg()),
                          IntervalTrigger(minutes=max(15, int(
                              cfg["books"].get("follow_check_minutes", 180)))),
                          id="book_follows", name="Followed-author check")

    fg = cfg.get("forgotten", {})
    if fg.get("enabled"):
        scheduler.add_job(lambda: forgotten.run(_cfg()),
                          CronTrigger(hour=int(fg.get("check_hour", 10)), minute=20),
                          id="forgotten", name="Forgotten-request reminders")

    rq = cfg["requests"]
    from .instances import request_client
    if (rq["enabled"] and request_client(cfg).configured
            and any(c.startswith("SOFTWARE_") for c in rq["notify_on"])):
        scheduler.add_job(lambda: requests_notify.software_check(_cfg()), IntervalTrigger(minutes=5),
                          id="software_requests", name="Game request check")

    um = cfg["unraid_mon"]
    if um["parity_enabled"] or um["disk_enabled"]:
        scheduler.add_job(lambda: unraid_mon.run(_cfg()), IntervalTrigger(minutes=5),
                          id="unraid_mon", name="Unraid parity/disk monitor")

    dv = cfg.get("delivery") or {}
    if dv.get("quiet_enabled") or int(dv.get("batch_minutes") or 0) > 0 or db.outbox_all():
        from . import mailer
        scheduler.add_job(lambda: mailer.flush_outbox(_cfg()), IntervalTrigger(minutes=5),
                          id="outbox", name="Send held emails")
    if (cfg.get("bounces") or {}).get("imap_enabled"):
        from .jobs import bounces
        scheduler.add_job(lambda: bounces.run(_cfg()), IntervalTrigger(minutes=30),
                          id="bounce_check", name="Bounce mailbox check")

    if (cfg.get("mqtt") or {}).get("enabled"):
        from . import mqtt
        scheduler.add_job(lambda: mqtt.publish(_cfg()), IntervalTrigger(minutes=5),
                          id="mqtt", name="MQTT status publish")

    db.applog("info", f"Scheduler updated: {[j.id for j in scheduler.get_jobs()]}")


def start():
    scheduler.start()
    reschedule()


def jobs_summary():
    out = []
    for j in scheduler.get_jobs():
        out.append({"id": j.id, "name": j.name, "dt": j.next_run_time,
                    "sends": isinstance(j.trigger, CronTrigger),
                    "next_run": j.next_run_time.strftime("%Y-%m-%d %H:%M") if j.next_run_time else "—"})
    return sorted(out, key=lambda x: x["next_run"])
