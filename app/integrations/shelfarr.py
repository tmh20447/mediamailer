"""Shelfarr API client (book requests).

Shelfarr exposes a small JSON API under /api/v1 authenticated with a bearer
token.  The global token from Shelfarr's Settings -> API page has admin scope,
so it can see every user's requests, which is what the admin report needs.
"""
from datetime import datetime

import httpx

# Statuses that still need someone to look at them.
OPEN_STATUSES = ("pending", "searching", "downloading", "processing",
                 "awaiting_purchase", "failed", "not_found")

STATUS_LABELS = {
    "pending": "Pending",
    "searching": "Searching",
    "not_found": "Not found",
    "downloading": "Downloading",
    "processing": "Processing",
    "completed": "Completed",
    "failed": "Failed",
    "awaiting_purchase": "Awaiting purchase",
}


class Shelfarr:
    def __init__(self, url: str, api_token: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_token = api_token or ""
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_token)

    def _get(self, path: str, **params):
        r = httpx.get(
            f"{self.base}/api/v1{path}",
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
        try:
            self._get("/requests", limit=1)
            return True
        except Exception:
            return False

    def requests(self, status: str | None = None, limit: int = 100) -> list[dict]:
        try:
            data = self._get("/requests", status=status, limit=limit)
        except Exception:
            return []
        rows = data.get("requests") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []

    def open_requests(self, limit: int = 30) -> list[dict]:
        """Requests that are not finished yet, newest first."""
        seen, out = set(), []
        for status in OPEN_STATUSES:
            for r in self.requests(status=status, limit=limit):
                rid = r.get("id")
                if rid in seen:
                    continue
                seen.add(rid)
                out.append(r)
        out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        return out[:limit]

    def completed_since(self, cutoff_epoch: float, limit: int = 100) -> list[dict]:
        """Requests fulfilled since cutoff_epoch (unix seconds)."""
        rows = []
        for r in self.requests(status="completed", limit=limit):
            when = iso_epoch(r.get("updated_at") or r.get("created_at"))
            if when >= cutoff_epoch:
                rows.append(r)
        rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
        return rows

    def counts(self) -> dict:
        """Rough per-status totals (one cheap call per status)."""
        out = {}
        for status in ("pending", "searching", "downloading", "processing",
                       "awaiting_purchase", "completed", "failed", "not_found"):
            out[status] = len(self.requests(status=status, limit=200))
        return out


def iso_epoch(value) -> float:
    """Parse an ISO-8601 timestamp to unix seconds; 0.0 if unparseable."""
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def book_title(row: dict) -> str:
    return (row.get("book") or {}).get("title") or "Unknown title"


def book_author(row: dict) -> str:
    return (row.get("book") or {}).get("author") or ""


def requested_by(row: dict) -> str:
    return (row.get("user") or {}).get("username") or "-"


def status_label(row: dict) -> str:
    st = row.get("status") or ""
    label = STATUS_LABELS.get(st, st.replace("_", " ").capitalize() or "-")
    if row.get("attention_needed"):
        label += " (needs attention)"
    return label
