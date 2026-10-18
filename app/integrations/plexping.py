"""Minimal Plex reachability check."""
import httpx


def plex_up(url: str, token: str, timeout: float = 10.0) -> bool:
    if not url or url == "http://":
        return False
    try:
        r = httpx.get(
            f"{url.rstrip('/')}/identity",
            headers={"X-Plex-Token": token} if token else {},
            timeout=timeout,
        )
        return r.status_code < 500
    except Exception:
        return False


def remote_access_ok(url: str, token: str, timeout: float = 10.0) -> bool | None:
    """True/False for Plex remote access mapping; None if undeterminable."""
    if not url or not token:
        return None
    try:
        r = httpx.get(f"{url.rstrip('/')}/myplex/account",
                      headers={"X-Plex-Token": token, "Accept": "application/json"},
                      timeout=timeout)
        r.raise_for_status()
        acct = r.json().get("MyPlex", r.json().get("MediaContainer", {}))
        state = str(acct.get("mappingState", "")).lower()
        if state:
            return state == "mapped"
        return None
    except Exception:
        return None


def plex_server_name(url: str, token: str, timeout: float = 10.0) -> str | None:
    try:
        r = httpx.get(
            f"{url.rstrip('/')}/identity",
            headers={"X-Plex-Token": token, "Accept": "application/json"},
            timeout=timeout,
        )
        r.raise_for_status()
        return r.json().get("MediaContainer", {}).get("friendlyName")
    except Exception:
        return None
