"""More than one of the same service.

The main connection of each service stays in its own config section. Every
additional one is an entry in cfg["instances"]:

    {"id", "kind": server|requests|app, "option", "name", "link", "added",
     "values": {"section.key": value}}

overlay() turns an entry into a full config whose main connection *is* that
entry, so code written for one connection works on it unchanged. views() lists
the main connection and all the additional ones that way.
"""
import copy
import secrets
import time

from . import config

SERVER_SECTIONS = ("plex", "tautulli", "media_server", "watch_history")
REQUEST_SECTIONS = ("overseerr", "ombi")
APP_SECTIONS = ("audiobookshelf", "kavita", "grimmory", "komga", "shelfarr", "bookshelf", "bindery", "lidarr",
                "navidrome", "romm", "romarr", "questarr", "calibre", "calibre_web", "authentik", "organizr", "maintainerr", "uptime_kuma", "wizarr")
ARR_KEYS = ("sonarr_url", "sonarr_api_key", "radarr_url", "radarr_api_key")
STEP = {"server": "server", "requests": "requests", "app": "apps"}


def extras(cfg: dict, kind: str, options=None) -> list[dict]:
    return [i for i in cfg.get("instances") or []
            if i.get("kind") == kind and (not options or i.get("option") in options)]


def overlay(cfg: dict, inst: dict) -> dict:
    """cfg with this entry as the main connection. For reading only: never save it."""
    c, kind = dict(cfg), inst["kind"]
    for s in {"server": SERVER_SECTIONS, "requests": REQUEST_SECTIONS}.get(kind, APP_SECTIONS):
        c[s] = copy.deepcopy(config.DEFAULTS[s])
    if kind == "app":
        c["arr"] = {**cfg["arr"], **dict.fromkeys(ARR_KEYS, "")}
    for path, value in (inst.get("values") or {}).items():
        section, key = path.split(".")
        c[section][key] = value
    c["_inst"], c["_name"], c["_base"] = inst["id"], inst.get("name") or "", cfg
    if kind == "requests":
        link = next((s for s in extras(cfg, "server") if s["id"] == inst.get("link")), None)
        c["_watch"] = link["option"] if link else (cfg.get("media_server") or {}).get("type") or "plex"
    else:
        c["instances"] = []
    return c


def views(cfg: dict, kind: str, options=None) -> list[tuple[str, str, dict]]:
    """[(id, name, cfg)]; the main connection comes first with id "" and name ""."""
    main = dict(cfg) if kind == "requests" else {**cfg, "instances": []}
    return [("", "", main)] + [(i["id"], i.get("name") or "", overlay(cfg, i)) for i in extras(cfg, kind, options)]


def find(cfg: dict, inst_id: str) -> dict | None:
    return next((i for i in cfg.get("instances") or [] if i["id"] == inst_id), None)


# ------------------------------------------------------------ clients

def request_client(cfg: dict):
    """Seerr client covering every connected Seerr."""
    from .integrations.multi import MultiSeerr
    from .integrations.overseerr import Overseerr
    links = {i["id"]: i.get("link") or "" for i in extras(cfg, "requests")}
    members = []
    main = None
    for iid, name, c in views(cfg, "requests"):
        o = Overseerr(c["overseerr"].get("url"), c["overseerr"].get("api_key"))
        main = main or o
        if o.configured:
            members.append((iid, name, o))
    if not extras(cfg, "requests") or not members:
        return main
    return MultiSeerr(members, links)


def app_client(cfg: dict, key: str, make):
    """One client for every connected `key`; make(section_cfg) builds a single one."""
    from .integrations.multi import MultiList
    kind = "requests" if key == "ombi" else "app"
    found = [(i, n, make(c.get(key) or {})) for i, n, c in views(cfg, kind, [key])]
    members = [m for m in found if m[2].configured]
    return found[0][2] if len(found) == 1 or not members else MultiList(members)


def arrs(cfg: dict) -> list[tuple[str, str, object, str]]:
    """[(display name, "sonarr"|"radarr", client, id)] for every configured one."""
    from .integrations.arr import Arr
    out = []
    for iid, name, c in views(cfg, "app", ["sonarr", "radarr"]):
        for kind in ("sonarr", "radarr"):
            a = Arr(c["arr"].get(f"{kind}_url"), c["arr"].get(f"{kind}_api_key"))
            if a.configured:
                out.append((name or kind.capitalize(), kind, a, iid or kind))
    return sorted(out, key=lambda x: x[1] != "sonarr")


# ------------------------------------------------------------ editing

def _options(kind: str) -> list[dict]:
    from . import wizard
    return [o for o in wizard._BY_ID[STEP[kind]]["options"] if o["id"] != "none"]


def _history(server: str) -> list[dict]:
    from . import wizard
    return wizard._BY_ID["history"]["by_server"].get(server, [])


