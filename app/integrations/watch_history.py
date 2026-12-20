"""Watch history for Jellyfin, Emby and Silo: the Tautulli-style data behind
stats, Wrapped recaps, inactivity, personal digests and "forgotten" reminders.

Tautulli only knows Plex. These providers fill the same role on the other
servers and return rows shaped like Tautulli's, so the jobs don't care which
one is behind them:

* ``playback_reporting``: the Playback Reporting plugin. A free plugin on
  Jellyfin; on Emby it ships with the server. Read through the media server's
  own URL and API key, so it needs no extra settings.
* ``jellystat``: Jellystat (Jellyfin, or Emby in its Emby mode). Its own URL and API key.
* ``silo``: Silo's built-in playback history (native API, ``sa_`` key with the
  ``admin:monitor:read`` scope or an admin key).

Every provider answers the subset of Tautulli that the jobs use: ``users``,
``users_table``, ``history``, ``home_stats``, ``libraries``,
``library_media_info``, ``recently_added`` and a small ``_cmd`` shim for the
places that call Tautulli commands by name.
"""
from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

import httpx

from .jellyfin import Jellyfin, _epoch

PROVIDERS = {
    "playback_reporting": "Playback Reporting",
    "jellystat": "Jellystat",
    "silo": "Silo",
}


def _norm_id(value) -> str:
    """Jellyfin/Seerr ids come dashed or not; compare them without dashes."""
    return str(value or "").replace("-", "").lower()


def _after_epoch(after) -> float:
    """Tautulli's ``after`` is "YYYY-MM-DD" (local day)."""
    if not after:
        return 0.0
    try:
        return time.mktime(time.strptime(str(after)[:10], "%Y-%m-%d"))
    except ValueError:
        return 0.0


def _decision(method: str) -> str:
    m = (method or "").lower()
    if m.startswith("transcode"):
        return "transcode"
    if "stream" in m or m == "remux":
        return "copy"
    return "direct play"


def _row(*, user: str, user_id: str = "", rating_key: str, title: str,
         media_type: str, show: str = "", season=None, episode=None,
         stopped: float, duration: float, percent: int | None = None,
         method: str = "", platform: str = "", player: str = "") -> dict:
    """One play, in the shape of a Tautulli get_history row."""
    secs = int(duration or 0)
    if media_type == "episode" and show:
        se = ""
        if season is not None and episode is not None:
            try:
                se = f" - S{int(season):02d}E{int(episode):02d}"
            except (TypeError, ValueError):
                se = ""
        full = f"{show}{se} - {title}"
    else:
        full = title
    return {
        "user": user, "friendly_name": user, "user_id": user_id or user,
        "rating_key": _norm_id(rating_key), "grandparent_rating_key": "",
        "title": title, "full_title": full,
        "grandparent_title": show if media_type == "episode" else "",
        "parent_media_index": season, "media_index": episode,
        "media_type": media_type, "duration": secs, "play_duration": secs,
        "started": int(stopped - secs) if stopped else 0, "stopped": int(stopped),
        "date": int(stopped), "percent_complete": percent if percent is not None else 0,
        "transcode_decision": _decision(method), "platform": platform, "player": player,
    }


