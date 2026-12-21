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


def has_main_server(cfg: dict) -> bool:
    if server_type(cfg) == "plex":
        return bool((cfg.get("plex") or {}).get("token"))
    ms = cfg.get("media_server") or {}
    return server_type(cfg) != "none" and bool(ms.get("url") and ms.get("api_key"))


def server_views(cfg: dict) -> list[tuple[str, str, dict]]:
    """(id, name, cfg) for every media server, the main one first. See instances.py."""
    from .instances import views
    return views(cfg, "server")


def has_server(cfg: dict) -> bool:
    return any(has_main_server(c) for _i, _n, c in server_views(cfg))


def _all(cfg: dict, single):
    """single(cfg) for one server, or all of them behind one client."""
    vs = server_views(cfg)
    main = single(vs[0][2])
    if len(vs) == 1:
        return main
    from .integrations.multi import MultiMedia
    members = [(i, n, c) for i, n, c in [("", "", main)] + [(i, n, single(c)) for i, n, c in vs[1:]] if c.configured]
    if not members:
        return main
    return MultiMedia(members, plex={i for i, _n, c in vs if server_type(c) == "plex"},
                      since={i["id"]: i.get("added") or 0 for i in cfg.get("instances") or []})


def down_servers(cfg: dict) -> list[str]:
    """With several servers: the ones not answering right now. Jobs that act on
    "hasn't watched" or "is new" wait, since missing data would look like that."""
    vs = server_views(cfg)
    if len(vs) == 1:
        return []
    down = []
    for _i, name, c in vs:
        for client in (_source(c), _history_source(c)):
            if client.configured and not client.ping():
                down.append(name or server_type(c).capitalize())
                break
    return down


def watch_label(cfg: dict) -> str:
    """Button text for something that's ready to watch."""
    st = cfg.get("_watch") or server_type(cfg)   # _watch: the server a second Seerr adds to
    return "View request" if st == "none" else f"Watch on {st.capitalize()}"


def jellyfin(cfg: dict) -> Jellyfin:
    ms = cfg.get("media_server") or {}
    return Jellyfin(ms.get("url", ""), ms.get("api_key", ""), flavor=server_type(cfg))


def source(cfg: dict):
    """Recently added, now playing, users and libraries from every media server."""
    return _all(cfg, _source)


def _source(cfg: dict):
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
    """Watch history from every media server."""
    return _all(cfg, _history_source)


def _history_source(cfg: dict):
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


def _history_label(cfg: dict) -> str:
    from .integrations.watch_history import PROVIDERS
    name = history_provider_name(cfg)
    return "Tautulli" if name == "tautulli" else PROVIDERS.get(name, "watch history")


def history_label(cfg: dict) -> str:
    """"Tautulli", or "Tautulli and Jellystat" when several are connected."""
    labels = [_history_label(c) for _i, _n, c in server_views(cfg) if _history_source(c).configured]
    return " and ".join(dict.fromkeys(labels)) or _history_label(cfg)
