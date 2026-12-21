"""Clients for the smaller apps around a media server.

Each one is optional and read-only. ``configured`` says whether settings are
present, ``ping()`` checks the connection, and the data methods return plain
dicts the jobs can use without knowing which app they came from.

* RomM            new games                     (client API token, Bearer)
* ROMarr          imported games              (API key, X-Api-Key)
* Questarr        games you got               (integration API key, X-Api-Key)
* Calibre         new books (content server)  (user name + password, if it asks)
* Calibre-Web     new books (OPDS feed)       (user name + password)
* Authentik       user names and email addresses (API token, Bearer)
* Grimmory        new books                     (Grimmory user name + password)
* Komga           new comics / manga series     (API key, X-API-Key)
* Lidarr          newly imported albums         (API key, X-Api-Key)
* Navidrome       newest albums (Subsonic API)  (user name + password)
* Maintainerr     titles about to be deleted    (no key; LAN only)
* Ombi            user email addresses          (API key, ApiKey header)
* Uptime Kuma     monitor status and uptime     (a public status page slug)
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from xml.etree import ElementTree

import httpx


def iso_epoch(value) -> float:
    """ISO 8601 (any precision, Z or offset) or epoch seconds/ms -> epoch seconds."""
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000 if v > 1e11 else v  # milliseconds
    s = str(value).strip().replace("Z", "+00:00")
    if "." in s:
        head, _, tail = s.partition(".")
        frac = "".join(ch for ch in tail if ch.isdigit())
        rest = tail[len(frac):]
        s = f"{head}.{frac[:6]}{rest}"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class _Http:
    """Shared plumbing: base URL, timeout, one JSON GET helper."""

    timeout = 15.0

    def __init__(self, url: str):
        self.base = (url or "").rstrip("/")

    def _headers(self) -> dict:
        return {"Accept": "application/json"}

    def _get(self, path: str, **params):
        r = httpx.get(f"{self.base}{path}", headers=self._headers(), params=params,
                      timeout=self.timeout, follow_redirects=True)
        r.raise_for_status()
        return r.json() if r.content else {}

    def _picture(self, path: str, **params) -> bytes:
        r = httpx.get(f"{self.base}{path}", headers={**self._headers(), "Accept": "image/*"}, params=params,
                      timeout=self.timeout, follow_redirects=True)
        r.raise_for_status()
        return r.content

    def _art(self, key, path: str, **params) -> dict:
        """Row fields for a cover only this app can hand over. See artwork.cover()."""
        return {"cover_key": f"{self.base}:{key}", "cover_fetch": partial(self._picture, path, **params)}

    def ping(self) -> bool:
        try:
            self._ping()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ping(self):  # pragma: no cover - overridden
        raise NotImplementedError


# --------------------------------------------------------------------- RomM

class RomM(_Http):
    label = "RomM"

    def __init__(self, url: str, token: str):
        super().__init__(url)
        self.token = token or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.token)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "Authorization": f"Bearer {self.token}"}

    def _ping(self):
        self._get("/api/roms", limit=1)

    def users(self) -> list[dict]:
        """The token needs the users.read scope."""
        return [{"username": u.get("username"), "email": u.get("email") or ""} for u in self._get("/api/users") or []]

    @staticmethod
    def _asset(path: str) -> str:
        path = "/" + path.split("?")[0].lstrip("/")
        return path if path.startswith("/assets/") else "/assets/romm/resources" + path

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        """Games added in the last ``days``: {title, platform, year, summary, cover, added}."""
        data = self._get("/api/roms", order_by="created_at", order_dir="desc",
                         limit=max(1, min(int(limit) * 3, 200)))
        cutoff = time.time() - days * 86400
        out = []
        for r in data.get("items", []) if isinstance(data, dict) else []:
            added = iso_epoch(r.get("created_at"))
            if added and added < cutoff:
                continue
            year = ""
            meta = r.get("metadatum") or {}
            first = meta.get("first_release_date") if isinstance(meta, dict) else None
            if first:
                try:
                    year = datetime.fromtimestamp(iso_epoch(first), timezone.utc).year
                except (OverflowError, OSError, ValueError):
                    year = ""
            out.append({
                "title": r.get("name") or r.get("fs_name_no_ext") or "Unknown game",
                "platform": r.get("platform_display_name") or r.get("platform_name") or "",
                "year": year, "summary": (r.get("summary") or "")[:400],
                # url_cover is the metadata provider's public image, safe in email.
                "cover": r.get("url_cover") if str(r.get("url_cover") or "").startswith("https://") else "",
                "added": added, "source": "RomM",
                **({} if r.get("url_cover") or not r.get("path_cover_large") else self._art(r.get("id"), self._asset(r["path_cover_large"]))),
            })
            if len(out) >= limit:
                break
        return out


# ------------------------------------------------------- ROMarr and Questarr

class _GameManager(_Http):
    def __init__(self, url: str, api_key: str):
        super().__init__(url)
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "X-Api-Key": self.api_key}


class ROMarr(_GameManager):
    label = "ROMarr"

    def _ping(self):
        self._get("/api/v1/history", limit=1)

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        """Games imported in the window, one row per game and platform."""
        cutoff, games = time.time() - days * 86400, {}
        # History holds every kind of event, newest first, so look well past the limit.
        for e in (self._get("/api/v1/history", limit=2000) or {}).get("items") or []:
            added = iso_epoch(e.get("at"))
            if e.get("kind") != "imported" or not e.get("game") or added < cutoff:
                continue
            games.setdefault((e["game"].lower(), e.get("platform")), {
                "title": e["game"], "platform": e.get("platform") or "", "year": "", "summary": "",
                "cover": "", "added": added})
        return list(games.values())[:limit]


class Questarr(_GameManager):
    label = "Questarr"

    def _ping(self):
        self._get("/api/integration/ping")

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        """Games that are now in the library.

        Questarr only says when a game was put on the list, which can be months
        before it's downloaded. So remember which games were already there:
        one that turns up later counts as added when it was first seen."""
        from .. import db
        rows = (self._get("/api/integration/library", status="owned,playing,shelved,completed") or {}).get("games") or []
        key = "questarr:" + hashlib.sha256(self.base.encode()).hexdigest()[:16]
        known = json.loads(db.poster_get(key) or "null")
        now, seen, out = time.time(), {}, []
        for g in rows:
            gid = str(g.get("id"))
            seen[gid] = (known or {}).get(gid) or (iso_epoch(g.get("addedAt")) if known is None else now)
            cover = str(g.get("coverUrl") or "")
            out.append({"title": g.get("title") or "Unknown game", "platform": ", ".join((g.get("platforms") or [])[:2]),
                        "year": str(g.get("releaseDate") or "")[:4], "summary": "",
                        "cover": cover if cover.startswith("https://") else "", "added": seen[gid]})
        if seen != known:
            db.poster_set(key, json.dumps(seen))
        out = [g for g in out if g["added"] >= now - days * 86400]
        return sorted(out, key=lambda g: g["added"], reverse=True)[:limit]


# ------------------------------------------------------------------ Calibre

class Calibre(_Http):
    """Calibre's own content server. A login is only needed if the server asks for one."""
    label = "Calibre"

    def __init__(self, url: str, username: str, password: str):
        super().__init__(url)
        self.username, self.password = username or "", password or ""

    @property
    def configured(self) -> bool:
        return bool(self.base)

    def _fetch(self, path: str, **params):
        kw = {"params": params, "timeout": self.timeout, "follow_redirects": True}
        r = httpx.get(f"{self.base}{path}", **kw)
        if r.status_code == 401 and self.username:
            digest = r.headers.get("www-authenticate", "").lower().startswith("digest")
            auth = (httpx.DigestAuth if digest else httpx.BasicAuth)(self.username, self.password)
            r = httpx.get(f"{self.base}{path}", auth=auth, **kw)
        r.raise_for_status()
        return r

    def _get(self, path: str, **params):
        return self._fetch(path, **params).json()

    def _picture(self, path: str, **params) -> bytes:
        return self._fetch(path, **params).content

    def _ping(self):
        self._get("/ajax/library-info")

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        ids = self._get("/ajax/search", num=max(1, min(int(limit), 100)), sort="timestamp",
                        sort_order="desc").get("book_ids") or []
        if not ids:
            return []
        books = self._get("/ajax/books", ids=",".join(map(str, ids)), category_urls="false")
        cutoff, out = time.time() - days * 86400, []
        for b in (books.get(str(i)) or {} for i in ids):
            added = iso_epoch(b.get("timestamp"))
            if added < cutoff:
                continue
            series = b.get("series") or ""
            if series and b.get("series_index"):
                series += f" #{b['series_index']:g}"
            art = str(b.get("cover") or "")
            art = art[art.find("/get/"):] if "/get/" in art else ""     # it may repeat a sub-path that's in the URL
            out.append({"title": b.get("title") or "Unknown title", "author": ", ".join(b.get("authors") or []),
                        "extra": series, "cover_url": "", "source": "Calibre", "added": added,
                        **(self._art(art, art) if art else {})})
        return out