class HistoryProvider:
    """Base class: everything except fetching the raw plays is shared."""

    label = "Watch history"

    def __init__(self, server: Jellyfin | None = None, timeout: float = 20.0):
        self.server = server
        self.timeout = timeout
        self._cache: tuple[float, list[dict]] | None = None

    # ---- to implement
    @property
    def configured(self) -> bool:  # pragma: no cover - overridden
        return False

    def ping(self) -> bool:  # pragma: no cover - overridden
        return False

    def _fetch(self, since: float) -> list[dict]:  # pragma: no cover - overridden
        """Plays that ended at or after ``since`` (epoch), as _row() dicts."""
        return []

    # ---- shared
    def plays(self, since: float = 0.0) -> list[dict]:
        """Newest first. Cached for a minute: one job asks several times."""
        now = time.time()
        if self._cache and now - self._cache[0] < 60:
            rows = self._cache[1]
        else:
            rows = self._fetch(0.0)
            rows.sort(key=lambda r: r["stopped"], reverse=True)
            self._cache = (now, rows)
        return [r for r in rows if r["stopped"] >= since] if since else list(rows)

    def users(self) -> list[dict]:
        if self.server and self.server.configured:
            return self.server.users()
        names = sorted({r["user"] for r in self.plays() if r["user"]})
        return [{"username": n, "friendly_name": n, "email": "", "is_active": True,
                 "user_id": n} for n in names]

    def users_table(self) -> list[dict]:
        base = self.server.users_table() if self.server and self.server.configured else [
            {"username": u["username"], "friendly_name": u["friendly_name"], "last_seen": 0}
            for u in self.users()]
        per = defaultdict(lambda: {"plays": 0, "duration": 0, "last": 0, "title": ""})
        for r in self.plays():
            p = per[r["user"].lower()]
            p["plays"] += 1
            p["duration"] += r["duration"]
            if r["stopped"] > p["last"]:
                p["last"], p["title"] = r["stopped"], r["full_title"]
        out = []
        for u in base:
            p = per.get((u.get("username") or "").lower())
            row = dict(u)
            if p:
                row.update(plays=p["plays"], duration=p["duration"], last_played=p["title"],
                           last_seen=max(int(row.get("last_seen") or 0), int(p["last"])))
            out.append(row)
        return out

    def _user_match(self, user_id) -> set[str]:
        """history(user_id=...) may get a server user id or a username."""
        want = str(user_id).lower()
        names = {want}
        for u in self.users():
            if _norm_id(u.get("user_id")) == _norm_id(user_id):
                names.add((u.get("username") or "").lower())
        return names

    def history(self, length: int = 1000, start: int = 0, user_id=None, user=None,
                after=None, media_type=None, **_):
        rows = self.plays(_after_epoch(after))
        if user_id not in (None, ""):
            names = self._user_match(user_id)
            rows = [r for r in rows if r["user"].lower() in names]
        if user:
            rows = [r for r in rows if r["user"].lower() == str(user).lower()]
        if media_type:
            rows = [r for r in rows if r["media_type"] == media_type]
        return rows[int(start):int(start) + int(length)]

    def home_stats(self, time_range: int = 30, stats_count: int = 10, **_):
        """Tautulli get_home_stats ids that the digest shows."""
        rows = self.plays(time.time() - int(time_range) * 86400)
        movies, shows, music, users, platforms = Counter(), Counter(), Counter(), Counter(), Counter()
        for r in rows:
            if r["media_type"] == "movie":
                movies[r["title"]] += 1
            elif r["media_type"] == "episode":
                shows[r["grandparent_title"] or r["title"]] += 1
            elif r["media_type"] == "track":
                music[r["grandparent_title"] or r["title"]] += 1
            users[r["user"]] += 1
            platforms[r["platform"] or r["player"] or "Unknown"] += 1
        n = int(stats_count)

        def block(sid, counter, key):
            return {"stat_id": sid, "rows": [{key: k, "title": k, "total_plays": v}
                                             for k, v in counter.most_common(n)]}
        return [block("top_movies", movies, "title"), block("top_tv", shows, "title"),
                block("top_music", music, "title"), block("top_users", users, "friendly_name"),
                block("top_platforms", platforms, "platform")]

    # Library data comes from the media server, play data from history.
    def libraries(self) -> list[dict]:
        if not (self.server and self.server.configured):
            return []
        try:
            libs = self.server.library_counts()
        except Exception:  # noqa: BLE001 - an unreachable server means "no libraries"
            return []
        return [{**lib, "section_id": lib.get("section_id") or lib.get("section_name")} for lib in libs]

    def recently_added(self, count: int = 50):
        return self.server.recently_added(count) if self.server and self.server.configured else []

    def library_media_info(self, section_id, length: int = 5000, **_):
        if not (self.server and self.server.configured):
            return []
        items = self.server.library_items(section_id, limit=length)
        stats: dict[str, dict] = {}
        for r in self.plays():
            # By id, and by title as a fallback: Silo's history uses its own
            # item ids, not the ones its Jellyfin-compatible API hands out.
            show = r.get("grandparent_title") if r["media_type"] == "episode" else ""
            keys = (r["rating_key"], r.get("grandparent_rating_key") or "",
                    "t:" + (show or r["title"]).strip().lower())
            for key in keys:
                if not key or key == "t:":
                    continue
                s = stats.setdefault(key, {"play_count": 0, "last_played": 0})
                s["play_count"] += 1
                s["last_played"] = max(s["last_played"], r["stopped"])
        for it in items:
            s = (stats.get(_norm_id(it["rating_key"]))
                 or stats.get("t:" + str(it.get("title") or "").strip().lower()))
            if s:
                it.update(play_count=s["play_count"], last_played=int(s["last_played"]))
        return items

    def activity(self):
        return self.server.activity() if self.server and self.server.configured else {"sessions": []}

    def image_url(self, thumb: str, width: int = 300, height: int = 450) -> str:
        return self.server.image_url(thumb, width, height) if self.server else ""

    def _cmd(self, cmd: str, **params):
        """The Tautulli commands the jobs call by name."""
        if cmd == "get_history":
            return {"data": self.history(**params)}
        if cmd == "get_home_stats":
            return self.home_stats(params.get("time_range", 30), params.get("stats_count", 10))
        if cmd in ("status", "refresh_users_list"):
            return {}
        if cmd == "get_metadata":
            return {}
        raise RuntimeError(f"{self.label} has no equivalent of Tautulli {cmd}")


