"""Overseerr API client (for user emails + optional request polling)."""
import httpx


class Overseerr:
    def __init__(self, url: str, api_key: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _get(self, path: str, **params):
        r = httpx.get(
            f"{self.base}/api/v1{path}",
            headers={"X-Api-Key": self.api_key},
            params=params,
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()

    def ping(self) -> bool:
        try:
            self._get("/status")
            return True
        except Exception:
            return False

    def users(self):
        out, skip = [], 0
        while True:
            data = self._get("/user", take=100, skip=skip)
            results = data.get("results", [])
            out.extend(results)
            if len(out) >= data.get("pageInfo", {}).get("results", 0) or not results:
                break
            skip += 100
        return out

    def requests(self, limit: int = 2000, filter_: str = "all"):
        """Every request, newest first.

        Each row carries `requestedBy` (plexUsername / email), `createdAt`,
        and a `media` object whose `ratingKey` links the request back to the
        Plex item once it has been imported — that link is what lets us tell
        whether the person who asked for something ever actually played it.
        """
        out, skip = [], 0
        while len(out) < limit:
            data = self._get("/request", take=100, skip=skip,
                             filter=filter_, sort="added")
            results = data.get("results", [])
            out.extend(results)
            total = data.get("pageInfo", {}).get("results", 0)
            if not results or len(out) >= total:
                break
            skip += 100
        return out[:limit]

    def request(self, request_id):
        return self._get(f"/request/{int(request_id)}")

    def software_requests(self, limit: int = 500):
        """SeerrNG game/software requests, newest first ([] on other Seerr versions)."""
        out, skip = [], 0
        while len(out) < limit:
            try:
                data = self._get("/request/software/status", take=100, skip=skip)
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (400, 404):
                    return out
                raise
            rows = data.get("results") or []
            out.extend(r["request"] | {"status": r.get("status") or r["request"].get("status")}
                       for r in rows if r.get("request"))
            skip += 100
            if not rows or (data.get("pageInfo") or {}).get("page", 1) >= (data.get("pageInfo") or {}).get("pages", 1):
                break
        return out[:limit]

    def user_email_map(self):
        """plexUsername/displayName -> email"""
        m = {}
        for u in self.users():
            email = u.get("email")
            if not email:
                continue
            for key in (u.get("plexUsername"), u.get("jellyfinUsername"), u.get("displayName"), u.get("username")):
                if key:
                    m[key.lower()] = email
        return m
