"""Kavita API client (comics / manga / ebook library, reading progress).

Kavita does not accept its API key directly on normal endpoints.  The key is
exchanged for a short-lived JWT first:

    POST /api/Plugin/authenticate?apiKey=<key>&pluginName=MediaMailer
        -> {"token": "...", "username": "...", "apiKey": "..."}

and every later call sends `Authorization: Bearer <token>`.  The JWT is cached
on the instance and re-fetched when a call comes back 401.

Find the key in Kavita under Settings -> Account -> API Key.
"""
import threading
from datetime import datetime, timedelta, timezone

import httpx

PLUGIN_NAME = "MediaMailer"


class Kavita:
    def __init__(self, url: str, api_key: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.timeout = timeout
        self._token = ""
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    # ---------- auth ----------

    def _authenticate(self) -> str:
        r = httpx.post(
            f"{self.base}/api/Plugin/authenticate",
            params={"apiKey": self.api_key, "pluginName": PLUGIN_NAME},
            headers={"Accept": "application/json"},
            timeout=self.timeout,
            follow_redirects=True,
        )
        r.raise_for_status()
        token = (r.json() or {}).get("token") or ""
        with self._lock:
            self._token = token
        return token

    def _token_or_auth(self) -> str:
        with self._lock:
            if self._token:
                return self._token
        return self._authenticate()

    def _call(self, method: str, path: str, *, json_body=None, **params):
        """One request, retrying once with a fresh JWT on 401."""
        for attempt in (1, 2):
            token = self._token_or_auth()
            r = httpx.request(
                method,
                f"{self.base}{path}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
                params={k: v for k, v in params.items() if v not in (None, "")},
                json=json_body,
                timeout=self.timeout,
                follow_redirects=True,
            )
            if r.status_code == 401 and attempt == 1:
                with self._lock:
                    self._token = ""
                continue
            r.raise_for_status()
            if not r.content:
                return None
            return r.json()
        return None

    def ping(self) -> bool:
        try:
            return bool(self._authenticate())
        except Exception:
            return False

    # ---------- libraries & series ----------

    def libraries(self) -> list[dict]:
        try:
            rows = self._call("GET", "/api/Library/libraries")
        except Exception:
            return []
        return rows if isinstance(rows, list) else []

    def recently_added(self, days: int = 7, limit: int = 50) -> list[dict]:
        """Series added in the last `days`, newest first.

        Kavita's recently-added-v2 endpoint is a POST with a paging envelope in
        the query string and a filter object in the body.
        """
        try:
            rows = self._call(
                "POST", "/api/Series/recently-added-v2",
                json_body={"statements": [], "combination": 0,
                           "limitTo": limit, "sortOptions": None},
                PageNumber=1, PageSize=limit,
            )
        except Exception:
            return []
        if not isinstance(rows, list):
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        out = []
        for s in rows:
            when = _parse_dt(s.get("created") or s.get("createdUtc"))
            if when and when < cutoff:
                continue
            out.append(s)
        return out[:limit]

    def counts(self) -> dict:
        """Series totals per library, plus a grand total."""
        out, total = {}, 0
        for lib in self.libraries():
            lid = lib.get("id")
            try:
                rows = self._call("GET", "/api/Series/all-v2", libraryId=lid) or []
                n = len(rows) if isinstance(rows, list) else 0
            except Exception:
                n = 0
            out[lib.get("name") or str(lid)] = n
            total += n
        out["_total"] = total
        return out

    # ---------- users & reading ----------

    def users(self) -> list[dict]:
        try:
            rows = self._call("GET", "/api/Users")
        except Exception:
            return []
        return rows if isinstance(rows, list) else []

    def user_read_stats(self, user_id: int) -> dict:
        try:
            data = self._call("GET", f"/api/Stats/user/{user_id}/read")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def user_recap(self, user_id: int, since_epoch: float) -> dict:
        """Chapters/pages read and top series for one user.

        Kavita's per-user read stats are cumulative rather than windowed, so
        `since_epoch` only filters the reading-history rows it exposes.
        """
        stats = self.user_read_stats(user_id)
        history = stats.get("readingHistory") or []
        pages, series = 0, {}
        for row in history:
            when = _parse_dt(row.get("readDate") or row.get("lastModified"))
            if when and when.timestamp() < since_epoch:
                continue
            pages += int(row.get("pagesRead") or 0)
            name = row.get("seriesName") or ""
            if name:
                series[name] = series.get(name, 0) + 1
        return {
            "pages": pages or int(stats.get("totalPagesRead") or 0),
            "chapters": int(stats.get("totalChaptersRead") or 0),
            "top_series": max(series, key=series.get) if series else "",
            "series_count": len(series),
        }


# ---------- helpers ----------

def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def series_title(row: dict) -> str:
    return row.get("name") or row.get("originalName") or "Unknown series"


def series_library(row: dict) -> str:
    return row.get("libraryName") or ""


def series_cover_url(base_url: str, row: dict) -> str:
    sid = row.get("id")
    if not (base_url and sid):
        return ""
    return f"{base_url.rstrip('/')}/api/image/series-cover?seriesId={sid}"


def added_epoch(row: dict) -> float:
    dt = _parse_dt(row.get("created") or row.get("createdUtc"))
    return dt.timestamp() if dt else 0.0
