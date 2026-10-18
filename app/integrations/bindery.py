"""Bindery API client (author/book manager — the Readarr-shaped one).

Bindery's API lives under /api/v1 and mirrors the *arr convention:

    GET /api/v1/system/status   -> {"version": "sha-...", "commit": ..., ...}
    GET /api/v1/author          -> {"items": [...]}
    GET /api/v1/book            -> {"items": [...]}
    GET /api/v1/history         -> {"items": [...]}   (eventType per row)
    GET /api/v1/wanted/missing  -> [ ... ]            (bare list, not enveloped)
    GET /api/v1/queue           -> {"items": [...]}

Auth: unauthenticated calls return 401.  This client sends the *arr-standard
`X-Api-Key` header when an API key is configured, and can otherwise fall back
to a username/password form login that keeps the session cookie — Bindery
exposes no endpoint that hands out an API key, so some installs only have the
login path available.
"""
from datetime import datetime, timedelta, timezone

import httpx


class Bindery:
    def __init__(self, url: str, api_key: str = "", username: str = "",
                 password: str = "", timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.username = username or ""
        self.password = password or ""
        self.timeout = timeout
        self._client: httpx.Client | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base and (self.api_key or (self.username and self.password)))

    # ---------- transport ----------

    def _session(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout, follow_redirects=True)
            if not self.api_key and self.username:
                self._login(self._client)
        return self._client

    def _login(self, client: httpx.Client) -> None:
        """Form login — best effort, so a wrong path just leaves us unauthed."""
        for path in ("/api/v1/login", "/login"):
            try:
                r = client.post(f"{self.base}{path}",
                                data={"username": self.username,
                                      "password": self.password})
                if r.status_code < 400:
                    return
            except Exception:
                continue

    def _headers(self) -> dict:
        h = {"Accept": "application/json"}
        if self.api_key:
            h["X-Api-Key"] = self.api_key
        return h

    def _get(self, path: str, **params):
        r = self._session().get(
            f"{self.base}/api/v1{path}",
            headers=self._headers(),
            params={k: v for k, v in params.items() if v not in (None, "")},
        )
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _rows(data) -> list[dict]:
        """Bindery returns {"items": [...]} on most routes and a bare list on
        /wanted/missing — accept either."""
        if isinstance(data, dict):
            rows = data.get("items") or data.get("records") or []
        else:
            rows = data
        return rows if isinstance(rows, list) else []

    def ping(self) -> bool:
        try:
            self._get("/system/status")
            # /system/status answers without auth on some builds, so make one
            # call that genuinely requires it.
            self._get("/author", page=1, pageSize=1)
            return True
        except Exception:
            return False

    def version(self) -> str:
        try:
            return (self._get("/system/status") or {}).get("version", "")
        except Exception:
            return ""

    # ---------- library ----------

    def authors(self, limit: int = 500) -> list[dict]:
        try:
            return self._rows(self._get("/author", page=1, pageSize=limit))
        except Exception:
            return []

    def books(self, limit: int = 500, page: int = 1) -> list[dict]:
        try:
            return self._rows(self._get("/book", page=page, pageSize=limit))
        except Exception:
            return []

    def missing(self, limit: int = 100) -> list[dict]:
        try:
            return self._rows(self._get("/wanted/missing", page=1, pageSize=limit))[:limit]
        except Exception:
            return []

    def queue(self, limit: int = 100) -> list[dict]:
        try:
            return self._rows(self._get("/queue", page=1, pageSize=limit))
        except Exception:
            return []

    def history(self, limit: int = 100) -> list[dict]:
        try:
            return self._rows(self._get("/history", page=1, pageSize=limit))
        except Exception:
            return []

    # ---------- derived ----------

    def recently_added(self, days: int = 7, limit: int = 50) -> list[dict]:
        """Books whose file landed in the last `days`, newest first.

        Bindery has no calendar route, so this reads the history feed and keeps
        `bookFileImported` events — the moment a book actually became readable.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        by_book, out = {}, []
        for row in self.history(limit=max(limit * 4, 200)):
            if row.get("eventType") not in ("bookFileImported", "downloadFolderImported"):
                continue
            when = _parse_dt(row.get("date") or row.get("eventDate"))
            if not when or when < cutoff:
                continue
            bid = row.get("bookId")
            if bid in by_book:
                continue
            by_book[bid] = when
            out.append({**row, "_added": when.timestamp()})
        out.sort(key=lambda r: r.get("_added", 0), reverse=True)
        return out[:limit]

    def counts(self) -> dict:
        """Totals for the admin report."""
        books = self.books(limit=2000)
        have = [b for b in books if b.get("filePath")]
        return {
            "authors": len(self.authors()),
            "books": len(books),
            "have": len(have),
            "missing": len(books) - len(have),
            "queue": len(self.queue()),
        }

    def author_books_since(self, author_id: int, since_epoch: float) -> list[dict]:
        """Books by one author that arrived after `since_epoch` — the input to
        per-user author-follow alerts."""
        out = []
        for b in self.books(limit=2000):
            if b.get("authorId") != author_id or not b.get("filePath"):
                continue
            when = _parse_dt(b.get("releaseDate"))
            if when and when.timestamp() >= since_epoch:
                out.append(b)
        return out


# ---------- helpers ----------

def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def book_title(row: dict) -> str:
    return row.get("title") or row.get("sourceTitle") or "Unknown title"


def book_author(row: dict, authors_by_id: dict | None = None) -> str:
    if authors_by_id:
        a = authors_by_id.get(row.get("authorId"))
        if a:
            return a.get("authorName") or ""
    return row.get("authorName") or ""


def book_cover_url(row: dict) -> str:
    return row.get("imageUrl") or ""


def book_narrator(row: dict) -> str:
    return row.get("narrator") or ""


def is_audiobook(row: dict) -> bool:
    return (row.get("mediaType") or "").lower() in ("audiobook", "audio")