class PlaybackReporting(HistoryProvider):
    """Jellyfin's Playback Reporting plugin / Emby's built-in Playback Reporting."""

    label = "Playback Reporting"

    @property
    def configured(self) -> bool:
        return bool(self.server and self.server.configured)

    def _query(self, sql: str) -> list[dict]:
        r = httpx.post(f"{self.server.base}/user_usage_stats/submit_custom_query",
                       headers=self.server._headers(), timeout=self.timeout,
                       json={"CustomQueryString": sql, "ReplaceUserId": True})
        r.raise_for_status()
        data = r.json() if r.content else {}
        cols = data.get("colums") or data.get("columns") or []
        if data.get("message") and not data.get("results"):
            raise RuntimeError(f"Playback Reporting: {data['message']}")
        return [dict(zip(cols, row)) for row in data.get("results") or []]

    def ping(self) -> bool:
        try:
            self._query("SELECT COUNT(*) AS n FROM PlaybackActivity")
            return True
        except Exception:  # noqa: BLE001
            return False

    # The plugin writes "Show - s01e02 - Title" (lower-case s/e). Match the first
    # marker so an episode title that itself contains " - S01E02 - " stays whole.
    _EP = re.compile(r"^(?P<show>.*?) - s(?P<s>\d+)e(?P<e>\d+) - (?P<title>.*)$")

    def _fetch(self, since: float) -> list[dict]:
        sql = ("SELECT DateCreated, UserId, ItemId, ItemType, ItemName, PlaybackMethod, "
               "ClientName, DeviceName, PlayDuration FROM PlaybackActivity")
        if since:
            day = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            sql += f" WHERE DateCreated >= '{day}'"
        sql += " ORDER BY DateCreated DESC LIMIT 20000"
        out = []
        for p in self._query(sql):
            name, itype = p.get("ItemName") or "", (p.get("ItemType") or "").lower()
            show = season = episode = None
            title = name
            if itype == "episode":
                m = self._EP.match(name)
                if m:
                    show, season, episode, title = m["show"], int(m["s"]), int(m["e"]), m["title"]
            mtype = {"movie": "movie", "episode": "episode", "audio": "track"}.get(itype, itype or "movie")
            started = _epoch(str(p.get("DateCreated") or "").replace(" ", "T"))
            dur = int(p.get("PlayDuration") or 0)
            out.append(_row(user=p.get("UserName") or p.get("UserId") or "", rating_key=p.get("ItemId"),
                            title=title, media_type=mtype, show=show or "", season=season,
                            episode=episode, stopped=started + dur, duration=dur,
                            method=p.get("PlaybackMethod") or "", platform=p.get("ClientName") or "",
                            player=p.get("DeviceName") or ""))
        return out


class Jellystat(HistoryProvider):
    """Jellystat (Jellyfin statistics), read with an API key from its settings."""

    label = "Jellystat"

    def __init__(self, url: str, api_key: str, server: Jellyfin | None = None, timeout: float = 30.0):
        super().__init__(server, timeout)
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _get(self, path: str, **params):
        r = httpx.get(f"{self.base}{path}", headers={"x-api-token": self.api_key},
                      params=params, timeout=self.timeout)
        r.raise_for_status()
        return r.json() if r.content else {}

    def ping(self) -> bool:
        try:
            self._get("/api/getHistory", size=1, page=1)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _fetch(self, since: float) -> list[dict]:
        import json
        params = {"size": 500, "sort": "ActivityDateInserted", "desc": "true"}
        if since:
            params["filters"] = json.dumps([{
                "field": "ActivityDateInserted",
                "min": datetime.fromtimestamp(since, timezone.utc).isoformat().replace("+00:00", "Z"),
                "max": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}])
        seen, out, page = set(), [], 1
        while page <= 200:
            data = self._get("/api/getHistory", page=page, **params)
            groups = data.get("results") or []
            for g in groups:
                for a in g.get("results") or [g]:
                    aid = a.get("Id") or (a.get("ActivityDateInserted"), a.get("UserId"), a.get("NowPlayingItemId"))
                    if aid in seen:
                        continue
                    seen.add(aid)
                    out.append(self._shape(a))
            if page >= int(data.get("pages") or 1) or not groups:
                break
            page += 1
        return out

    def _shape(self, a: dict) -> dict:
        is_ep = bool(a.get("SeriesName"))
        ended = _epoch(a.get("ActivityDateInserted") or "")
        dur = int(a.get("PlaybackDuration") or 0)
        key = a.get("EpisodeId") if is_ep and a.get("EpisodeId") else a.get("NowPlayingItemId")
        row = _row(user=a.get("UserName") or "", user_id=a.get("UserId") or "", rating_key=key,
                   title=a.get("NowPlayingItemName") or "", media_type="episode" if is_ep else "movie",
                   show=a.get("SeriesName") or "", season=a.get("SeasonNumber"),
                   episode=a.get("EpisodeNumber"), stopped=ended, duration=dur,
                   method=a.get("PlayMethod") or "", platform=a.get("Client") or "",
                   player=a.get("DeviceName") or "")
        if is_ep:
            row["grandparent_rating_key"] = _norm_id(a.get("NowPlayingItemId"))
        return row


