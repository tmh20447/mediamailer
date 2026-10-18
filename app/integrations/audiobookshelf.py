"""Audiobookshelf API client (audiobook + ebook library, listening stats).

Audiobookshelf exposes a JSON API under /api authenticated with a bearer
token.  Generate one in Audiobookshelf under Settings -> Users -> (your user)
-> API Token; an admin token can read every user's listening stats, which is
what the wrapped recap and the admin report need.

Endpoints used (Audiobookshelf 2.x):
    GET /ping                              -> {"success": true}
    GET /api/libraries                     -> {"libraries": [...]}
    GET /api/libraries/{id}/items          -> {"results": [...], "total": N}
    GET /api/users                         -> {"users": [...]}      (admin)
    GET /api/users/{id}/listening-stats    -> {"totalTime": s, ...} (admin)
    GET /api/me/listening-stats            -> {"totalTime": s, ...}
"""
from datetime import datetime, timedelta

import httpx


class Audiobookshelf:
    def __init__(self, url: str, api_token: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_token = api_token or ""
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_token)

    # ---------- transport ----------

    def _get(self, path: str, **params):
        r = httpx.get(
            f"{self.base}{path}",
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Accept": "application/json",
            },
            params={k: v for k, v in params.items() if v not in (None, "")},
            timeout=self.timeout,
            follow_redirects=True,
        )
        r.raise_for_status()
        return r.json()

    def ping(self) -> bool:
        """Audiobookshelf's /ping is unauthenticated, so also make one real
        authenticated call — otherwise a bad token still looks healthy."""
        try:
            self._get("/api/libraries")
            return True
        except Exception:
            return False

    # ---------- libraries ----------

    def libraries(self) -> list[dict]:
        try:
            data = self._get("/api/libraries")
        except Exception:
            return []
        rows = data.get("libraries") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []

    def library_items(self, library_id: str, limit: int = 50,
                      sort: str = "addedAt", desc: bool = True) -> list[dict]:
        try:
            data = self._get(f"/api/libraries/{library_id}/items",
                             limit=limit, sort=sort, desc=1 if desc else 0)
        except Exception:
            return []
        rows = data.get("results") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []

    def recently_added(self, days: int = 7, limit: int = 50,
                       media_type: str | None = None) -> list[dict]:
        """Items added in the last `days`, newest first, across all libraries.

        `media_type` filters to "book" or "podcast" when given.
        """
        cutoff = (datetime.now() - timedelta(days=days)).timestamp() * 1000
        out = []
        for lib in self.libraries():
            if media_type and lib.get("mediaType") != media_type:
                continue
            for item in self.library_items(lib.get("id"), limit=limit):
                if float(item.get("addedAt") or 0) >= cutoff:
                    item["_library"] = lib.get("name") or ""
                    out.append(item)
        out.sort(key=lambda i: float(i.get("addedAt") or 0), reverse=True)
        return out[:limit]

    def counts(self) -> dict:
        """Per-library item totals, plus a grand total."""
        out, total = {}, 0
        for lib in self.libraries():
            try:
                data = self._get(f"/api/libraries/{lib.get('id')}/items", limit=1)
                n = int(data.get("total") or 0)
            except Exception:
                n = 0
            out[lib.get("name") or lib.get("id")] = n
            total += n
        out["_total"] = total
        return out

    # ---------- users & listening ----------

    def users(self) -> list[dict]:
        try:
            data = self._get("/api/users")
        except Exception:
            return []
        rows = data.get("users") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []

    def listening_stats(self, user_id: str | None = None) -> dict:
        """Listening stats for one user (admin token) or the token's own user."""
        path = f"/api/users/{user_id}/listening-stats" if user_id else "/api/me/listening-stats"
        try:
            data = self._get(path)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def user_recap(self, user_id: str, since_epoch: float) -> dict:
        """Books finished and hours listened since `since_epoch` (unix seconds).

        Audiobookshelf reports listening sessions with millisecond timestamps
        and durations in seconds.
        """
        stats = self.listening_stats(user_id)
        sessions = stats.get("recentSessions") or []
        seconds, titles, authors = 0.0, [], {}
        for s in sessions:
            when = float(s.get("updatedAt") or s.get("startedAt") or 0) / 1000.0
            if when < since_epoch:
                continue
            seconds += float(s.get("timeListening") or 0)
            title = s.get("displayTitle") or ""
            if title:
                titles.append(title)
            author = s.get("displayAuthor") or ""
            if author:
                authors[author] = authors.get(author, 0) + 1
        top_author = max(authors, key=authors.get) if authors else ""
        return {
            "hours": round(seconds / 3600.0, 1),
            "books": len(set(titles)),
            "titles": list(dict.fromkeys(titles))[:10],
            "top_author": top_author,
        }


# ---------- row helpers (mirror shelfarr.py's shape) ----------

def _meta(row: dict) -> dict:
    return ((row.get("media") or {}).get("metadata") or {})


def item_title(row: dict) -> str:
    return _meta(row).get("title") or "Unknown title"


def item_author(row: dict) -> str:
    m = _meta(row)
    return m.get("authorName") or m.get("author") or ""


def item_narrator(row: dict) -> str:
    return _meta(row).get("narratorName") or ""


def item_duration_hours(row: dict) -> float:
    secs = float((row.get("media") or {}).get("duration") or 0)
    return round(secs / 3600.0, 1)


def item_cover_url(base_url: str, row: dict) -> str:
    """Public cover URL. Audiobookshelf serves covers at /api/items/{id}/cover;
    the token is NOT appended here — callers that need an embeddable image
    should download it server-side rather than putting a token in an email."""
    iid = row.get("id") or ""
    if not (base_url and iid):
        return ""
    return f"{base_url.rstrip('/')}/api/items/{iid}/cover"


def added_epoch(row: dict) -> float:
    """addedAt is milliseconds in Audiobookshelf; return unix seconds."""
    try:
        return float(row.get("addedAt") or 0) / 1000.0
    except (TypeError, ValueError):
        return 0.0