class CalibreWeb(Calibre):
    """Calibre-Web and its forks, through the OPDS catalog."""
    label = "Calibre-Web"

    def _ping(self):
        self._fetch("/opds/new")

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        atom, cutoff, out = "{http://www.w3.org/2005/Atom}", time.time() - days * 86400, []
        for e in ElementTree.fromstring(self._fetch("/opds/new").content).iter(atom + "entry"):
            added = iso_epoch(e.findtext(atom + "updated"))
            if added >= cutoff:
                art = next((x.get("href") for x in e.iter(atom + "link") if x.get("rel") == "http://opds-spec.org/image"), "") or ""
                art = art[art.find("/opds/"):] if "/opds/" in art else ""    # it may repeat a sub-path that's in the URL
                out.append({"title": e.findtext(atom + "title") or "Unknown title",
                            "author": ", ".join(a.text for a in e.iterfind(f"{atom}author/{atom}name") if a.text),
                            "extra": "", "cover_url": "", "source": "Calibre-Web", "added": added,
                            **(self._art(art, art) if art else {})})
        return out[:limit]


# ---------------------------------------------------------------- Authentik

class Authentik(_Http):
    label = "Authentik"

    def __init__(self, url: str, token: str, group: str = ""):
        super().__init__(url)
        self.token = token or ""
        self.group = (group or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.base and self.token)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "Authorization": f"Bearer {self.token}"}

    def _ping(self):
        self._get("/api/v3/core/users/", page_size=1)

    def users(self) -> list[dict]:
        """Active, non-service accounts: {username, name, email, is_active, last_login, groups}.

        With a group set, only members of that group (e.g. "Plex Friends")."""
        out, page = [], 1
        while page < 50:
            data = self._get("/api/v3/core/users/", page=page, page_size=100,
                             is_active="true", include_groups="true")
            for u in data.get("results", []):
                if u.get("type") in ("service_account", "internal_service_account"):
                    continue
                groups = [g.get("name") for g in (u.get("groups_obj") or []) if g.get("name")]
                if self.group and self.group.lower() not in (g.lower() for g in groups):
                    continue
                out.append({"username": u.get("username") or "", "name": u.get("name") or "",
                            "email": u.get("email") or "", "is_active": bool(u.get("is_active", True)),
                            "last_login": iso_epoch(u.get("last_login")), "groups": groups})
            nxt = (data.get("pagination") or {}).get("next")
            if not nxt:
                break
            page = int(nxt)
        return out


