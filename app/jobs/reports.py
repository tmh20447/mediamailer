"""Weekly admin report: pending requests, uptime, transcode summary."""
import time
from collections import Counter
from datetime import datetime

from .. import db, emailmeta, mailer
from ..instances import request_client, views
from ..integrations import shelfarr
from ..integrations.shelfarr import Shelfarr
from . import books, forgotten, stats
from .. import media as msrc


def _requests_section(cfg: dict) -> dict | None:
    o = request_client(cfg)
    if not o.configured:
        return None
    try:
        pending = o._get("/request", filter="pending", take=30, sort="added")
        counts = o._get("/request/count")
    except Exception:
        return None
    rows = []
    for r in pending.get("results", []):
        media = r.get("media", {})
        title = media.get("title") or f"tmdb:{media.get('tmdbId', '?')}"
        who = (r.get("requestedBy") or {}).get("displayName") or "?"
        rows.append({"cols": [title, who,
                              (r.get("createdAt") or "")[:10]]})
    return {
        "title": f"Pending requests ({counts.get('pending', len(rows))})",
        "headers": ["Title", "Requested by", "Date"],
        "rows": rows or [{"cols": ["No pending requests 🎉", "", ""]}],
        "footer": f"Totals — approved: {counts.get('approved', '?')}, available: {counts.get('available', '?')}, all-time: {counts.get('total', '?')}",
    }


def _book_requests_sections(cfg: dict) -> list[dict]:
    found = [(n, _book_requests_section(c)) for _i, n, c in views(cfg, "app", ["shelfarr"])]
    return [{**s, "title": f"{s['title']} · {n}" if n else s["title"]} for n, s in found if s]


def _book_requests_section(cfg: dict) -> dict | None:
    sc = cfg.get("shelfarr") or {}
    s = Shelfarr(sc.get("url", ""), sc.get("api_token", ""))
    if not s.configured:
        return None
    try:
        pending = s.open_requests(limit=30)
        counts = s.counts()
    except Exception:
        return None
    rows = []
    for r in pending:
        rows.append({"cols": [
            shelfarr.book_title(r),
            shelfarr.book_author(r),
            shelfarr.requested_by(r),
            shelfarr.status_label(r),
        ]})
    open_total = sum(counts.get(k, 0) for k in shelfarr.OPEN_STATUSES)
    return {
        "title": f"Open book requests ({open_total})",
        "headers": ["Book", "Author", "Requested by", "Status"],
        "rows": rows or [{"cols": ["No open book requests", "", "", ""]}],
        "footer": (f"Shelfarr totals \u2014 completed: {counts.get('completed', 0)}, "
                   f"failed: {counts.get('failed', 0)}, "
                   f"not found: {counts.get('not_found', 0)}"),
    }


def _book_library_section(cfg: dict) -> dict | None:
    """Totals from Audiobookshelf / Kavita / Bindery."""
    if not cfg.get("books", {}).get("in_report", True):
        return None
    data = books.totals(cfg)
    if not data.get("has_data"):
        return None
    rows = [{"cols": [s["name"], str(s["total"]), s["detail"]]}
            for s in data["sources"]]
    grand = sum(s["total"] for s in data["sources"])
    return {
        "title": f"Book libraries ({grand} items)",
        "headers": ["Source", "Items", "Detail"],
        "rows": rows,
        "footer": "",
    }


