"""Unified user directory: Tautulli or Jellyfin/Emby/Silo (+ watch history), Overseerr, Organizr, Authentik, Ombi and manual overrides."""
from .integrations.organizr import Organizr
from .integrations.tautulli import Tautulli


def get_users(cfg: dict) -> list[dict]:
    """[{username, friendly_name, email, sources, email_source, last_seen, ...}]

    One row per person: the same user name, or the same email address, on several
    media servers is one person. `aliases` holds their other user names."""
    from . import media
    from .instances import request_client, views
    cfg = cfg.get("_base") or cfg     # called for one of several request apps: still use them all
    overrides = cfg.get("user_overrides", {})
    servers = media.server_views(cfg)

    users: dict[str, dict] = {}
    by_lower: dict[str, str] = {}

    def rec_for(uname: str) -> dict:
        uname = by_lower.setdefault(uname.lower(), uname) if len(servers) > 1 else uname
        return users.setdefault(uname, {
            "username": uname, "friendly_name": uname, "email": "",
            "sources": [], "email_source": "", "last_seen": None, "is_active": True,
        })

    for _id, _name, c in servers:
        found: dict[str, dict] = {}     # this server's people, merged into users below
        _from_server(c, found)
        for uname, new in found.items():
            known = uname in users or uname.lower() in by_lower
            rec = rec_for(uname)
            if not known:
                rec.update(new, username=rec["username"])
                continue
            rec["is_active"] = rec["is_active"] or new["is_active"]
            if float(new["last_seen"] or 0) > float(rec["last_seen"] or 0):
                rec["last_seen"] = new["last_seen"]
            if new["email"] and not rec["email"]:
                rec["email"], rec["email_source"] = new["email"], new["email_source"]
            rec["sources"] += [x for x in new["sources"] if x not in rec["sources"]]

    o = request_client(cfg)
    if o.configured:
        try:
            omap = o.user_email_map()
            for uname, rec in users.items():
                email = omap.get(uname.lower())
                if email:
                    rec["sources"].append("overseerr")
                    if not rec["email"]:
                        rec["email"] = email
                        rec["email_source"] = "overseerr"
        except Exception:
            pass

    for _id, _name, c in views(cfg, "app", ["organizr"]):
        z = Organizr(c.get("organizr", {}).get("url", ""), c.get("organizr", {}).get("api_key", ""))
        if not z.configured:
            continue
        try:
            zmap = {zu["username"].lower(): zu.get("email", "") for zu in z.users() if zu.get("username")}
            for uname, rec in users.items():
                if zmap.get(uname.lower()) is not None:
                    if "organizr" not in rec["sources"]:
                        rec["sources"].append("organizr")
                    if zmap[uname.lower()] and not rec["email"]:
                        rec["email"] = zmap[uname.lower()]
                        rec["email_source"] = "organizr"
        except Exception:
            pass

    # Wizarr, Authentik and Ombi only fill in email addresses for users the media
    # server already knows (matched by user name, case-insensitive), so an
    # SSO account that never streams doesn't start getting newsletters.
    from .integrations import registry
    for key in ("wizarr", "authentik", "ombi"):
        c = registry.client(cfg, key)
        if not c.configured:
            continue
        try:
            emap = {}
            for u in c.users():
                if u.get("email"):
                    for k in (u.get("username"), u.get("name"), u.get("alias")):
                        if k:
                            emap.setdefault(str(k).lower(), u["email"])
            for uname, rec in users.items():
                email = emap.get(uname.lower()) or emap.get(str(rec.get("friendly_name") or "").lower())
                if email:
                    rec["sources"].append(key)
                    if not rec["email"]:
                        rec["email"] = email
                        rec["email_source"] = key
        except Exception:
            pass

    names = {n.lower(): n for n in users}
    for uname, p in (cfg.get("people") or {}).items():
        rec = rec_for(names.get(uname.lower(), uname))
        if rec["friendly_name"] == rec["username"] and p.get("name"):
            rec["friendly_name"] = p["name"]
        if p.get("from") and p["from"] not in rec["sources"]:
            rec["sources"].append(p["from"])
        rec["imported"] = uname
        if p.get("email") and not rec["email"]:
            rec["email"], rec["email_source"] = p["email"], p.get("from") or "import"
        elif p.get("email") and p["email"].lower() != rec["email"].lower():
            rec.setdefault("other_emails", []).append(p["email"])

    for uname, ov in overrides.items():
        rec = rec_for(uname)
        if ov.get("email"):
            if rec["email"] and rec["email"].lower() != ov["email"].lower():
                rec.setdefault("other_emails", []).append(rec["email"])
            rec["email"] = ov["email"]
            rec["email_source"] = "manual"
        rec["digest_optout"] = bool(ov.get("digest_optout", False))
        rec["inactivity_optout"] = bool(ov.get("inactivity_optout", False))
        rec["calendar_optout"] = bool(ov.get("calendar_optout", False))

    for rec in users.values():
        rec.setdefault("digest_optout", False)
        rec.setdefault("inactivity_optout", False)
        rec.setdefault("calendar_optout", False)
        if not rec["sources"]:
            rec["sources"] = ["manual"]

    # Accounts someone joined by hand. The main one's settings count.
    names = {n.lower(): n for n in users}
    for alias, main in (cfg.get("merges") or {}).items():
        target = users.get(names.get(main.lower(), ""))
        if not target:
            continue        # the main account is gone: show the other one again
        other = users.pop(names.get(alias, ""), None) if names.get(alias) != target["username"] else None
        _fold(target, other or {"username": alias})
        target.setdefault("merged", []).append(other["username"] if other else alias)

    rows = sorted(users.values(), key=lambda r: r["username"].lower())
    return _merge_people(rows) if len(servers) > 1 else rows