# ----------------------------------------------------------------- Grimmory

class Grimmory(_Http):
    """Grimmory (the BookLore fork). It has no API keys, so MediaMailer signs in
    as a Grimmory user; a dedicated read-only user is best."""

    label = "Grimmory"

    def __init__(self, url: str, username: str, password: str):
        super().__init__(url)
        self.username, self.password = username or "", password or ""
        self._token, self._lock = "", threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.base and self.username and self.password)

    def _login(self) -> str:
        r = httpx.post(f"{self.base}/api/v1/auth/login", timeout=self.timeout,
                       json={"username": self.username, "password": self.password})
        r.raise_for_status()
        tok = (r.json() or {}).get("accessToken") or ""
        with self._lock:
            self._token = tok
        return tok

    def _get(self, path: str, **params):
        for attempt in (1, 2):
            tok = self._token or self._login()
            r = httpx.get(f"{self.base}{path}", params=params, timeout=self.timeout,
                          headers={"Accept": "application/json", "Authorization": f"Bearer {tok}"})
            if r.status_code == 401 and attempt == 1:
                self._token = ""
                continue
            r.raise_for_status()
            return r.json() if r.content else {}
        return {}

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token or self._login()}"}

    def _ping(self):
        self._login()

    def users(self) -> list[dict]:
        """The Grimmory user must be an admin."""
        return [{"username": u.get("username"), "name": u.get("name") or "", "email": u.get("email") or ""}
                for u in self._get("/api/v1/users") or []]

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        rows = self._get("/api/v1/app/books/recently-added", limit=max(1, min(int(limit) * 3, 100)))
        cutoff = time.time() - days * 86400
        out = []
        for b in rows if isinstance(rows, list) else []:
            added = iso_epoch(b.get("addedOn"))
            if added and added < cutoff:
                continue
            series = b.get("seriesName") or ""
            if series and b.get("seriesNumber"):
                n = b["seriesNumber"]
                series = f"{series} #{int(n) if float(n).is_integer() else n}"
            out.append({"title": b.get("title") or "Unknown title",
                        "author": ", ".join(b.get("authors") or []),
                        "extra": series or (b.get("primaryFileType") or "").upper(),
                        "cover_url": "", "source": "Grimmory", "added": added,
                        **(self._art(b["id"], f"/api/v1/media/book/{b['id']}/cover") if b.get("id") else {})})
        return out[:limit]


