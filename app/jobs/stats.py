"""Library statistics: forgotten media, never-watched, leaderboards, growth,
and request accountability.

Everything here is read-only and derived from Tautulli + Overseerr at call
time; nothing is written back to either.  Results are cached briefly because
`get_library_media_info` walks every item in a section and is slow on a large
library.

Request accountability answers the question Forgotten Movies exists to ask:
somebody asked for a title, we went and got it — did they ever actually watch
it?  A request counts as watched-by-requester only when the *requesting user*
has a play in Tautulli for that rating key.
"""
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta

from ..integrations.overseerr import Overseerr
from .. import media as msrc, userdir
from ..integrations.tautulli import Tautulli

CACHE_TTL = 900  # seconds — one refresh per 15 minutes is plenty for email jobs

_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key: str, builder):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    value = builder()
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _tautulli(cfg) -> Tautulli:
    return msrc.history_source(cfg)


def _overseerr(cfg) -> Overseerr:
    from ..instances import request_client
    return request_client(cfg)


def media_key(media: dict) -> str:
    """The id Seerr links a request to: Plex ratingKey, or the Jellyfin/Emby
    item id (compared without dashes, like the watch history rows)."""
    media = media or {}
    if media.get("ratingKey"):
        return str(media["ratingKey"])
    jf = media.get("jellyfinMediaId") or media.get("jellyfinMediaId4k") or ""
    return str(jf).replace("-", "").lower()


