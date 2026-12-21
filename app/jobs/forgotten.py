"""Forgotten-request reminders.

Somebody asked for a title, the server went and got it, and then they never
watched it.  This job finds those, nudges the person who asked, and then
tracks whether the nudge actually worked.

Design notes:

* A request only becomes a reminder candidate once the media has actually been
  imported (Overseerr fills in a Plex ratingKey at that point).  Nudging
  someone about something we never grabbed would be nonsense.
* "Watched" means the *requesting user* has a play for that rating key in
  Tautulli.  Someone else watching it does not let the requester off the hook.
* Reminders are staggered: at most one per user per `stagger_days`, oldest
  candidate first.  Twelve emails in one evening is how you get unsubscribes.
* Every send is recorded, and a later pass fills in `watched_ts` so the
  success rate is measured rather than assumed.
"""
import time

from .. import auth, db, emailmeta, mailer, userdir
from ..names import names
from ..integrations.overseerr import Overseerr
from .. import media as msrc
from ..integrations.tautulli import Tautulli
from . import stats


def _cfg_block(cfg: dict) -> dict:
    return cfg.get("forgotten", {}) or {}


def _plays_by_rating_key(t: Tautulli) -> dict:
    """rating_key -> {lowercased usernames who played it: earliest play ts}."""
    out: dict[str, dict] = {}
    try:
        rows = t.history(length=10000)
    except Exception:
        return out
    for h in rows:
        who = (h.get("friendly_name") or h.get("user") or "").strip().lower()
        try:
            when = float(h.get("stopped") or h.get("started") or 0)
        except (TypeError, ValueError):
            when = 0.0
        for key in stats.play_keys(h):
            slot = out.setdefault(key, {})
            if who and (who not in slot or when < slot[who]):
                slot[who] = when
    return out



def _people(cfg: dict) -> dict[str, list[str]]:
    """user name -> all of that person's names, when they differ between servers."""
    if len(msrc.server_views(cfg)) == 1 and not cfg.get("merges"):
        return {}
    return {n.lower(): [x.lower() for x in userdir.all_names(u)] for n, u in userdir.by_name(cfg).items()}


def _watched(plays: dict, key: str, username: str, people: dict):
    who = username.strip().lower()
    times = [plays.get(key, {}).get(n) for n in people.get(who, [who])]
    return min((t for t in times if t), default=None)


_TITLE_CACHE: dict = {}


def _lookup_title(o, t, key: str, media: dict) -> str:
    """Seerr's /request list has no title, so look it up (Tautulli, then Seerr)."""
    if key in _TITLE_CACHE:
        return _TITLE_CACHE[key]
    title = ""
    try:
        md = t._cmd("get_metadata", rating_key=key) or {}
        title = md.get("title") or md.get("grandparent_title") or ""
    except Exception:  # noqa: BLE001
        pass
    if not title and media.get("tmdbId"):
        kind = "tv" if media.get("mediaType") == "tv" else "movie"
        try:
            d = o._get(f"/{kind}/{media['tmdbId']}") or {}
            title = d.get("title") or d.get("name") or ""
        except Exception:  # noqa: BLE001
            pass
    _TITLE_CACHE[key] = title or "Unknown title"
    return _TITLE_CACHE[key]

def sync(cfg: dict) -> dict:
    """Refresh the candidate table from Overseerr + Tautulli.

    Safe to run often; it only inserts/updates rows, never emails.
    """
    fc = _cfg_block(cfg)
    from ..instances import request_client
    o = request_client(cfg)
    t = msrc.history_source(cfg)
    if not (o.configured and t.configured):
        return {"error": f"{names(cfg)['requests_or']} and {msrc.history_label(cfg)} must both be configured"}

    try:
        reqs = o.requests(limit=int(fc.get("scan_limit", 2000)))
    except Exception as e:  # noqa: BLE001
        return {"error": f"Reading requests failed: {e}"}

    plays = _plays_by_rating_key(t)
    people = _people(cfg)
    seen = 0
    for r in reqs:
        media = r.get("media") or {}
        key = stats.media_key(media)
        if not key:
            continue  # never imported — not a candidate
        by = r.get("requestedBy") or {}
        username = (by.get("plexUsername") or by.get("jellyfinUsername") or by.get("displayName")
                    or by.get("username") or "")
        if not username:
            continue
        title = (media.get("title") or r.get("title")
                 or media.get("originalTitle") or _lookup_title(o, t, key, media))
        watched_ts = _watched(plays, key, username, people)
        db.reminder_upsert(
            key, username,
            email=by.get("email") or "",
            title=title,
            media_type=media.get("mediaType") or "",
            requested_ts=stats._iso_epoch(r.get("createdAt")),
            added_ts=stats._iso_epoch(media.get("createdAt") or r.get("updatedAt")),
            **({"watched_ts": watched_ts} if watched_ts else {}),
        )
        seen += 1
    db.applog("info", f"Forgotten: synced {seen} request candidates")
    return {"synced": seen}