# -------------------------------------------------------------------- Komga

class Komga(_Http):
    label = "Komga"

    def __init__(self, url: str, api_key: str):
        super().__init__(url)
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "X-API-Key": self.api_key}

    def _ping(self):
        self._get("/api/v2/users/me")

    def users(self) -> list[dict]:
        """Komga signs people in by email. The key must belong to an admin."""
        return [{"username": u["email"].split("@")[0], "email": u["email"]}
                for u in self._get("/api/v2/users") or [] if u.get("email")]

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        data = self._get("/api/v1/series/new", size=max(1, min(int(limit) * 3, 100)))
        cutoff = time.time() - days * 86400
        out = []
        for s in data.get("content", []) if isinstance(data, dict) else []:
            added = iso_epoch(s.get("created"))
            if added and added < cutoff:
                continue
            meta = s.get("metadata") or {}
            agg = s.get("booksMetadata") or {}
            authors = [a.get("name") for a in (agg.get("authors") or [])
                       if a.get("role") in ("writer", "author") and a.get("name")]
            n = s.get("booksCount") or 0
            out.append({"title": meta.get("title") or s.get("name") or "Unknown series",
                        "author": ", ".join(dict.fromkeys(authors)),
                        "extra": f"{n} book{'s' if n != 1 else ''}" if n else "",
                        "cover_url": "", "source": "Komga", "added": added,
                        **(self._art(s["id"], f"/api/v1/series/{s['id']}/thumbnail") if s.get("id") else {})})
        return out[:limit]


# ------------------------------------------------------------------- Lidarr