def play_keys(h: dict) -> list[str]:
    """Keys a play counts for: the item itself and, for an episode, its show."""
    return [str(k) for k in (h.get("rating_key"), h.get("grandparent_rating_key")) if k]


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def human_size(num_bytes) -> str:
    n = float(_int(num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(seconds) -> str:
    secs = _int(seconds)
    hours, rem = divmod(secs, 3600)
    mins = rem // 60
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


# ---------------------------------------------------------------- library rows

def _all_media(cfg, media_types=("movie", "show")) -> list[dict]:
    """Every item across the requested library types, with play metadata."""
    def build():
        t = _tautulli(cfg)
        if not t.configured:
            return []
        rows = []
        for lib in t.libraries():
            if lib.get("section_type") not in media_types:
                continue
            section = lib.get("section_id")
            try:
                items = t.library_media_info(section)
            except Exception:
                continue
            for it in items:
                it["_library"] = lib.get("section_name") or ""
                it["_section_type"] = lib.get("section_type") or ""
                rows.append(it)
        return rows

    return _cached(f"media:{','.join(media_types)}", build)


def forgotten_media(cfg, months: int = 12, limit: int = 50,
                    media_types=("movie", "show")) -> list[dict]:
    """Items nobody has played in `months`, biggest first.

    Items that have *never* been played are excluded here — they get their own
    list, because "watched once two years ago" and "never touched" are
    different problems.
    """
    cutoff = time.time() - months * 30 * 86400
    out = []
    for row in _all_media(cfg, media_types):
        last = _int(row.get("last_played"))
        if not last or last >= cutoff:
            continue
        out.append({
            "title": row.get("title") or "Untitled",
            "year": row.get("year") or "",
            "library": row.get("_library"),
            "media_type": row.get("media_type") or row.get("_section_type"),
            "last_played": last,
            "last_played_human": _ago(last),
            "play_count": _int(row.get("play_count")),
            "size": _int(row.get("file_size")),
            "size_human": human_size(row.get("file_size")),
            "rating_key": row.get("rating_key"),
        })
    out.sort(key=lambda r: r["size"], reverse=True)
    return out[:limit]


def never_watched(cfg, min_age_days: int = 30, limit: int = 50,
                  media_types=("movie", "show")) -> list[dict]:
    """Items that have never been played, and have been on the shelf long
    enough that nobody can claim they just arrived."""
    cutoff = time.time() - min_age_days * 86400
    out = []
    for row in _all_media(cfg, media_types):
        if _int(row.get("play_count")) or _int(row.get("last_played")):
            continue
        added = _int(row.get("added_at"))
        if added and added > cutoff:
            continue
        out.append({
            "title": row.get("title") or "Untitled",
            "year": row.get("year") or "",
            "library": row.get("_library"),
            "media_type": row.get("media_type") or row.get("_section_type"),
            "added_at": added,
            "added_human": _ago(added),
            "size": _int(row.get("file_size")),
            "size_human": human_size(row.get("file_size")),
            "rating_key": row.get("rating_key"),
        })
    out.sort(key=lambda r: r["size"], reverse=True)
    return out[:limit]


def reclaimable(cfg, months: int = 12, min_age_days: int = 30) -> dict:
    """Headline numbers for the admin report: how much space the forgotten and
    never-watched lists are sitting on."""
    forgotten = forgotten_media(cfg, months=months, limit=100000)
    never = never_watched(cfg, min_age_days=min_age_days, limit=100000)
    f_bytes = sum(r["size"] for r in forgotten)
    n_bytes = sum(r["size"] for r in never)
    return {
        "forgotten_count": len(forgotten),
        "forgotten_bytes": f_bytes,
        "forgotten_human": human_size(f_bytes),
        "never_count": len(never),
        "never_bytes": n_bytes,
        "never_human": human_size(n_bytes),
        "total_human": human_size(f_bytes + n_bytes),
    }


# ---------------------------------------------------------------- leaderboards

def leaderboard(cfg, days: int = 30, limit: int = 20) -> dict:
    """Per-user watch totals plus the most-played titles for the window."""
    def build():
        t = _tautulli(cfg)
        if not t.configured:
            return {"users": [], "titles": [], "days": days}
        after = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        try:
            rows = t.history(length=5000, after=after)
        except Exception:
            return {"users": [], "titles": [], "days": days}

        who_is = userdir.one_name(cfg)
        users = defaultdict(lambda: {"plays": 0, "seconds": 0, "transcodes": 0})
        titles = defaultdict(int)
        for r in rows:
            who = who_is(r.get("friendly_name"), r.get("user"))
            u = users[who]
            u["plays"] += 1
            u["seconds"] += _int(r.get("duration"))
            if (r.get("transcode_decision") or "").lower() == "transcode":
                u["transcodes"] += 1
            title = r.get("full_title") or r.get("title")
            if title:
                titles[title] += 1

        user_rows = [{
            "user": name,
            "plays": v["plays"],
            "seconds": v["seconds"],
            "watch_time": human_duration(v["seconds"]),
            "transcodes": v["transcodes"],
            "transcode_pct": round(100.0 * v["transcodes"] / v["plays"]) if v["plays"] else 0,
        } for name, v in users.items()]
        user_rows.sort(key=lambda r: r["seconds"], reverse=True)

        title_rows = [{"title": k, "plays": v} for k, v in titles.items()]
        title_rows.sort(key=lambda r: r["plays"], reverse=True)

        return {"users": user_rows[:limit], "titles": title_rows[:limit], "days": days}

    return _cached(f"leaderboard:{days}:{limit}", build)


# ---------------------------------------------------------------------- growth

def growth(cfg, weeks: int = 12, media_types=("movie", "show")) -> list[dict]:
    """Items and bytes added per week, oldest bucket first."""
    def build():
        rows = _all_media(cfg, media_types)
        if not rows:
            return []
        now = datetime.now()
        buckets: dict[str, dict] = {}
        for i in range(weeks):
            start = now - timedelta(weeks=weeks - 1 - i)
            key = start.strftime("%Y-W%V")
            buckets[key] = {"week": key,
                            "label": start.strftime("%b %d"),
                            "items": 0, "bytes": 0}
        cutoff = (now - timedelta(weeks=weeks)).timestamp()
        for r in rows:
            added = _int(r.get("added_at"))
            if not added or added < cutoff:
                continue
            key = datetime.fromtimestamp(added).strftime("%Y-W%V")
            b = buckets.get(key)
            if b:
                b["items"] += 1
                b["bytes"] += _int(r.get("file_size"))
        out = list(buckets.values())
        for b in out:
            b["size_human"] = human_size(b["bytes"])
        return out

    return _cached(f"growth:{weeks}", build)


# ------------------------------------------------------- request accountability

def request_accountability(cfg, days: int | None = None,
                           limit: int = 2000) -> dict:
    """Did the people who requested things ever watch them?

    Matching is done on Plex rating keys: Overseerr records the rating key on
    the media object once the item has been imported, and Tautulli's history
    rows carry the same key.  Requests whose media never got imported are
    counted as 'pending' rather than 'not watched' — nobody can watch a title
    that was never grabbed.
    """
    def build():
        o, t = _overseerr(cfg), _tautulli(cfg)
        if not (o.configured and t.configured):
            return _empty_accountability()

        try:
            reqs = o.requests(limit=limit)
        except Exception:
            return _empty_accountability()

        # rating_key -> set of users who played it
        try:
            hist = t.history(length=10000)
        except Exception:
            hist = []
        who_is = userdir.one_name(cfg)
        played_by: dict[str, set] = defaultdict(set)
        for h in hist:
            who = who_is(h.get("friendly_name"), h.get("user")).lower()
            for key in play_keys(h):
                played_by[key].add(who)

        cutoff = time.time() - days * 86400 if days else 0
        per_user: dict[str, dict] = defaultdict(
            lambda: {"requests": 0, "watched": 0, "not_watched": 0,
                     "pending": 0, "email": "", "items": []})
        totals = {"requests": 0, "watched_by_requester": 0,
                  "watched_by_anyone": 0, "not_watched": 0, "pending": 0}

        for r in reqs:
            created = _iso_epoch(r.get("createdAt"))
            if cutoff and created < cutoff:
                continue
            media = r.get("media") or {}
            key = media_key(media)
            by = r.get("requestedBy") or {}
            who = who_is(by.get("plexUsername"), by.get("jellyfinUsername"), by.get("displayName"), by.get("username"))
            slot = per_user[who]
            slot["email"] = by.get("email") or slot["email"]
            slot["requests"] += 1
            totals["requests"] += 1

            if not key:
                slot["pending"] += 1
                totals["pending"] += 1
                status = "pending"
            else:
                watchers = played_by.get(key, set())
                if who.lower() in watchers:
                    slot["watched"] += 1
                    totals["watched_by_requester"] += 1
                    totals["watched_by_anyone"] += 1
                    status = "watched"
                elif watchers:
                    slot["not_watched"] += 1
                    totals["watched_by_anyone"] += 1
                    totals["not_watched"] += 1
                    status = "watched by someone else"
                else:
                    slot["not_watched"] += 1
                    totals["not_watched"] += 1
                    status = "not watched"

            slot["items"].append({
                "title": (media.get("title") or r.get("title")
                          or _media_title(media) or "Unknown title"),
                "media_type": media.get("mediaType") or "",
                "status": status,
                "requested_at": created,
                "requested_human": _ago(created),
            })

        users = []
        for name, v in per_user.items():
            done = v["watched"]
            users.append({
                "user": name,
                "email": v["email"],
                "requests": v["requests"],
                "watched": done,
                "not_watched": v["not_watched"],
                "pending": v["pending"],
                "pct": round(100.0 * done / v["requests"]) if v["requests"] else 0,
                "items": sorted(v["items"],
                                key=lambda i: i["requested_at"], reverse=True),
            })
        users.sort(key=lambda r: r["requests"], reverse=True)

        totals["pct_requester"] = (
            round(100.0 * totals["watched_by_requester"] / totals["requests"])
            if totals["requests"] else 0)
        totals["pct_anyone"] = (
            round(100.0 * totals["watched_by_anyone"] / totals["requests"])
            if totals["requests"] else 0)
        return {"totals": totals, "users": users, "days": days}

    return _cached(f"accountability:{days}:{limit}", build)


def _empty_accountability() -> dict:
    return {"totals": {"requests": 0, "watched_by_requester": 0,
                       "watched_by_anyone": 0, "not_watched": 0,
                       "pending": 0, "pct_requester": 0, "pct_anyone": 0},
            "users": [], "days": None}


def _media_title(media: dict) -> str:
    for key in ("originalTitle", "name"):
        if media.get(key):
            return media[key]
    return ""


# --------------------------------------------------------------------- helpers

def _iso_epoch(value) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _ago(epoch) -> str:
    ts = _int(epoch)
    if not ts:
        return "never"
    delta = time.time() - ts
    if delta < 0:
        return "just now"
    days = int(delta // 86400)
    if days < 1:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    months = days // 30
    if months < 24:
        return f"{months} month{'s' if months != 1 else ''} ago"
    return f"{months // 12} years ago"


def summary(cfg) -> dict:
    """Everything the admin report needs, in one call."""
    st = cfg.get("stats", {})
    return {
        "reclaimable": reclaimable(
            cfg,
            months=_int(st.get("forgotten_months"), 12),
            min_age_days=_int(st.get("never_watched_min_age_days"), 30)),
        "leaderboard": leaderboard(cfg, days=_int(st.get("leaderboard_days"), 30),
                                   limit=_int(st.get("leaderboard_limit"), 10)),
        "growth": growth(cfg, weeks=_int(st.get("growth_weeks"), 12)),
        "accountability": request_accountability(
            cfg, days=_int(st.get("accountability_days"), 0) or None),
    }
