"""Bookshelf API client — the Readarr fork that replaced Bindery.

Bookshelf (pennydreadful/bookshelf, BookshelfNG image) speaks the Readarr v1
API with an X-Api-Key header:

    GET /api/v1/system/status            -> {"appName": "Readarr", "version": ...}
    GET /api/v1/author                   -> [ {id, authorName, ...}, ... ]
    GET /api/v1/book                     -> [ {id, title, authorId, statistics, images, ...} ]
    GET /api/v1/history?page=&pageSize=  -> {"records": [ {eventType, date, bookId, ...} ]}
    GET /api/v1/queue?page=&pageSize=    -> {"records": [...]}
    GET /api/v1/wanted/missing           -> {"records": [...]}

The public surface mirrors integrations/bindery.py so jobs/books.py can use
either one interchangeably.
"""
from datetime import datetime, timedelta, timezone

import httpx

IMPORT_EVENTS = ("bookFileImported", "downloadFolderImported", "downloadImported")


class Bookshelf:
    def __init__(self, url: str, api_key: str, timeout: float = 20.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    # ---------- transport ----------

    def _get(self, path: str, **params):
        r = httpx.get(
            f"{self.base}/api/v1{path}",
            headers={"X-Api-Key": self.api_key, "Accept": "application/json"},
            params={k: v for k, v in params.items() if v not in (None, "")},
            timeout=self.timeout,
            follow_redirects=True,
        )
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _rows(data) -> list[dict]:
        if isinstance(data, dict):
            rows = data.get("records") or data.get("items") or []
        else:
            rows = data
        return rows if isinstance(rows, list) else []

    def ping(self) -> bool:
        try:
            self._get("/system/status")
            return True
        except Exception:
            return False

    def version(self) -> str:
        try:
            s = self._get("/system/status") or {}
            return f"{s.get('appName', 'Bookshelf')} {s.get('version', '')}".strip()
        except Exception:
            return ""

    # ---------- library ----------

    def authors(self, limit: int = 5000) -> list[dict]:
        try:
            return self._rows(self._get("/author"))[:limit]
        except Exception:
            return []

    def books(self, limit: int = 20000, page: int = 1) -> list[dict]:
        try:
            return self._rows(self._get("/book"))[:limit]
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

    def history(self, limit: int = 200) -> list[dict]:
        try:
            return self._rows(self._get("/history", page=1, pageSize=limit,
                                        sortKey="date", sortDirection="descending"))
        except Exception:
            return []

    # ---------- derived ----------

    def recently_added(self, days: int = 7, limit: int = 50) -> list[dict]:
        """Books whose file was imported in the last days, newest first."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        books_by_id = {}
        seen, out = set(), []
        for row in self.history(limit=max(limit * 4, 200)):
            if row.get("eventType") not in IMPORT_EVENTS:
                continue
            when = _parse_dt(row.get("date"))
            if not when or when < cutoff:
                continue
            bid = row.get("bookId")
            if bid in seen:
                continue
            seen.add(bid)
            book = row.get("book")
            if not book:
                if not books_by_id:
                    books_by_id = {b.get("id"): b for b in self.books()}
                book = books_by_id.get(bid) or {}
            merged = {**book, **{k: v for k, v in row.items() if k != "book"}}
            merged["title"] = book.get("title") or row.get("sourceTitle") or "Unknown title"
            merged["_added"] = when.timestamp()
            out.append(merged)
        out.sort(key=lambda r: r.get("_added", 0), reverse=True)
        return out[:limit]

    def counts(self) -> dict:
        books = self.books()
        have = [b for b in books if _has_file(b)]
        return {
            "authors": len(self.authors()),
            "books": len(books),
            "have": len(have),
            "missing": len(books) - len(have),
            "queue": len(self.queue()),
        }

    def author_books_since(self, author_id: int, since_epoch: float) -> list[dict]:
        out = []
        for b in self.books():
            if b.get("authorId") != author_id or not _has_file(b):
                continue
            when = _parse_dt(b.get("releaseDate")) or _parse_dt(b.get("added"))
            if when and when.timestamp() >= since_epoch:
                out.append(b)
        return out


# ---------- helpers (same names as bindery.py) ----------

def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _has_file(b: dict) -> bool:
    st = b.get("statistics") or {}
    return bool(st.get("bookFileCount") or st.get("ebookFileCount")
                or st.get("audiobookFileCount") or b.get("filePath"))


def book_title(row: dict) -> str:
    return row.get("title") or row.get("sourceTitle") or "Unknown title"


def book_author(row: dict, authors_by_id: dict | None = None) -> str:
    if authors_by_id:
        a = authors_by_id.get(row.get("authorId"))
        if a:
            return a.get("authorName") or ""
    return row.get("authorName") or ""


def book_cover_url(row: dict) -> str:
    """Public (remote) cover URL only — never the LAN /MediaCover path."""
    for img in row.get("images") or []:
        if img.get("coverType") == "cover" and img.get("remoteUrl"):
            return img["remoteUrl"]
    return ""


def book_narrator(row: dict) -> str:
    return row.get("narrator") or ""


def is_audiobook(row: dict) -> bool:
    st = row.get("statistics") or {}
    return bool(st.get("audiobookFileCount"))
