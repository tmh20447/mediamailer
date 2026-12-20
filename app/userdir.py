"""Unified user directory: Tautulli or Jellyfin/Emby/Silo (+ watch history), Overseerr, Organizr, Authentik, Ombi and manual overrides."""
from .integrations.organizr import Organizr
from .integrations.overseerr import Overseerr
from .integrations.tautulli import Tautulli


def get_users(cfg: dict) -> list[dict]:
    """[{username, friendly_name, email, sources, email_source, last_seen, ...}]"""
    t = Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])
    o = Overseerr(cfg["overseerr"]["url"], cfg["overseerr"]["api_key"])
    z = Organizr(cfg.get("organizr", {}).get("url", ""), cfg.get("organizr", {}).get("api_key", ""))
    overrides = cfg.get("user_overrides", {})

    users: dict[str, dict] = {}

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

    from . import media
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

    if z.configured:
        try:
            zmap = {}
            for zu in z.users():
                if zu.get("username"):
                    zmap[zu["username"].lower()] = zu.get("email", "")
            for uname, rec in users.items():
                email = zmap.get(uname.lower())
                if email is not None and zmap.get(uname.lower()) is not None and uname.lower() in zmap:
                    rec["sources"].append("organizr")
                    if email and not rec["email"]:
                        rec["email"] = email
                        rec["email_source"] = "organizr"
        except Exception:
            pass

    # Authentik and Ombi only fill in email addresses for users the media
    # server already knows (matched by user name, case-insensitive), so an
    # SSO account that never streams doesn't start getting newsletters.
    from .integrations import registry
    for key in ("authentik", "ombi"):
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

    for uname, ov in overrides.items():
        rec = rec_for(uname)
        if ov.get("email"):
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

    return sorted(users.values(), key=lambda r: r["username"].lower())