def _stats_sections(cfg: dict) -> list[dict]:
    """Forgotten / never-watched / leaderboard / growth / accountability."""
    sc = cfg.get("stats", {})
    if not sc.get("in_report", True):
        return []
    if not msrc.history_source(cfg).configured:
        return []

    limit = int(sc.get("list_limit") or 25)
    months = int(sc.get("forgotten_months") or 12)
    out = []

    try:
        acct = stats.request_accountability(
            cfg, days=int(sc.get("accountability_days") or 0) or None)
    except Exception:
        acct = None
    if acct and acct["totals"]["requests"]:
        t = acct["totals"]
        rows = [{"cols": [u["user"], str(u["requests"]), str(u["watched"]),
                          str(u["not_watched"]), f"{u['pct']}%"]}
                for u in acct["users"][:limit]]
        out.append({
            "title": f"Request accountability — {t['watched_by_requester']} of "
                     f"{t['requests']} requests actually watched by the requester "
                     f"({t['pct_requester']}%)",
            "headers": ["User", "Requested", "Watched", "Not watched", "Rate"],
            "rows": rows,
            "footer": (f"Watched by anyone: {t['watched_by_anyone']} "
                       f"({t['pct_anyone']}%) · never imported: {t['pending']}"),
        })

    try:
        reclaim = stats.reclaimable(
            cfg, months=months,
            min_age_days=int(sc.get("never_watched_min_age_days") or 30))
        forgotten_rows = stats.forgotten_media(cfg, months=months, limit=limit)
        never = stats.never_watched(
            cfg, min_age_days=int(sc.get("never_watched_min_age_days") or 30),
            limit=limit)
    except Exception:
        reclaim, forgotten_rows, never = None, [], []

    if forgotten_rows:
        out.append({
            "title": f"Forgotten — no plays in {months} months "
                     f"({reclaim['forgotten_count']} items, {reclaim['forgotten_human']})",
            "headers": ["Title", "Library", "Last played", "Size"],
            "rows": [{"cols": [r["title"], r["library"],
                               r["last_played_human"], r["size_human"]]}
                     for r in forgotten_rows],
            "footer": f"Purging forgotten + never-watched would free {reclaim['total_human']}.",
        })
    if never:
        out.append({
            "title": f"Never watched ({reclaim['never_count']} items, "
                     f"{reclaim['never_human']})",
            "headers": ["Title", "Library", "Added", "Size"],
            "rows": [{"cols": [r["title"], r["library"],
                               r["added_human"], r["size_human"]]}
                     for r in never],
            "footer": "",
        })

    try:
        board = stats.leaderboard(cfg, days=int(sc.get("leaderboard_days") or 30),
                                  limit=int(sc.get("leaderboard_limit") or 10))
    except Exception:
        board = None
    if board and board.get("users"):
        out.append({
            "title": f"Who watched the most (last {board['days']} days)",
            "headers": ["User", "Plays", "Watch time", "Transcodes"],
            "rows": [{"cols": [u["user"], str(u["plays"]), u["watch_time"],
                               f"{u['transcodes']} ({u['transcode_pct']}%)"]}
                     for u in board["users"]],
            "footer": ("Most played: "
                       + ", ".join(f"{t['title']} ({t['plays']})"
                                   for t in board.get("titles", [])[:3])),
        })

    try:
        growth_rows = stats.growth(cfg, weeks=int(sc.get("growth_weeks") or 12))
    except Exception:
        growth_rows = []
    if any(g["items"] for g in growth_rows):
        out.append({
            "title": "Library growth",
            "headers": ["Week of", "Items added", "Size"],
            "rows": [{"cols": [g["label"], str(g["items"]), g["size_human"]]}
                     for g in growth_rows],
            "footer": "",
        })

    return out


def _forgotten_section(cfg: dict) -> dict | None:
    """Reminder outcomes: did nudging people actually get them watching?"""
    fc = cfg.get("forgotten", {}) or {}
    if not fc.get("in_report", True):
        return None
    try:
        b = forgotten.per_user(cfg)
        s = forgotten.summary(cfg)
    except Exception:
        return None
    t = b.get("totals", {})
    if not t.get("requests"):
        return None
    rows = [{"cols": [u["user"], str(u["requests"]), str(u["watched"]),
                      str(u["not_watched"]), str(u["reminders"]),
                      f"{u['success_pct']}%"]}
            for u in b["users"][:25]]
    return {
        "title": (f"Forgotten requests — {t['watched']} of {t['requests']} watched "
                  f"by the person who asked ({t['pct']}%)"),
        "headers": ["User", "Requested", "Watched", "Not watched",
                    "Reminders", "Success"],
        "rows": rows,
        "footer": (f"Reminders sent: {t['reminders']} · watched after a reminder: "
                   f"{t['watched_after']} ({t['success_pct']}%) · "
                   f"queued: {s.get('pending', 0)} · unsubscribed: {s.get('optouts', 0)}"),
    }


