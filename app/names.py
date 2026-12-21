"""What to call things, based on which services are actually set up."""
from . import config, media, themes

SEERR = {"seerrng": "SeerrNG", "seerr": "Seerr", "overseerr": "Overseerr", "jellyseerr": "Jellyseerr"}


def names(cfg: dict) -> dict:
    """server / requests / history are "" when that service isn't connected; the
    *_or versions always read as a phrase."""
    seerr = SEERR.get((cfg.get("overseerr") or {}).get("flavor") or "", "Seerr")
    server = media.server_type(cfg).capitalize() if media.has_server(cfg) else ""
    requests = (seerr if (cfg.get("overseerr") or {}).get("url")
                else "Ombi" if (cfg.get("ombi") or {}).get("url") else "")
    provider = media.history_provider_name(cfg)
    history = "" if provider == "none" or not media.history_source(cfg).configured else media.history_label(cfg)
    return {"type": media.server_type(cfg), "server": server, "requests": requests, "history": history, "seerr": seerr,
            "server_or": server or "your media server", "requests_or": requests or "your request app",
            "history_or": history or "a watch history source",
            "sources": [x for x in (server, history, requests) if x]}


def install(templates) -> None:
    """Give a page environment sys_names() and theme_css()."""
    templates.env.globals["sys_names"] = lambda: names(config.load())
    templates.env.globals["theme_css"] = lambda: themes.css(config.load()["app"].get("theme") or themes.DEFAULT)
