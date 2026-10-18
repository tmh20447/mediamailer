"""Organizr v2 API client (user directory source)."""
import httpx


class Organizr:
    def __init__(self, url: str, api_key: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _get(self, path: str):
        r = httpx.get(f"{self.base}/api/v2{path}",
                      headers={"Token": self.api_key},
                      timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def ping(self) -> bool:
        try:
            self._get("/ping")
            return True
        except Exception:
            try:
                return bool(self.users())
            except Exception:
                return False

    def users(self) -> list[dict]:
        """Returns [{username, email}] — tolerant of Organizr response shapes."""
        data = self._get("/users")
        candidates = []
        def walk(node):
            if isinstance(node, list):
                if node and isinstance(node[0], dict) and (
                        "username" in node[0] or "email" in node[0]):
                    candidates.extend(node)
                else:
                    for x in node:
                        walk(x)
            elif isinstance(node, dict):
                for v in node.values():
                    walk(v)
        walk(data)
        out = []
        for u in candidates:
            uname = u.get("username") or u.get("plex_username") or u.get("name")
            email = u.get("email")
            if uname or email:
                out.append({"username": uname or "", "email": email or ""})
        return out