class Silo(HistoryProvider):
    """Silo's own playback history (``/api/v2/admin/playback-history``)."""

    label = "Silo"

    def __init__(self, url: str, api_key: str, server: Jellyfin | None = None, timeout: float = 20.0):
        super().__init__(server, timeout)
        self.base = (url or "").rstrip("/")
        if self.base.endswith("/api/v2"):
            self.base = self.base[:-7]
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _get(self, path: str, **params):
        r = httpx.get(f"{self.base}/api/v2{path}", params=params, timeout=self.timeout,
                      headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"})
        r.raise_for_status()
        return r.json() if r.content else {}

    def ping(self) -> bool:
        try:
            return bool(self._get("/admin/playback-history/capabilities").get("available", True))
        except Exception:  # noqa: BLE001
            return False

    def _pages(self, path: str, **params):
        cursor, n = None, 0
        while n < 500:
            q = dict(params, limit=200)
            if cursor:
                q["cursor"] = cursor
            data = self._get(path, **q)
            yield from data.get("items") or []
            page = data.get("page") or {}
            cursor = page.get("next_cursor")
            if not (page.get("has_more") and cursor):
                return
            n += 1

    def admin_users(self) -> list[dict]:
        return list(self._pages("/admin/users"))

    def users(self) -> list[dict]:
        """Silo accounts carry an email address, which Jellyfin users don't."""
        try:
            return [{"username": u.get("username"), "friendly_name": u.get("username"),
                     "email": u.get("email") or "", "is_active": bool(u.get("enabled", True)),
                     "user_id": u.get("id")} for u in self.admin_users() if u.get("username")]
        except Exception:  # noqa: BLE001
            return super().users()

    def users_table(self) -> list[dict]:
        try:
            base = [{"username": u.get("username"), "friendly_name": u.get("username"),
                     "last_seen": int(_epoch(u.get("last_active_at") or "")), "plays": 0,
                     "duration": 0, "last_played": ""} for u in self.admin_users() if u.get("username")]
        except Exception:  # noqa: BLE001
            return super().users_table()
        per = defaultdict(lambda: [0, 0, 0.0, ""])
        for r in self.plays():
            p = per[r["user"].lower()]
            p[0] += 1
            p[1] += r["duration"]
            if r["stopped"] > p[2]:
                p[2], p[3] = r["stopped"], r["full_title"]
        for row in base:
            p = per.get(row["username"].lower())
            if p:
                row.update(plays=p[0], duration=p[1], last_played=p[3],
                           last_seen=max(row["last_seen"], int(p[2])))
        return base

    def _fetch(self, since: float) -> list[dict]:
        params = {}
        if since:
            params["ended_after"] = datetime.fromtimestamp(since, timezone.utc).isoformat().replace("+00:00", "Z")
        out = []
        for e in self._pages("/admin/playback-history", **params):
            mtype = (e.get("media_type") or "").lower()
            mtype = {"movie": "movie", "episode": "episode", "film": "movie"}.get(mtype, mtype or "movie")
            watched = e.get("played_seconds")
            if watched is None:
                watched = max(0.0, float(e.get("end_position_seconds") or 0)
                              - float(e.get("start_position_seconds") or 0))
            total = e.get("duration_seconds") or 0
            pct = int(min(100, round(float(e.get("end_position_seconds") or 0) * 100 / total))) if total else None
            if e.get("completed"):
                pct = 100
            decision = e.get("video_decision") or e.get("play_method") or ""
            user = e.get("username") or ""
            if e.get("profile_name") and e.get("profile_name") != user:
                user = user or e["profile_name"]
            out.append(_row(user=user, user_id=e.get("user_id") or "",
                            rating_key=e.get("media_item_id"), title=e.get("media_title") or "",
                            media_type=mtype, show=e.get("series_title") or "",
                            season=e.get("season_number"), episode=e.get("episode_number"),
                            stopped=_epoch(e.get("ended_at") or ""), duration=watched, percent=pct,
                            method=decision, platform=e.get("device_platform") or e.get("client_name") or "",
                            player=e.get("client_name") or ""))
        return out
