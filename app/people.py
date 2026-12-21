"""Bringing in people from other services, and joining accounts that are one person.

The media server's users are always in the directory (userdir.py). Two config
sections add to that:

    people: {user name: {"name", "email", "from"}}   imported from another service
    merges: {other user name, lower case: main user name}

A merged account's emails, plays and requests count for the main one, and only
the main one's address gets email.
"""
from . import db, userdir
from .instances import views


def _seerr(c):
    from .integrations.overseerr import Overseerr
    o = Overseerr(c["overseerr"].get("url"), c["overseerr"].get("api_key"))
    return o, lambda: [(u.get("username") or u.get("plexUsername") or u.get("jellyfinUsername") or u.get("displayName"),
                        u.get("displayName"), u.get("email")) for u in o.users()]


def _simple(cls, section, secret, module, name="username", label="name"):
    def make(c):
        import importlib
        s = c.get(section) or {}
        client = getattr(importlib.import_module(f"app.integrations.{module}"), cls)(s.get("url", ""), s.get(secret, ""))
        return client, lambda: [(u.get(name), u.get(label), u.get("email")) for u in client.users()]
    return make


def _registry(key):
    def make(c):
        from .integrations import registry
        client = registry.BY_KEY[key]["make"](c.get(key) or {})
        return client, lambda: [(u.get("username"), u.get("name") or u.get("alias"), u.get("email")) for u in client.users()]
    return make


# (id, label, kind of connection, make(cfg) -> (client, rows))
SERVICES = [
    ("overseerr", None, "requests", _seerr),
    ("ombi", "Ombi", "requests", _registry("ombi")),
    ("wizarr", "Wizarr", "app", _registry("wizarr")),
    ("authentik", "Authentik", "app", _registry("authentik")),
    ("organizr", "Organizr", "app", _simple("Organizr", "organizr", "api_key", "organizr")),
    ("audiobookshelf", "Audiobookshelf", "app", _simple("Audiobookshelf", "audiobookshelf", "api_token", "audiobookshelf")),
    ("kavita", "Kavita", "app", _simple("Kavita", "kavita", "api_key", "kavita")),
    ("grimmory", "Grimmory", "app", _registry("grimmory")),
    ("komga", "Komga", "app", _registry("komga")),
    ("romm", "RomM", "app", _registry("romm")),
]


def sources(cfg: dict) -> list[dict]:
    """[{id, label}] of every connected service with a list of users to import."""
    from .names import names
    out = []
    for key, label, kind, make in SERVICES:
        for iid, name, c in views(cfg, kind, None if kind == "requests" else [key]):
            if make(c)[0].configured:
                out.append({"id": f"{key}~{iid}", "label": name or label or names(c)["seerr"]})
    return out


def fetch(cfg: dict, source: str) -> list[dict]:
    """[{username, name, email}] from one service."""
    key, _, iid = source.partition("~")
    _k, _l, kind, make = next(s for s in SERVICES if s[0] == key)
    c = next(c for i, _n, c in views(cfg, kind, None if kind == "requests" else [key]) if i == iid)
    out, seen = [], set()
    for username, name, email in make(c)[1]():
        username, email = str(username or email or "").strip(), str(email or "").strip()
        if username and username.lower() not in seen:
            seen.add(username.lower())
            out.append({"username": username, "name": str(name or username), "email": email if "@" in email else ""})
    return sorted(out, key=lambda u: u["username"].lower())


def preview(cfg: dict, source: str) -> list[dict]:
    """fetch(), plus who each one probably is: `same` names the person already in
    the directory, `known` means there's nothing to add."""
    people = userdir.get_users(cfg)
    names = {n.lower(): p for p in people for n in userdir.all_names(p)}
    emails = {e.lower(): p for p in people for e in [p["email"], *p.get("other_emails", [])] if e}
    friendly: dict = {}
    for p in people:
        friendly.setdefault(str(p["friendly_name"]).lower(), p)
    out = []
    for u in fetch(cfg, source):
        named = names.get(u["username"].lower())
        same = named or emails.get(u["email"].lower()) or friendly.get(u["name"].lower()) or friendly.get(u["username"].lower())
        out.append({**u, "same": same["username"] if same else "",
                    "known": bool(named and (not u["email"] or u["email"].lower() in
                                             {e.lower() for e in [named["email"], *named.get("other_emails", [])]}))})
    return out


def do_import(cfg: dict, source: str, picks: list[dict]) -> int:
    """picks: [{username, into}]; into is the person they already are, or "" for someone new."""
    label = next((s["label"] for s in sources(cfg) if s["id"] == source), "")
    found = {u["username"]: u for u in fetch(cfg, source)}
    people = {n.lower(): p["username"] for p in userdir.get_users(cfg) for n in userdir.all_names(p)}
    done = 0
    for pick in picks:
        u, into = found.get(str(pick.get("username"))), people.get(str(pick.get("into") or "").lower(), "")
        if not u:
            continue
        cfg.setdefault("people", {})[u["username"]] = {"name": u["name"], "email": u["email"], "from": label}
        db.add_known_user(u["username"], welcomed=False)    # they've been around: no welcome email
        if into and into.lower() != u["username"].lower():
            merge(cfg, into, [u["username"]])
        done += 1
    return done


def merge(cfg: dict, main: str, others: list[str], email: str = "") -> None:
    """Make every name in others part of main. Opting out of an email carries over."""
    merges, overrides = cfg.setdefault("merges", {}), cfg.setdefault("user_overrides", {})
    merges.pop(main.lower(), None)
    keep = overrides.setdefault(main, {})
    for name in others:
        if name.lower() == main.lower():
            continue
        for alias, target in list(merges.items()):      # whoever was part of them comes along
            if target.lower() == name.lower():
                merges[alias] = main
        merges[name.lower()] = main
        old = overrides.get(name) or {}
        for k in ("digest_optout", "inactivity_optout", "calendar_optout"):
            if old.get(k):
                keep[k] = True
        if old.get("push_url") and not keep.get("push_url"):
            keep.update(push_url=old["push_url"], notify_via=old.get("notify_via") or "email")
    if email:
        keep["email"] = email


def separate(cfg: dict, name: str) -> None:
    (cfg.get("merges") or {}).pop(name.lower(), None)


def remove(cfg: dict, name: str) -> bool:
    """Forget someone who was imported. People on the media server always come back."""
    if name not in (cfg.get("people") or {}):
        return False
    cfg["people"].pop(name)
    cfg.get("user_overrides", {}).pop(name, None)
    separate(cfg, name)
    for alias, target in list((cfg.get("merges") or {}).items()):
        if target.lower() == name.lower():
            cfg["merges"].pop(alias)
    return True