def build(body: dict, old: dict | None = None) -> tuple[dict | None, dict, str]:
    """Check a posted connection. Returns (entry, scratch config, error)."""
    from . import wizard
    kind, option = str(body.get("kind")), str(body.get("option"))
    opt = next((o for o in _options(kind) if o["id"] == option), None) if kind in STEP else None
    if not opt:
        return None, {}, "Pick a service first."
    scratch = copy.deepcopy(config.DEFAULTS)
    if old and old["option"] == option:     # editing: blank secrets keep what's saved
        scratch = copy.deepcopy(overlay(scratch, old))
    given = body.get("values") if isinstance(body.get("values"), dict) else {}
    error = wizard.save_step(scratch, STEP[kind], [{"option": option, "values": given}])
    used = [opt]
    if kind == "server" and not error:
        hist = next((h for h in _history(option) if h["id"] == body.get("history")), None)
        if not hist:
            return None, scratch, "Pick where watch history comes from, or None."
        error = wizard.save_step(scratch, "history", [{"option": hist["id"], "values": given}])
        used.append(hist)
    if error:
        return None, scratch, error.replace(", or skip this step", "")
    # Labels with a note, like "API key (optional)", may stay empty.
    missing = [f["label"] for o in used for f in o["fields"] if "(" not in f["label"]
               and (f["kind"] == "password" or f["path"].endswith("url")) and not wizard._get(scratch, f["path"])]
    if missing:
        return None, scratch, f"Fill in: {', '.join(missing)}."
    values = {}
    for o in used:
        for path in [*o["sets"], *(f["path"] for f in o["fields"])]:
            values[path] = wizard._get(scratch, path)
    return {"id": old["id"] if old else secrets.token_hex(3), "kind": kind, "option": option,
            "name": str(body.get("name") or "").strip()[:60], "link": str(body.get("link") or ""),
            "history": str(body.get("history") or "") if kind == "server" else "",
            "added": old["added"] if old else time.time(), "values": values}, scratch, ""


def tests(entry: dict) -> list[tuple[str, dict]]:
    """[(test name, extra body)] that check everything in this entry."""
    opt = next(o for o in _options(entry["kind"]) if o["id"] == entry["option"])
    used = [opt] + [h for h in _history(entry["option"]) if h["id"] == entry["history"]]
    return [(o["test"], dict(o.get("test_body") or {})) for o in used if o.get("test")]


def save(cfg: dict, body: dict) -> str:
    """Add or update one. Returns an error message, or "" when cfg was changed."""
    old = find(cfg, str(body.get("id") or "")) if body.get("id") else None
    if body.get("id") and not old:
        return "That connection no longer exists."
    entry, _scratch, error = build(body, old)
    if error:
        return error
    label = next(o["label"] for o in _options(entry["kind"]) if o["id"] == entry["option"])
    # Names label health checks, stats and buttons, so each must be its own.
    taken = {i["name"].lower() for i in cfg.get("instances") or [] if i is not old}
    taken |= {o["label"].lower() for k in STEP for o in _options(k)} | {"tautulli", "jellystat"}
    if entry["name"]:
        if entry["name"].lower() in taken:
            return f"“{entry['name']}” is already used. Give this one its own name, like “{entry['name']} 2”."
    else:
        n = 2
        while f"{label} {n}".lower() in taken:
            n += 1
        entry["name"] = f"{label} {n}"
    if old:
        cfg["instances"][cfg["instances"].index(old)] = entry
    else:
        cfg.setdefault("instances", []).append(entry)
    return ""


def remove(cfg: dict, inst_id: str) -> bool:
    before = len(cfg.get("instances") or [])
    cfg["instances"] = [i for i in cfg.get("instances") or [] if i["id"] != inst_id]
    for i in cfg["instances"]:
        if i.get("link") == inst_id:
            i["link"] = ""
    return len(cfg["instances"]) < before


def ui(cfg: dict) -> dict:
    """What the page needs. Secrets are listed as saved, never sent."""
    from . import wizard
    secret = {f"{s}.{k}" for s, k in config.SECRET_FIELDS}

    def clean(o):
        return {k: o[k] for k in ("id", "label", "blurb", "help", "fields", "test", "group", "unlocks") if k in o}
    items = []
    for i in cfg.get("instances") or []:
        label = next((o["label"] for k in STEP for o in _options(k) if k == i["kind"] and o["id"] == i["option"]), i["option"])
        items.append({**{k: i.get(k) or "" for k in ("id", "kind", "option", "name", "link", "history")}, "label": label,
                      "values": {p: v for p, v in i["values"].items() if p not in secret},
                      "saved": [p for p, v in i["values"].items() if p in secret and v]})
    main = wizard.SERVER_LABELS.get((cfg.get("media_server") or {}).get("type"), "Plex")
    return {"items": items, "options": {k: [clean(o) for o in _options(k)] for k in STEP},
            "history": {s: [clean(o) for o in opts] for s, opts in wizard._BY_ID["history"]["by_server"].items()},
            "servers": [{"id": "", "label": f"{main} (main)"}] + [
                {"id": i["id"], "label": i["name"]} for i in extras(cfg, "server")]}
