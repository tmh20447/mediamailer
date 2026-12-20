"""Which server supplies "recently added", now playing and users:
Tautulli (Plex) or Jellyfin/Emby directly."""
from .integrations.jellyfin import Jellyfin
from .integrations.tautulli import Tautulli


def server_type(cfg: dict) -> str:
    return (cfg.get("media_server") or {}).get("type") or "plex"


def jellyfin(cfg: dict) -> Jellyfin:
    ms = cfg.get("media_server") or {}
    return Jellyfin(ms.get("url", ""), ms.get("api_key", ""), flavor=server_type(cfg))


def source(cfg: dict):
    """Tautulli for Plex, else a Jellyfin/Emby client with the same methods."""
    if server_type(cfg) in ("jellyfin", "emby"):
        return jellyfin(cfg)
    return Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])
