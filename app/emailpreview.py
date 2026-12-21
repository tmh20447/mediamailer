"""Sample renders for the per-email editor (and test sends).

render_sample(cfg, eid) -> (subject, html) builds the exact email a real send
would produce, with made-up sample data, using whatever text/look is in cfg —
so the editor can preview unsaved changes by passing a modified cfg copy.
"""
from datetime import datetime

from . import emailmeta, mailer, media, posters
from .names import names

NAME = "Alex"


def render_sample(cfg: dict, eid: str) -> tuple[str, str]:
    e = emailmeta.catalog_entry(eid)
    if not e:
        raise KeyError(eid)
    sn = cfg.get("server_name", "Media Server")
    theme = emailmeta.theme_for(cfg, eid)
    app_name = names(cfg)["server"] or "Media server"

    def T(kind, key, **v):
        return emailmeta.text(cfg, kind, key, **v)

    if eid in ("outage_down", "outage_up"):
        which = eid.split("_")[1]
        svc = cfg.get("status_monitor", {}).get("external_name") or sn
        subject = T("outage", f"{which}_subject", name=svc)
        html = mailer.render(
            "outage.html", server_name=sn, theme=theme, headline=subject,
            message=T("outage", f"{which}_message", name=svc), recovered=which == "up",
            footer_note="Service status notice — you're receiving this because you have access to this server.")
        return subject, html

    if eid.startswith("request_"):
        code = eid[len("request_"):]
        issue, game = code.startswith("ISSUE_"), code.startswith("SOFTWARE_")
        media_title = "Hollow Knight" if game else "Dune: Part Two (2024)"
        headline = T("request", f"{code}_headline", media_title=media_title, user="Sam")
        subject = emailmeta.request_subject(cfg, code, headline=headline, media_title=media_title, user="Sam")
        info = {} if game else posters.details(cfg, "movie", 693134)   # Dune: Part Two
        html = mailer.render(
            "request.html", server_name=sn, theme=theme, headline=headline,
            media_title=media_title, status_label=headline, year="" if game else "2024",
            badge_color=emailmeta.BADGE.get(code),
            message=T("request", f"{code}_message", media_title=media_title, headline=headline, user="Sam"),
            quote="The audio drops out about 40 minutes in." if issue else "",
            poster=posters.cdn(cfg, info.get("poster", ""), "poster"),
            backdrop=posters.cdn(cfg, info.get("backdrop", ""), "backdrop"),
            media_url="https://requests.example.com/movie/693134", requested_by="" if issue else "Alex",
            extra=([{"name": "Issue", "value": "Audio"}, {"name": "Reported by", "value": "Alex"}] if issue
                   else [{"name": "Platform", "value": "Nintendo Switch"}] if game
                   else [{"name": "Requested", "value": "Nov 7, 2026"}]),
            action_label=(media.watch_label(cfg) if code == "MEDIA_AVAILABLE"
                          else "View issue" if issue else "View request"),
            footer_note=(f"You're receiving this because of an issue reported on {sn}." if issue
                         else f"You're receiving this because you made a request on {sn}."))
        return subject, html

    if eid in ("welcome", "goodbye"):
        subject = T(eid, "subject", friendly_name=NAME)
        html = mailer.render(
            f"{eid}.html", server_name=sn, theme=theme, friendly_name=NAME,
            title=T(eid, "title", friendly_name=NAME),
            message=T(eid, "message", friendly_name=NAME), prefs_url="#",
            footer_note=(f"You're receiving this because you were just given access to {sn}."
                         if eid == "welcome" else "Access notice."))
        return subject, html

    if eid == "inactivity":
        seen = "34 days ago (Sep 05, 2026)"
        subject = T("inactivity", "subject", friendly_name=NAME)
        html = mailer.render(
            "inactivity.html", server_name=sn, theme=theme, friendly_name=NAME,
            title=T("inactivity", "title", friendly_name=NAME),
            message=T("inactivity", "message", friendly_name=NAME, last_seen=seen),
            last_seen_human=seen,
            footer_note=f"You're receiving this because you have access to {sn}.")
        return subject, html

    if eid == "forgotten":
        item = "Oppenheimer (2023)"
        subject = T("forgotten", "subject", title=item, friendly_name=NAME)
        html = mailer.render(
            "forgotten.html", server_name=sn, theme=theme, friendly_name=NAME,
            title_text=T("forgotten", "title", title=item, friendly_name=NAME),
            intro=T("forgotten", "message", title=item, friendly_name=NAME),
            item_title=item, media_type="Movie", waiting_days=41, prefs_url="#",
            footer_note=f"You asked for this on {sn}.")
        return subject, html

    if eid == "new_episode":
        v = dict(friendly_name=NAME, show="Severance", ep_label="S2E5", ep_title="Trojan's Horse")
        subject = T("new_episode", "subject", **v)
        html = mailer.render(
            "new_episode.html", server_name=sn, theme=theme, friendly_name=NAME,
            show="Severance", ep_label="S2E5", ep_title="Trojan's Horse",
            title=T("new_episode", "title", **v), body=T("new_episode", "body", **v),
            summary="Mark and the team grapple with the fallout of a shocking discovery on the severed floor.",
            footer_note="You follow Severance — manage follows with your server admin.")
        return subject, html

    if eid == "new_book":
        v = dict(friendly_name=NAME, author="Brandon Sanderson", book="Wind and Truth")
        subject = T("new_book", "subject", **v)
        html = mailer.render(
            "new_book.html", server_name=sn, theme=theme, friendly_name=NAME,
            book_title="Wind and Truth", author="Brandon Sanderson",
            title=T("new_book", "title", **v), body=T("new_book", "body", **v),
            footer_note="You follow Brandon Sanderson — manage follows with your server admin.")
        return subject, html

    if eid == "calendar":
        subject = T("calendar", "subject")
        html = mailer.render(
            "calendar.html", server_name=sn, theme=theme, title=T("calendar", "title"),
            episodes=[{"show": "Severance", "ep": "S2E6", "title": "Attila", "date": "2026-10-12"},
                      {"show": "The Bear", "ep": "S4E3", "title": "Doors", "date": "2026-10-14"},
                      {"show": "Fallout", "ep": "S2E1", "title": "The Rules", "date": "2026-10-16"}],
            movies=[{"title": "Dune: Part Three", "year": 2026, "date": "2026-10-13"},
                    {"title": "The Batman Part II", "year": 2026, "date": "2026-10-15"}],
            prefs_url="#",
            footer_note="Weekly release calendar — what's coming to the server this week.")
        return subject, html

    if eid == "wrapped":
        v = dict(friendly_name=NAME, period="this month")
        subject = T("wrapped", "subject", **v)
        html = mailer.render(
            "wrapped.html", server_name=sn, theme=theme, friendly_name=NAME,
            title=T("wrapped", "title", **v), intro=T("wrapped", "intro", **v),
            period_label="this month",
            stats={"hours": 42.5, "plays": 87,
                   "top_shows": [("Severance", 12), ("The Bear", 9), ("Fallout", 6)],
                   "top_movies": [("Dune: Part Two", 2), ("Oppenheimer", 1)]},
            book_stats=None, prefs_url="#",
            footer_note="Your personal recap — only you receive these numbers.")
        return subject, html

    if eid == "report":
        subject = T("report", "subject")
        html = mailer.render(
            "report.html", server_name=sn, theme=theme, report_title=T("report", "title"),
            generated=datetime.now().strftime("%B %d, %Y"),
            sections=[{"title": "Pending requests (2)", "headers": ["Title", "Requested by", "Date"],
                       "rows": [{"cols": ["Dune: Part Three", "alex", "2026-10-08"]},
                                {"cols": ["Severance S2", "sam", "2026-10-09"]}],
                       "footer": "Totals — approved: 41, available: 38, all-time: 52"},
                      {"title": "Uptime (last 7 days)", "headers": ["Service", "Uptime", "Outages"],
                       "rows": [{"cols": ["public", "99.94%", "1"]}, {"cols": [app_name, "100.00%", "0"]}]}],
            footer_note="Admin report from MediaMailer.")
        return subject, html

    if eid == "admin_alert":
        headline = f"{app_name} appears to be DOWN ⚠️"
        subject = T("admin_alert", "subject", headline=headline)
        html = mailer.render(
            "admin_alert.html", server_name=sn, theme=theme, headline=headline,
            detail=f"{app_name} did not respond to a health check.", recovered=False,
            checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            footer_note="Admin alert from MediaMailer.")
        return subject, html

    raise KeyError(eid)