def _uptime_section(cfg: dict, days: int = 7) -> dict | None:
    since = time.time() - days * 86400
    services = db.health_services(since)
    if not services:
        return None
    rows = []
    for svc in services:
        hist = db.health_history(svc, since)
        if not hist:
            continue
        total = len(hist)
        up = sum(1 for h in hist if h["is_up"])
        outages = sum(1 for i in range(1, total)
                      if hist[i - 1]["is_up"] and not hist[i]["is_up"])
        rows.append({"cols": [svc, f"{up / total * 100:.2f}%", str(outages)]})
    if not rows:
        return None
    return {"title": f"Uptime (last {days} days)",
            "headers": ["Service", "Uptime", "Outages"], "rows": rows}


def _kuma_section(cfg: dict) -> dict | None:
    """Uptime Kuma's own 24-hour view of every monitor on the status page."""
    from ..integrations import registry
    k = registry.client(cfg, "uptime_kuma")
    if not k.configured:
        return None
    try:
        ms = k.monitors()
    except Exception:  # noqa: BLE001
        return None
    if not ms:
        return None
    ms.sort(key=lambda m: (m["up"] is not False, m["uptime_24h"] if m["uptime_24h"] is not None else 101))
    rows = [{"cols": [m["name"], "Down" if m["up"] is False else ("Up" if m["up"] else "?"),
                      f"{m['uptime_24h']:.2f}%" if m["uptime_24h"] is not None else "—"]} for m in ms]
    down = sum(1 for m in ms if m["up"] is False)
    return {"title": "Uptime Kuma" + (f" — {down} down now" if down else " — all up"),
            "headers": ["Monitor", "Now", "Last 24h"], "rows": rows}


def _transcode_section(cfg: dict, days: int = 7) -> dict | None:
    t = msrc.history_source(cfg)
    if not t.configured:
        return None
    after = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    try:
        data = t._cmd("get_history", after=after, length=2000)
    except Exception:
        return None
    rows_raw = data.get("data", []) if isinstance(data, dict) else []
    per_user = Counter()
    titles = Counter()
    total = 0
    for r in rows_raw:
        if (r.get("transcode_decision") or "").lower() == "transcode":
            total += 1
            per_user[r.get("friendly_name") or r.get("user") or "?"] += 1
            titles[r.get("grandparent_title") or r.get("title") or "?"] += 1
    if total == 0:
        return {"title": f"Transcodes (last {days} days)", "headers": ["", "", ""],
                "rows": [{"cols": ["No transcoded streams — everyone direct-played 🎉", "", ""]}]}
    rows = [{"cols": [name, str(n), ""]} for name, n in per_user.most_common(8)]
    return {
        "title": f"Transcodes (last {days} days) — {total} transcoded streams",
        "headers": ["User", "Transcodes", ""],
        "rows": rows,
        "footer": "Most transcoded: " + ", ".join(f"{t2} ({n})" for t2, n in titles.most_common(3)),
    }


def run(cfg: dict, force: bool = False) -> dict:
    rc = cfg["admin_report"]
    if not rc["enabled"] and not force:
        return {"skipped": True}
    if not cfg["admin"]["admin_emails"]:
        return {"error": "No admin emails configured"}
    sections = []
    if rc.get("include_requests"):
        s = _requests_section(cfg)
        if s:
            sections.append(s)
    if rc.get("include_book_requests"):
        sections.extend(_book_requests_sections(cfg))
    if rc.get("include_uptime"):
        s = _uptime_section(cfg)
        if s:
            sections.append(s)
        s = _kuma_section(cfg)
        if s:
            sections.append(s)
    if rc.get("include_transcodes"):
        s = _transcode_section(cfg)
        if s:
            sections.append(s)
    s = _book_library_section(cfg)
    if s:
        sections.append(s)
    s = _forgotten_section(cfg)
    if s:
        sections.append(s)
    sections.extend(_stats_sections(cfg))
    if not sections:
        return {"error": "No report sections had data — check connections"}

    server_name = cfg.get("server_name", "Media Server")
    html = mailer.render(
        "report.html", server_name=server_name,
        theme=emailmeta.theme_for(cfg, "report"),
        report_title=emailmeta.text(cfg, "report", "title"),
        generated=datetime.now().strftime("%B %d, %Y"),
        sections=sections,
        footer_note="Admin report from MediaMailer.")
    subject = emailmeta.text(cfg, "report", "subject")
    sent = 0
    for email in cfg["admin"]["admin_emails"]:
        if mailer.send(cfg, "report", email, subject, html):
            sent += 1
    return {"sent": sent, "sections": len(sections)}
