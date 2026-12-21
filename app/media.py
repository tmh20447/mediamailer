"""Which server supplies "recently added", now playing and users:
Tautulli (Plex) or Jellyfin/Emby/Silo directly. And which one supplies
watch history: Tautulli on Plex, a watch_history provider elsewhere."""
from .integrations.jellyfin import Jellyfin
from .integrations.tautulli import Tautulli

JELLY_TYPES = ("jellyfin", "emby", "silo")


def server_type(cfg: dict) -> str:
    return (cfg.get("media_server") or {}).get("type") or "plex"


def is_jelly(cfg: dict) -> bool:
    """Jellyfin, Emby or Silo (via its Jellyfin-compatible API)."""
    return server_type(cfg) in JELLY_TYPES


def has_server(cfg: dict) -> bool:
    if server_type(cfg) == "plex":
        return bool((cfg.get("plex") or {}).get("token"))
    ms = cfg.get("media_server") or {}
    return server_type(cfg) != "none" and bool(ms.get("url") and ms.get("api_key"))


def watch_label(cfg: dict) -> str:
    """Button text for something that's ready to watch."""
    st = server_type(cfg)
    return "View request" if st == "none" else f"Watch on {st.capitalize()}"


def jellyfin(cfg: dict) -> Jellyfin:
    ms = cfg.get("media_server") or {}
    return Jellyfin(ms.get("url", ""), ms.get("api_key", ""), flavor=server_type(cfg))


def source(cfg: dict):
    """Tautulli for Plex, else a Jellyfin/Emby/Silo client with the same methods."""
    if is_jelly(cfg):
        return jellyfin(cfg)
    return Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])


def history_provider_name(cfg: dict) -> str:
    """tautulli | playback_reporting | jellystat | silo | none."""
    wh = cfg.get("watch_history") or {}
    p = (wh.get("provider") or "auto").lower()
    st = server_type(cfg)
    if st == "none":
        return "none"
    if p == "auto":
        if st == "plex":
            return "tautulli"
        if st == "silo":
            return "silo"
        return "playback_reporting"
    if p == "tautulli" and st != "plex":
        return "none"  # Tautulli only reads Plex
    return p


def history_source(cfg: dict):
    """Something with Tautulli's methods that holds watch history.

    Plex -> Tautulli. Jellyfin/Emby -> Playback Reporting (through the media
    server) or Jellystat. Silo -> Silo's own playback history.
    """
    name = history_provider_name(cfg)
    if name == "tautulli":
        return Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])
    from .integrations import watch_history as wh
    server = jellyfin(cfg) if is_jelly(cfg) else None
    c = cfg.get("watch_history") or {}
    if name == "playback_reporting":
        return wh.PlaybackReporting(server)
    if name == "jellystat":
        return wh.Jellystat(c.get("url", ""), c.get("api_key", ""), server)
    if name == "silo":
        url = c.get("url") or ""
        key = c.get("api_key") or (cfg.get("media_server") or {}).get("api_key", "")
        return wh.Silo(url, key, server)
    return wh.HistoryProvider(server)  # configured == False: jobs skip politely


def history_label(cfg: dict) -> str:
    from .integrations.watch_history import PROVIDERS
    name = history_provider_name(cfg)
    return "Tautulli" if name == "tautulli" else PROVIDERS.get(name, "watch history")