def due(cfg: dict) -> list[dict]:
    """Candidates eligible for a reminder right now, oldest first.

    Applies the age threshold, the per-user stagger, opt-outs, and the cap.
    """
    fc = _cfg_block(cfg)
    min_age = float(fc.get("min_age_days", 30)) * 86400
    stagger = float(fc.get("stagger_days", 7)) * 86400
    max_per_run = int(fc.get("max_per_run", 10))
    now = time.time()

    users = userdir.by_name(cfg)
    picked, used_users = [], set()

    for row in db.reminders_pending(limit=2000):
        uname = row["username"]
        u = users.get(uname)
        who = userdir.all_names(u) if u else [uname]
        if who[0] in used_users:
            continue                              # one per person per run
        added = row["added_ts"] or row["requested_ts"] or 0
        if not added or (now - added) < min_age:
            continue                              # not old enough yet
        if max(db.reminder_last_sent_for_user(n) for n in who) > now - stagger:
            continue                              # nudged too recently
        email = (u or {}).get("email") or row["email"] or ""
        if not email or db.reminder_opted_out(email):
            continue
        if u and (u.get("digest_optout") or not u.get("is_active", True)):
            continue
        picked.append({
            "id": row["id"], "rating_key": row["rating_key"], "username": uname,
            "email": email, "title": row["title"],
            "media_type": row["media_type"], "added_ts": added,
            "friendly_name": (u or {}).get("friendly_name") or uname,
        })
        used_users.add(who[0])
        if len(picked) >= max_per_run:
            break
    return picked


def upcoming(cfg: dict, limit: int = 50) -> list[dict]:
    """What would go out next, with an estimated send date per item.

    Mirrors the queue view: each user's next unwatched request is scheduled
    one stagger period after their last reminder, and the ones behind it queue
    up a stagger apart.
    """
    fc = _cfg_block(cfg)
    min_age = float(fc.get("min_age_days", 30)) * 86400
    stagger = float(fc.get("stagger_days", 7)) * 86400
    now = time.time()
    per_user_next: dict[str, float] = {}
    out = []
    for row in db.reminders_pending(limit=limit * 4):
        uname = row["username"]
        added = row["added_ts"] or row["requested_ts"] or 0
        eligible_at = (added + min_age) if added else now
        base = per_user_next.get(uname)
        if base is None:
            base = db.reminder_last_sent_for_user(uname) + stagger
        est = max(eligible_at, base, now)
        per_user_next[uname] = est + stagger
        out.append({
            "id": row["id"], "title": row["title"],
            "media_type": row["media_type"], "username": uname,
            "email": row["email"], "added_ts": added, "estimated_ts": est,
        })
    out.sort(key=lambda r: r["estimated_ts"])
    return out[:limit]


def run(cfg: dict, force: bool = False) -> dict:
    """Send the due reminders."""
    fc = _cfg_block(cfg)
    if not fc.get("enabled") and not force:
        return {"skipped": True}

    down = msrc.down_servers(cfg)
    if down:    # their plays are missing, so watched titles would look unwatched
        db.applog("warn", f"Forgotten reminders skipped: {', '.join(down)} not answering")
        return {"skipped": "server down", "down": down}
    sync(cfg)
    refresh_watched(cfg)

    batch = due(cfg)
    if not batch:
        return {"sent": 0, "note": "nothing due"}

    server_name = cfg.get("server_name", "Media Server")
    sent = 0
    for item in batch:
        html = mailer.render(
            "forgotten.html",
            server_name=server_name,
            theme=emailmeta.theme_for(cfg, "forgotten"),
            friendly_name=item["friendly_name"],
            title_text=fc.get("title", "Still want to watch this?"),
            intro=(fc.get("message", "") or "").replace("{friendly_name}", item["friendly_name"])
                  .replace("{server_name}", server_name),
            item_title=item["title"],
            media_type=(item["media_type"] or "").title(),
            waiting_days=int((time.time() - item["added_ts"]) / 86400) if item["added_ts"] else 0,
            prefs_url=auth.prefs_url(cfg, item["username"]),
            footer_note=f"You asked for this on {server_name}.",
        )
        subject = (fc.get("subject", "Your request is still waiting: {title}")
                   .replace("{title}", item["title"])
                   .replace("{server_name}", server_name))
        if mailer.send(cfg, "forgotten", item["email"], subject, html):
            db.reminder_mark_sent(item["rating_key"], item["username"])
            sent += 1
    db.applog("info", f"Forgotten reminders sent: {sent}")
    return {"sent": sent, "considered": len(batch)}