class Lidarr(_Http):
    label = "Lidarr"

    def __init__(self, url: str, api_key: str):
        super().__init__(url)
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "X-Api-Key": self.api_key}

    def _ping(self):
        self._get("/api/v1/system/status")

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        """Albums imported in the window, one row per album."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        rows = self._get("/api/v1/history/since", date=since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         includeAlbum="true", includeArtist="true")
        albums: dict = {}
        for h in rows if isinstance(rows, list) else []:
            if str(h.get("eventType")) not in ("downloadImported", "trackFileImported", "8", "3"):
                continue
            al = h.get("album") or {}
            key = al.get("id") or h.get("albumId")
            if not key or key in albums:
                continue
            artist = (h.get("artist") or al.get("artist") or {}).get("artistName") or ""
            cover = next((i.get("remoteUrl") for i in al.get("images") or []
                          if i.get("coverType") == "cover" and str(i.get("remoteUrl") or "").startswith("https://")), "")
            year = (al.get("releaseDate") or "")[:4]
            albums[key] = {"title": al.get("title") or h.get("sourceTitle") or "Unknown album",
                           "artist": artist, "year": year, "cover": cover,
                           "source": "Lidarr", "added": iso_epoch(h.get("date"))}
        out = sorted(albums.values(), key=lambda a: a["added"], reverse=True)
        return out[:limit]


# ---------------------------------------------------------------- Navidrome

class Navidrome(_Http):
    """Navidrome through the Subsonic API, signed in as a Navidrome user."""

    label = "Navidrome"

    def __init__(self, url: str, username: str, password: str):
        super().__init__(url)
        self.username, self.password = username or "", password or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.username and self.password)

    def _call(self, method: str, **params):
        salt = secrets.token_hex(6)
        token = hashlib.md5((self.password + salt).encode()).hexdigest()  # noqa: S324 - Subsonic protocol
        q = dict(u=self.username, t=token, s=salt, v="1.16.1", c="MediaMailer", f="json", **params)
        r = httpx.get(f"{self.base}/rest/{method}", params=q, timeout=self.timeout)
        r.raise_for_status()
        return r

    def _cover(self, art_id: str) -> bytes:
        return self._call("getCoverArt", id=art_id, size=360).content

    def _sub(self, method: str, **params):
        r = self._call(method, **params)
        body = (r.json() or {}).get("subsonic-response") or {}
        if body.get("status") != "ok":
            raise RuntimeError((body.get("error") or {}).get("message") or "Subsonic error")
        return body

    def _ping(self):
        self._sub("ping")

    def recently_added(self, days: int = 7, limit: int = 20) -> list[dict]:
        body = self._sub("getAlbumList2", type="newest", size=max(1, min(int(limit) * 3, 200)))
        cutoff = time.time() - days * 86400
        out = []
        for a in (body.get("albumList2") or {}).get("album") or []:
            added = iso_epoch(a.get("created"))
            if added and added < cutoff:
                continue
            out.append({"title": a.get("name") or a.get("album") or "Unknown album",
                        "artist": a.get("artist") or "", "year": a.get("year") or "",
                        "cover": "", "source": "Navidrome", "added": added,
                        **({"cover_key": f"{self.base}:{a['coverArt']}", "cover_fetch": partial(self._cover, a["coverArt"])}
                           if a.get("coverArt") else {})})
        return out[:limit]


# -------------------------------------------------------------- Maintainerr

class Maintainerr(_Http):
    """Maintainerr has no API key: keep it on your LAN and point this at it."""

    label = "Maintainerr"

    def __init__(self, url: str):
        super().__init__(url)

    @property
    def configured(self) -> bool:
        return bool(self.base)

    def _ping(self):
        self._get("/api/collections")

    def leaving_soon(self, within_days: int = 14, limit: int = 50) -> list[dict]:
        """Titles in an active Maintainerr collection that will be removed within
        ``within_days``: {title, media_type, year, collection, delete_at, rating_key, tmdb_id}."""
        now = time.time()
        horizon = now + within_days * 86400
        out = []
        for col in self._get("/api/collections") or []:
            if not col.get("isActive", True) or not col.get("deleteAfterDays"):
                continue
            keep = int(col["deleteAfterDays"]) * 86400
            page = 1
            while page <= 20:
                data = self._get(f"/api/collections/media/{col['id']}/content/{page}", size=100)
                items = data.get("items") or []
                for it in items:
                    added = iso_epoch(it.get("addDate"))
                    if not added:
                        continue
                    delete_at = added + keep
                    if delete_at > horizon:
                        continue
                    md = it.get("mediaData") or {}
                    title = md.get("title") or ""
                    if md.get("type") in ("season", "episode") and md.get("grandparentTitle"):
                        title = f"{md['grandparentTitle']} - {title}" if title else md["grandparentTitle"]
                    if md.get("type") == "season" and md.get("parentTitle") and not md.get("grandparentTitle"):
                        title = f"{md['parentTitle']} - {title}"
                    out.append({"title": title or f"Item {it.get('mediaServerId')}",
                                "media_type": md.get("type") or col.get("type") or "",
                                "year": md.get("year") or "",
                                "collection": col.get("title") or "",
                                "delete_at": max(delete_at, now),
                                "rating_key": str(it.get("mediaServerId") or ""),
                                "tmdb_id": it.get("tmdbId")})
                total = int(data.get("totalSize") or 0)
                if page * 100 >= total or not items:
                    break
                page += 1
        out.sort(key=lambda r: r["delete_at"])
        return out[:limit]


# --------------------------------------------------------------------- Ombi

class Ombi(_Http):
    label = "Ombi"

    def __init__(self, url: str, api_key: str):
        super().__init__(url)
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "ApiKey": self.api_key}

    def _ping(self):
        self._get("/api/v1/Identity/Users")

    def users(self) -> list[dict]:
        out = []
        for u in self._get("/api/v1/Identity/Users") or []:
            if not u.get("userName"):
                continue
            out.append({"username": u["userName"], "alias": u.get("alias") or "",
                        "email": u.get("emailAddress") or "",
                        "last_login": iso_epoch(u.get("lastLoggedIn"))})
        return out

    def user_email_map(self) -> dict:
        m = {}
        for u in self.users():
            if u["email"]:
                for k in (u["username"], u["alias"]):
                    if k:
                        m[k.lower()] = u["email"]
        return m


# ------------------------------------------------------------------- Wizarr

class Wizarr(_Http):
    """People who joined through an invitation, with the address they signed up with."""
    label = "Wizarr"

    def __init__(self, url: str, api_key: str):
        super().__init__(url)
        self.api_key = api_key or ""

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _headers(self) -> dict:
        return {"Accept": "application/json", "X-API-Key": self.api_key}

    def _ping(self):
        self._get("/api/status")

    def users(self) -> list[dict]:
        return [{"username": u["username"], "email": u.get("email") or "", "server": u.get("server") or "",
                 "expires": iso_epoch(u.get("expires"))}
                for u in (self._get("/api/users") or {}).get("users") or [] if u.get("username")]


# -------------------------------------------------------------- Uptime Kuma

class UptimeKuma(_Http):
    """Reads one Uptime Kuma status page (public, no key)."""

    label = "Uptime Kuma"

    def __init__(self, url: str, slug: str):
        super().__init__(url)
        self.slug = (slug or "").strip().strip("/")

    @property
    def configured(self) -> bool:
        return bool(self.base and self.slug)

    def _ping(self):
        self._get(f"/api/status-page/{self.slug}")

    def monitors(self) -> list[dict]:
        """{name, group, up, uptime_24h (0-100 or None), last_msg, down_since}."""
        page = self._get(f"/api/status-page/{self.slug}")
        beats = self._get(f"/api/status-page/heartbeat/{self.slug}")
        hb, up = beats.get("heartbeatList") or {}, beats.get("uptimeList") or {}
        out = []
        for g in page.get("publicGroupList") or []:
            for m in g.get("monitorList") or []:
                mid = str(m.get("id"))
                lst = hb.get(mid) or []
                last = lst[-1] if lst else {}
                status = last.get("status")
                down_since = 0.0
                if status == 0:
                    for b in reversed(lst):
                        if b.get("status") != 0:
                            break
                        down_since = iso_epoch(str(b.get("time") or "").replace(" ", "T"))
                u24 = up.get(f"{mid}_24")
                out.append({"name": m.get("name") or mid, "group": g.get("name") or "",
                            "up": status == 1 if status in (0, 1) else None,
                            "uptime_24h": round(float(u24) * 100, 2) if u24 is not None else None,
                            "last_msg": last.get("msg") or "", "down_since": down_since})
        return out
