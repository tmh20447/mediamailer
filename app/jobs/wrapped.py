"""Per-user 'wrapped' recap emails from watch history (Tautulli, Playback Reporting, Jellystat or Silo)."""
import time
from collections import Counter

from .. import auth, db, emailmeta, mailer, userdir
from .. import media as msrc
from ..integrations.tautulli import Tautulli
from . import books


def _user_stats(t: Tautulli, user_id, days: int) -> dict | None:
    after = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    try:
        data = t._cmd("get_history", user_id=user_id, after=after, length=2000)
    except Exception:
        return None
    rows = data.get("data", []) if isinstance(data, dict) else []
    if not rows:
        return None
    total_secs = 0
    plays = 0
    shows = Counter()
    movies = Counter()
    for r in rows:
        plays += 1
        try:
            total_secs += int(r.get("play_duration") or r.get("duration") or 0)
        except (TypeError, ValueError):
            pass
        if r.get("media_type") == "episode":
            shows[r.get("grandparent_title") or "?"] += 1
        elif r.get("media_type") == "movie":
            movies[r.get("title") or "?"] += 1
    return {
        "plays": plays,
        "hours": round(total_secs / 3600, 1),
        "top_shows": shows.most_common(3),
        "top_movies": movies.most_common(3),
    }


def run(cfg: dict, force: bool = False) -> dict:
    wc = cfg["wrapped"]
    if not wc["enabled"] and not force:
        return {"skipped": True}
    t = msrc.history_source(cfg)
    if not t.configured:
        return {"error": f"{msrc.history_label(cfg)} not configured"}
    days = 365 if wc["period"] == "yearly" else 30
    period_label = "this year" if days == 365 else "this month"
    server_name = cfg.get("server_name", "Media Server")

    try:
        id_map = {(u.get("username") or "").lower(): u.get("user_id") for u in t.users()}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{msrc.history_label(cfg)} users failed: {e}"}

    sent = 0
    for u in userdir.get_users(cfg):
        if not u["email"] or u.get("digest_optout") or not u.get("is_active", True):
            continue
        uids = [str(id_map[n.lower()]) for n in userdir.all_names(u) if id_map.get(n.lower()) is not None]
        if not uids:
            continue
        uid = ",".join(uids)
        stats = _user_stats(t, uid, days)
        book_stats = None
        if cfg.get("books", {}).get("in_wrapped", True):
            book_stats = books.user_recap(cfg, u["username"], u["email"],
                                          time.time() - days * 86400)
            if not book_stats.get("has_data"):
                book_stats = None
        # Send if they watched OR read — a books-only reader still gets a recap.
        if (not stats or stats["plays"] == 0) and not book_stats:
            continue
        if not stats:
            stats = {"plays": 0, "hours": 0, "top_shows": [], "top_movies": []}
        tvars = dict(friendly_name=u["friendly_name"], period=period_label)
        html = mailer.render(
            "wrapped.html", server_name=server_name,
            theme=emailmeta.theme_for(cfg, "wrapped"),
            friendly_name=u["friendly_name"],
            title=emailmeta.text(cfg, "wrapped", "title", **tvars),
            intro=emailmeta.text(cfg, "wrapped", "intro", **tvars),
            period_label=period_label, stats=stats, book_stats=book_stats,
            prefs_url=auth.prefs_url(cfg, u["username"]),
            footer_note="Your personal recap — only you receive these numbers.")
        subject = emailmeta.text(cfg, "wrapped", "subject", **tvars)
        if mailer.send(cfg, "wrapped", u["email"], subject, html):
            sent += 1
    db.applog("info", f"Wrapped recap sent to {sent} users")
    return {"sent": sent}
