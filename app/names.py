"""What to call things, based on which services are actually set up."""
from . import config, media, themes

SEERR = {"seerrng": "SeerrNG", "seerr": "Seerr", "overseerr": "Overseerr", "jellyseerr": "Jellyseerr"}


def names(cfg: dict) -> dict:
    """server / requests / history are "" when that service isn't connected; the
    *_or versions always read as a phrase. With several connected they're joined."""
    from .instances import views
    types, reqs = [], []
    for _i, _n, c in media.server_views(cfg):
        if media.has_main_server(c):
            types.append(media.server_type(c))
    for _i, _n, c in views(cfg, "requests"):
        if (c.get("overseerr") or {}).get("url"):
            reqs.append(SEERR.get(c["overseerr"].get("flavor") or "", "Seerr"))
        elif (c.get("ombi") or {}).get("url"):
            reqs.append("Ombi")
    servers, reqs = list(dict.fromkeys(t.capitalize() for t in types)), list(dict.fromkeys(reqs))
    history = media.history_label(cfg) if media.history_source(cfg).configured else ""
    server, requests = " or ".join(servers), " or ".join(reqs)
    return {"type": media.server_type(cfg), "types": types, "server": server, "requests": requests, "history": history,
            "seerr": SEERR.get((cfg.get("overseerr") or {}).get("flavor") or "", "Seerr"),
            "server_or": server or "your media server", "requests_or": requests or "your request app",
            "history_or": history or "a watch history source",
            "sources": [*servers, *(history.split(" and ") if history else []), *reqs]}


def install(templates) -> None:
    """Give a page environment sys_names() and theme_css()."""
    templates.env.globals["sys_names"] = lambda: names(config.load())
    templates.env.globals["theme_css"] = lambda: themes.css(config.load()["app"].get("theme") or themes.DEFAULT)