def _merge_people(rows: list[dict]) -> list[dict]:
    """Different user names with one email address are one person: they get each
    email once, and count as active if any of the names is."""
    out: list[dict] = []
    by_email: dict[str, dict] = {}
    for r in rows:
        first = by_email.get(r["email"].strip().lower()) if r["email"] else None
        if not first:
            out.append(r)
            if r["email"]:
                by_email[r["email"].strip().lower()] = r
            continue
        _fold(first, r)
        for k in ("digest_optout", "inactivity_optout", "calendar_optout"):
            first[k] = first[k] or r[k]
    return out


def _fold(main: dict, other: dict) -> None:
    """other is the same person as main."""
    main.setdefault("aliases", []).extend([other["username"], *other.get("aliases", [])])
    if float(other.get("last_seen") or 0) > float(main["last_seen"] or 0):
        main["last_seen"] = other["last_seen"]
    main["is_active"] = main["is_active"] or other.get("is_active", False)
    main["sources"] += [x for x in other.get("sources", []) if x not in main["sources"] and x != "manual"]
    if other.get("email") and not main["email"]:
        main["email"], main["email_source"] = other["email"], other["email_source"]
    extra = [e for e in [other.get("email"), *other.get("other_emails", [])] if e and e.lower() != main["email"].lower()]
    if extra:
        main.setdefault("other_emails", []).extend(e for e in extra if e not in main.get("other_emails", []))


def person(cfg: dict, username="", email="") -> dict | None:
    """Who an event is about, by any of their user names or addresses."""
    name, email = str(username or "").lower(), str(email or "").lower()
    rows = get_users(cfg)
    return (next((u for u in rows if name and name in (n.lower() for n in all_names(u))), None)
            or next((u for u in rows if email and email in (e.lower() for e in [u["email"], *u.get("other_emails", [])])), None))


def one_name(cfg: dict):
    """name -> the name that person goes by once their accounts are merged."""
    known = {}
    for u in get_users(cfg) if cfg.get("merges") else []:
        if u.get("merged"):
            known.update({n.lower(): u["friendly_name"] for n in all_names(u)})
    return lambda *names: next((known[n.lower()] for n in names if n and n.lower() in known), next((n for n in names if n), "Unknown"))


def all_names(user: dict) -> list[str]:
    return [user["username"], *user.get("aliases", [])]


def by_name(cfg: dict) -> dict[str, dict]:
    """Every user name, aliases included -> that person."""
    return {n: u for u in get_users(cfg) for n in all_names(u)}


def _from_server(cfg: dict, users: dict) -> None:
    """Fill users with one media server's people."""
    from . import media
    t = Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])

    def rec_for(uname: str) -> dict:
        return users.setdefault(uname, {
            "username": uname, "friendly_name": uname, "email": "",
            "sources": [], "email_source": "", "last_seen": None, "is_active": True,
        })

    if t.configured:
        try:
            table = {u.get("username"): u for u in t.users_table() if u.get("username")}
            for u in t.users():
                uname = u.get("username")
                if not uname:
                    continue
                rec = rec_for(uname)
                rec["friendly_name"] = u.get("friendly_name") or uname
                rec["last_seen"] = (table.get(uname) or {}).get("last_seen")
                rec["is_active"] = bool(u.get("is_active", 1))
                rec["sources"].append("tautulli")
                if u.get("email") and not rec["email"]:
                    rec["email"] = u["email"]
                    rec["email_source"] = "tautulli"
        except Exception:
            pass

    if media.is_jelly(cfg):
        jf = media.jellyfin(cfg)
        if jf.configured:
            try:
                seen = {u.get("username"): u.get("last_seen") for u in jf.users_table()}
                for ju in jf.users():
                    if not ju.get("username"):
                        continue
                    rec = rec_for(ju["username"])
                    rec["friendly_name"] = rec.get("friendly_name") or ju["username"]
                    rec["is_active"] = ju.get("is_active", True)
                    if seen.get(ju["username"]) and not rec.get("last_seen"):
                        rec["last_seen"] = seen[ju["username"]]
                    rec["sources"].append(jf.flavor)
            except Exception:
                pass
        # Watch history adds last-played times; Silo also knows each account's email.
        hs = media.history_source(cfg)
        if getattr(hs, "configured", False) and media.history_provider_name(cfg) != "tautulli":
            tag = media.history_provider_name(cfg)
            try:
                table = {(u.get("username") or "").lower(): u for u in hs.users_table()}
                for hu in hs.users() if tag == "silo" else []:
                    if not hu.get("username"):
                        continue
                    rec = rec_for(hu["username"])
                    rec["is_active"] = hu.get("is_active", True)
                    if hu.get("email") and not rec["email"]:
                        rec["email"] = hu["email"]
                        rec["email_source"] = "silo"
                for uname, rec in users.items():
                    row = table.get(uname.lower())
                    if not row:
                        continue
                    last = row.get("last_seen") or 0
                    if last and last > float(rec.get("last_seen") or 0):
                        rec["last_seen"] = last
                    if tag not in rec["sources"]:
                        rec["sources"].append(tag)
            except Exception:
                pass