def refresh_watched(cfg: dict) -> dict:
    """Fill in watched_ts so 'watched after reminder' is measured, not guessed."""
    t = msrc.history_source(cfg)
    if not t.configured:
        return {"error": f"{msrc.history_label(cfg)} not configured"}
    plays = _plays_by_rating_key(t)
    people = _people(cfg)
    updated = 0
    for row in db.reminders_all(limit=5000):
        if row["watched_ts"]:
            continue
        when = _watched(plays, row["rating_key"], row["username"] or "", people)
        if when:
            db.reminder_mark_watched(row["rating_key"], row["username"], when)
            updated += 1
    return {"updated": updated}


def summary(cfg: dict) -> dict:
    """Everything the dashboard/report needs about reminders."""
    s = db.reminder_stats()
    s["pending"] = len(db.reminders_pending(limit=5000))
    s["optouts"] = len(db.reminder_optout_all())
    return s


# ------------------------------------------------------------------ breakdowns

def _status(row, min_age: float, now: float) -> str:
    """Per-item state, mirroring the queue view's vocabulary."""
    if row["watched_ts"]:
        return "Watched"
    if row["skipped"]:
        return "Skipped"
    if row["sent_ts"]:
        return "Reminded"
    added = row["added_ts"] or row["requested_ts"] or 0
    if added and (now - added) >= min_age:
        return "Due"
    return "Not due"


def per_user(cfg: dict, item_limit: int = 500) -> dict:
    """Per-user request/reminder breakdown plus each user's items.

    Shaped for the Stats page: a sidebar of users with a watched/requests
    ratio, and a detail panel with counters and an item table.
    """
    fc = _cfg_block(cfg)
    min_age = float(fc.get("min_age_days", 30)) * 86400
    now = time.time()

    users: dict[str, dict] = {}
    totals = {"requests": 0, "watched": 0, "not_watched": 0,
              "pending": 0, "skipped": 0, "reminders": 0, "watched_after": 0}

    who_is = userdir.one_name(cfg)
    for row in db.reminders_all(limit=20000):
        uname = who_is(row["username"] or "Unknown")
        u = users.setdefault(uname, {
            "user": uname, "email": row["email"] or "",
            "requests": 0, "watched": 0, "not_watched": 0, "pending": 0,
            "skipped": 0, "reminders": 0, "watched_after": 0, "items": [],
        })
        if row["email"] and not u["email"]:
            u["email"] = row["email"]

        st = _status(row, min_age, now)
        u["requests"] += 1
        totals["requests"] += 1
        if st == "Watched":
            u["watched"] += 1
            totals["watched"] += 1
        elif st == "Skipped":
            u["skipped"] += 1
            totals["skipped"] += 1
        elif st == "Not due":
            u["pending"] += 1
            totals["pending"] += 1
        else:                      # Due or Reminded, still unwatched
            u["not_watched"] += 1
            totals["not_watched"] += 1

        if row["sent_ts"]:
            u["reminders"] += 1
            totals["reminders"] += 1
            if row["watched_ts"] and row["watched_ts"] >= row["sent_ts"]:
                u["watched_after"] += 1
                totals["watched_after"] += 1

        if len(u["items"]) < item_limit:
            u["items"].append({
                "id": row["id"], "title": row["title"] or "Unknown title",
                "media_type": (row["media_type"] or "").title(),
                "status": st,
                "added_ts": row["added_ts"] or row["requested_ts"] or 0,
                "sent_ts": row["sent_ts"] or 0,
                "watched_ts": row["watched_ts"] or 0,
            })

    rows = []
    for u in users.values():
        u["items"].sort(key=lambda i: i["added_ts"], reverse=True)
        u["pct"] = round(100.0 * u["watched"] / u["requests"]) if u["requests"] else 0
        u["success_pct"] = (round(100.0 * u["watched_after"] / u["reminders"])
                            if u["reminders"] else 0)
        rows.append(u)
    rows.sort(key=lambda r: r["requests"], reverse=True)

    totals["pct"] = (round(100.0 * totals["watched"] / totals["requests"])
                     if totals["requests"] else 0)
    totals["success_pct"] = (round(100.0 * totals["watched_after"] / totals["reminders"])
                             if totals["reminders"] else 0)
    oldest = min((r["requested_ts"] or r["added_ts"] or 0)
                 for r in db.reminders_all(limit=20000)) if totals["requests"] else 0
    return {"users": rows, "totals": totals, "oldest_ts": oldest}
