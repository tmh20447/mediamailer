"""Jellyfin and Emby: recently added, now playing and users.

Returns data shaped like Tautulli's, so the digest, followed-show alerts and
the Server page work unchanged whichever media server you run. Silo is read
through its Jellyfin-compatible listener. Watch history (stats, recaps,
personal digests) comes from integrations/watch_history.py.
"""
import re
from datetime import datetime

import httpx

TYPE_MAP = {"Movie": "movie", "Episode": "episode", "Series": "show", "Season": "season",
            "MusicAlbum": "album", "Audio": "track"}


def _epoch(iso: str) -> float:
    """Jellyfin/Emby dates look like 2024-05-01T12:34:56.1234567Z."""
    if not iso:
        return 0.0
    s = iso.strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        try:
            return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").timestamp()
        except ValueError:
            return 0.0


class Jellyfin:
    """Works for Jellyfin and Emby (same REST API for what we use)."""

    def __init__(self, url: str, api_key: str, flavor: str = "jellyfin", timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.flavor = flavor
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    @property
    def label(self) -> str:
        return {"emby": "Emby", "silo": "Silo"}.get(self.flavor, "Jellyfin")

    def _headers(self) -> dict:
        return {"X-Emby-Token": self.api_key,
                "Authorization": f'MediaBrowser Token="{self.api_key}"',
                "Accept": "application/json"}

    def _get(self, path: str, **params):
        r = httpx.get(f"{self.base}{path}", headers=self._headers(), params=params,
                      timeout=self.timeout)
        r.raise_for_status()
        return r.json() if r.content else {}

    # ---- basics
    def ping(self) -> bool:
        try:
            return bool(self._get("/System/Info").get("Id"))
        except Exception:  # noqa: BLE001
            return False

    def server_name(self) -> str:
        try:
            return self._get("/System/Info").get("ServerName") or ""
        except Exception:  # noqa: BLE001
            return ""

    def users(self) -> list[dict]:
        out = []
        for u in self._get("/Users") or []:
            out.append({"username": u.get("Name"), "friendly_name": u.get("Name"), "email": "",
                        "is_active": not (u.get("Policy") or {}).get("IsDisabled", False),
                        "user_id": u.get("Id")})
        return out

    def image_url(self, thumb: str, width: int = 300, height: int = 450) -> str:
        """thumb is "jf:<itemId>"; images don't need the API key."""
        item = str(thumb or "").removeprefix("jf:")
        return f"{self.base}/Items/{item}/Images/Primary?maxWidth={width}&maxHeight={height}&quality=85" if item else ""

    def stop(self, session_id: str) -> None:
        r = httpx.post(f"{self.base}/Sessions/{session_id}/Playing/Stop", headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()

    # ---- recently added (Tautulli shape)
    def libraries(self) -> list[dict]:
        return self._get("/Library/VirtualFolders") or []

    # ---- Server page panels (Tautulli shape)
    def library_counts(self) -> list[dict]:
        """Like Tautulli get_libraries: section_name/type, count, parent_count, child_count."""
        kinds = {"movies": ("movie", "Movie", None, None), "tvshows": ("show", "Series", "Season", "Episode"),
                 "music": ("artist", "MusicArtist", "MusicAlbum", "Audio")}

        def total(lib_id, item_type):
            if not item_type:
                return 0
            d = self._get("/Items", ParentId=lib_id, Recursive="true", IncludeItemTypes=item_type, Limit=0)
            return int(d.get("TotalRecordCount") or 0)

        out = []
        for lib in self.libraries():
            k = kinds.get((lib.get("CollectionType") or "").lower())
            if not k or not lib.get("ItemId"):
                continue
            stype, top, mid, leaf = k
            out.append({"section_id": lib["ItemId"], "section_name": lib.get("Name"), "section_type": stype,
                        "count": total(lib["ItemId"], top), "parent_count": total(lib["ItemId"], mid),
                        "child_count": total(lib["ItemId"], leaf)})
        return out

    def library_items(self, lib_id: str, limit: int = 5000) -> list[dict]:
        """Like Tautulli get_library_media_info: one row per movie/show, without
        play counts (watch history fills those in)."""
        data = self._get("/Items", ParentId=lib_id, Recursive="true", Limit=limit,
                         IncludeItemTypes="Movie,Series", SortBy="DateCreated", SortOrder="Descending",
                         Fields="DateCreated,ProductionYear,MediaSources")
        rows = []
        for it in data.get("Items", []):
            size = sum(int(ms.get("Size") or 0) for ms in it.get("MediaSources") or [])
            rows.append({"rating_key": it.get("Id"), "title": it.get("Name"),
                         "year": it.get("ProductionYear") or "",
                         "media_type": "show" if it.get("Type") == "Series" else "movie",
                         "added_at": int(_epoch(it.get("DateCreated") or "")),
                         "file_size": size, "play_count": 0, "last_played": 0,
                         "thumb": f"jf:{it.get('Id')}"})
        return rows

    def users_table(self) -> list[dict]:
        """Like Tautulli get_users_table (no play counts: Jellyfin doesn't keep them per user)."""
        rows = []
        for u in self._get("/Users") or []:
            last = _epoch(u.get("LastActivityDate") or "")
            rows.append({"friendly_name": u.get("Name"), "username": u.get("Name"),
                         "last_seen": int(last) if last else 0, "plays": 0, "duration": 0,
                         "last_played": "", "platform": "", "player": ""})
        return rows

    def recently_added(self, count: int = 50) -> list[dict]:
        rows = []
        for lib in self.libraries():
            lib_id, lib_name = lib.get("ItemId"), lib.get("Name")
            if not lib_id or (lib.get("CollectionType") or "") in ("boxsets", "playlists", "livetv"):
                continue
            data = self._get("/Items", ParentId=lib_id, Recursive="true", SortBy="DateCreated",
                             SortOrder="Descending", Limit=count,
                             IncludeItemTypes="Movie,Episode,MusicAlbum",
                             Fields="DateCreated,Overview,ProductionYear,SeriesId,SeriesName")
            for it in data.get("Items", []):
                rows.append(self._shape(it, lib_name))
        rows.sort(key=lambda r: r["added_at"], reverse=True)
        return rows[:count]

    def _shape(self, it: dict, library_name: str = "") -> dict:
        mtype = TYPE_MAP.get(it.get("Type"), "movie")
        poster_id = it.get("SeriesId") if mtype == "episode" and it.get("SeriesId") else it.get("Id")
        return {
            "rating_key": it.get("Id"), "media_type": mtype, "title": it.get("Name"),
            "grandparent_title": it.get("SeriesName") if mtype == "episode" else "",
            "parent_media_index": it.get("ParentIndexNumber"), "media_index": it.get("IndexNumber"),
            "year": it.get("ProductionYear"), "summary": it.get("Overview") or "",
            "added_at": _epoch(it.get("DateCreated") or ""), "library_name": library_name,
            "thumb": f"jf:{poster_id}" if poster_id else "",
            "grandparent_thumb": f"jf:{it.get('SeriesId')}" if it.get("SeriesId") else "",
        }

    # ---- now playing (Tautulli get_activity shape)
    def activity(self) -> dict:
        sessions = []
        transcodes = direct = 0
        for s in self._get("/Sessions", ActiveWithinSeconds=120) or []:
            item = s.get("NowPlayingItem")
            if not item:
                continue
            shaped = self._shape(item)
            ticks = item.get("RunTimeTicks") or 0
            pos = (s.get("PlayState") or {}).get("PositionTicks") or 0
            tc = s.get("TranscodingInfo")
            is_tc = bool(tc) and not tc.get("IsVideoDirect", False)
            transcodes += 1 if is_tc else 0
            direct += 0 if is_tc else 1
            sessions.append({
                **shaped, "session_key": s.get("Id"), "session_id": s.get("Id"),
                "friendly_name": s.get("UserName"), "user": s.get("UserName"),
                "full_title": shaped["title"], "player": s.get("DeviceName") or "",
                "product": s.get("Client") or "",
                "state": "paused" if (s.get("PlayState") or {}).get("IsPaused") else "playing",
                "progress_percent": round(pos * 100 / ticks) if ticks else 0,
                "transcode_decision": "transcode" if is_tc else "direct play",
                "bandwidth": int((tc or {}).get("Bitrate") or 0) // 1000,
                "location": "", "quality_profile": "",
            })
        return {"sessions": sessions, "stream_count": len(sessions),
                "stream_count_transcode": transcodes, "stream_count_direct_play": direct,
                "stream_count_direct_stream": 0,
                "total_bandwidth": sum(s["bandwidth"] for s in sessions), "wan_bandwidth": 0}
