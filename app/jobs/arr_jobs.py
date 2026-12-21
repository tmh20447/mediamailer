"""Sonarr/Radarr: weekly 'coming this week' calendar email + failed-download alerts."""
from datetime import datetime

from .. import auth, db, emailmeta, mailer, userdir
from ..integrations.arr import Arr


def _clients(cfg: dict) -> tuple[Arr, Arr]:
    a = cfg["arr"]
    return (Arr(a["sonarr_url"], a["sonarr_api_key"]),
            Arr(a["radarr_url"], a["radarr_api_key"]))


def calendar_run(cfg: dict, force: bool = False) -> dict:
    a = cfg["arr"]
    if not a["calendar_enabled"] and not force:
        return {"skipped": True}
    sonarr, radarr = _clients(cfg)
    episodes, movies = [], []

    if sonarr.configured:
        for e in sonarr.calendar(7):
            series = (e.get("series") or {}).get("title") or e.get("title", "?")
            air = (e.get("airDateUtc") or e.get("airDate") or "")[:10]
            episodes.append({
                "show": series,
                "ep": f"S{e.get('seasonNumber', '?')}E{e.get('episodeNumber', '?')}",
                "title": e.get("title", ""),
                "date": air,
            })
    if radarr.configured:
        for m in radarr.calendar(7):
            date = (m.get("digitalRelease") or m.get("physicalRelease")
                    or m.get("inCinemas") or "")[:10]
            movies.append({"title": m.get("title", "?"), "year": m.get("year"),
                           "date": date})
    if not episodes and not movies:
        return {"ok": False, "message": "Nothing on the calendar for the next 7 days (or Sonarr/Radarr not configured)."}

    episodes.sort(key=lambda x: x["date"])
    movies.sort(key=lambda x: x["date"])
    server_name = cfg.get("server_name", "Media Server")

    cal_subject = emailmeta.text(cfg, "calendar", "subject")
    cal_title = emailmeta.text(cfg, "calendar", "title")

    def render_for(uname):
        return mailer.render(
            "calendar.html", server_name=server_name,
            theme=emailmeta.theme_for(cfg, "calendar"),
            title=cal_title,
            episodes=episodes[:40], movies=movies[:20],
            prefs_url=auth.prefs_url(cfg, uname),
            footer_note="Weekly release calendar — what's coming to the server this week.")

    if a["calendar_recipients_mode"] == "custom":
        recips = [(e.strip(), None) for e in a["calendar_custom"] if e.strip()]
    else:
        recips = [(u["email"], u["username"]) for u in userdir.get_users(cfg)
                  if u["email"] and not u["digest_optout"]
                  and not u.get("calendar_optout") and u.get("is_active", True)]
    sent = 0
    for email, uname in recips:
        if mailer.send(cfg, "calendar", email, cal_subject, render_for(uname)):
            sent += 1
    db.applog("info", f"Release calendar sent to {sent}/{len(recips)}")
    return {"ok": sent > 0, "message": f"Calendar sent to {sent} of {len(recips)} recipients."}


def failed_check(cfg: dict) -> dict:
    if not cfg["arr"]["failed_alerts"]:
        return {"skipped": True}
    if not cfg["admin"]["admin_emails"]:
        return {"skipped": "no admin emails"}
    sonarr, radarr = _clients(cfg)
    problems = []
    for name, client in (("Sonarr", sonarr), ("Radarr", radarr)):
        if client.configured:
            for p in client.queue_problems():
                p["source"] = name
                problems.append(p)
    fresh = [p for p in problems
             if not db.was_notified("arr_fail", f"{p['source']}:{p['id']}")]
    if not fresh:
        return {"problems": len(problems), "new": 0}

    server_name = cfg.get("server_name", "Media Server")
    # build the HTML list as Markup so Jinja's autoescape keeps the tags but still escapes titles
    from markupsafe import Markup
    detail = Markup("<br>").join(
        Markup("<strong>{}</strong>: {} &mdash; {}").format(p['source'], p['title'], p['status'])
        + (Markup("<br><span style='color:#9ca3af'>{}</span>").format(p['detail']) if p['detail'] else Markup(""))
        for p in fresh[:15])
    html = mailer.render(
        "admin_alert.html", server_name=server_name,
        theme=emailmeta.theme_for(cfg, "admin_alert"),
        headline=f"{len(fresh)} download problem{'s' if len(fresh) != 1 else ''} ⚠️",
        detail=detail, recovered=False,
        checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        footer_note="Download queue alert from MediaMailer.")
    for email in cfg["admin"]["admin_emails"]:
        mailer.send(cfg, "admin", email,
                    f"[{server_name}] Download problems ({len(fresh)})", html)
    for p in fresh:
        db.mark_notified("arr_fail", f"{p['source']}:{p['id']}")
    return {"problems": len(problems), "new": len(fresh)}
