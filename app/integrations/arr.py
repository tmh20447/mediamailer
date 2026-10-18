"""Sonarr / Radarr v3 API clients."""
from datetime import datetime, timedelta

import httpx


class Arr:
    def __init__(self, url: str, api_key: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _get(self, path: str, **params):
        r = httpx.get(f"{self.base}/api/v3{path}",
                      headers={"X-Api-Key": self.api_key},
                      params=params, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def ping(self) -> bool:
        try:
            self._get("/system/status")
            return True
        except Exception:
            return False

    def calendar(self, days: int = 7) -> list[dict]:
        start = datetime.utcnow().date()
        end = start + timedelta(days=days)
        try:
            return self._get("/calendar", start=str(start), end=str(end),
                             includeSeries="true", includeMovie="true") or []
        except Exception:
            return []

    def queue_problems(self) -> list[dict]:
        """Items in the download queue that are failed/stalled/warning."""
        try:
            data = self._get("/queue", page=1, pageSize=100,
                             includeUnknownSeriesItems="true",
                             includeUnknownMovieItems="true")
        except Exception:
            return []
        out = []
        for rec in data.get("records", []):
            status = (rec.get("trackedDownloadStatus") or "").lower()
            state = (rec.get("trackedDownloadState") or "").lower()
            if status in ("warning", "error") or state in ("failedpending", "failed", "stalled"):
                title = rec.get("title") or "?"
                msgs = []
                for sm in rec.get("statusMessages", []):
                    msgs.extend(sm.get("messages", []))
                out.append({"id": rec.get("id"), "title": title,
                            "status": status or state,
                            "detail": "; ".join(msgs)[:300] or rec.get("errorMessage", "")})
        return out
