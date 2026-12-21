"""First-run wizard: which services each step offers, and saving what was picked.

Every step is a list of options, so nothing assumes a particular media server.
To support another service, add an option here; the page is drawn from this file.
"""
from . import config, emailmeta, themes, unlocks
from .integrations import registry
from .media import has_main_server, server_type


def _f(path, label, placeholder="", kind="text", param=None):
    """param = the name the matching /api/test/<service> endpoint expects."""
    section, key = path.split(".")
    return {"path": path, "label": label, "placeholder": placeholder, "param": param or key,
            "kind": "password" if (section, key) in config.SECRET_FIELDS else kind}


def _o(oid, label, blurb="", help="", fields=(), test="", sets=None, **more):
    return {"id": oid, "label": label, "blurb": blurb, "help": help, "fields": list(fields),
            "test": test, "sets": sets or {}, **more}


def _none(label, blurb, **kw):
    return _o("none", label, blurb, **kw)


def _mail(oid, label, blurb, help="", host="", port=587, ssl=False):
    preset = {"smtp.host": host, "smtp.port": port, "smtp.use_tls": not ssl, "smtp.use_ssl": ssl} if host else {}
    return _o(oid, label, blurb, help, test="smtp", preset=preset, fields=[
        _f("smtp.host", "SMTP host", "smtp.example.com"), _f("smtp.port", "Port", "587", "number"),
        _f("smtp.username", "Username", "you@example.com"), _f("smtp.password", "Password"),
        _f("smtp.from_name", "From name"), _f("smtp.from_email", "From address", "you@example.com", "email"),
        _f("smtp.use_tls", "STARTTLS (usually port 587)", kind="checkbox"),
        _f("smtp.use_ssl", "SSL (usually port 465)", kind="checkbox")])


def _server(oid, label, blurb, help, url_label="Server URL", placeholder="http://192.168.1.10:8096"):
    return _o(oid, label, blurb, help, test=oid, sets={"media_server.type": oid}, fields=[
        _f("media_server.url", url_label, placeholder), _f("media_server.api_key", "API key")])


def _seerr(oid, label, blurb, events):
    return _o(oid, label, blurb,
              "The API key is in Settings → General. Then add the webhook: Settings → Notifications → "
              "Webhook, set the URL to {hook}/webhook/overseerr, and tick " + events + ". If you set a secret below, "
              "put the same value in the webhook's Authorization header.",
              test="overseerr", sets={"overseerr.flavor": oid}, fields=[
                  _f("overseerr.url", f"{label} URL", "http://192.168.1.10:5055"),
                  _f("overseerr.api_key", "API key"),
                  _f("overseerr.public_url", "Address your users open (optional)", "https://requests.example.com"),
                  _f("overseerr.webhook_secret", "Webhook secret (optional)")])


def _app(key, group, label, blurb, fields):
    return _o(key, label, blurb, fields=fields, test=key, group=group)


def _extra(key, group):
    s = registry.BY_KEY[key]
    return _app(key, group, s["label"], s["hint"],
                [_f(f"{key}.{n}", l, p) for n, l, _secret, p in s["fields"]])


JELLY_HISTORY = [
    _o("playback_reporting", "Playback Reporting", "free plugin, built into Emby",
       "Nothing to enter: it's read through your media server. On Jellyfin, install the Playback Reporting "
       "plugin first (Dashboard → Plugins → Catalog).", test="watch_history",
       sets={"watch_history.provider": "playback_reporting"}, test_body={"provider": "playback_reporting"}),
    _o("jellystat", "Jellystat", "separate stats app", "Make a key in Jellystat → Settings → API Keys.",
       test="watch_history", sets={"watch_history.provider": "jellystat"}, test_body={"provider": "jellystat"},
       fields=[_f("watch_history.url", "Jellystat URL", "http://192.168.1.10:3000"),
               _f("watch_history.api_key", "API key")]),
]

STEPS = [
    {"id": "server", "title": "Media server", "lead": "Which media server do you run?", "options": [
        _o("plex", "Plex", help="Plex's support site explains how to find your token: search for “X-Plex-Token”.",
           test="plex", sets={"media_server.type": "plex"}, fields=[
               _f("plex.url", "Plex URL", "http://192.168.1.10:32400"), _f("plex.token", "Token")]),
        _server("jellyfin", "Jellyfin", "", "Make a key in Dashboard → API Keys."),
        _server("emby", "Emby", "", "Make a key in Settings → API Keys."),
        _server("silo", "Silo", "", "Use Silo's Jellyfin-compatible address here, and an sa_ key.",
                "Jellyfin-compatible URL"),
        _none("None of these", "only request, book, music or game emails", sets={"media_server.type": "none"}),
    ]},
    {"id": "history", "title": "Watch history",
     "lead": "Powers stats, yearly recaps, inactivity emails and personal digests.", "by_server": {
         "plex": [
             _o("tautulli", "Tautulli", "also supplies your users and what's new on Plex",
                "The API key is in Tautulli → Settings → Web Interface.", test="tautulli",
                sets={"watch_history.provider": "auto"}, fields=[
                    _f("tautulli.url", "Tautulli URL", "http://192.168.1.10:8181"),
                    _f("tautulli.api_key", "API key")]),
             _none("No Tautulli", "digests of new Plex titles and automatic user lists won't work",
                   sets={"watch_history.provider": "none"})],
         "jellyfin": JELLY_HISTORY + [_none("None", "skip stats and recaps", sets={"watch_history.provider": "none"})],
         "emby": JELLY_HISTORY + [_none("None", "skip stats and recaps", sets={"watch_history.provider": "none"})],
         "silo": [
             _o("silo", "Silo's own history", "built in", "The key needs the admin:monitor:read scope. "
                "Leave it blank to use the media server key.", test="watch_history",
                sets={"watch_history.provider": "silo"}, test_body={"provider": "silo"},
                fields=[_f("watch_history.url", "Silo URL", "http://192.168.1.10:8090"),
                        _f("watch_history.api_key", "API key (optional)")]),
             _none("None", "skip stats and recaps", sets={"watch_history.provider": "none"})],
     }},
    {"id": "requests", "title": "Requests", "lead": "Where do people ask for new titles? They all work, and you can connect more than one.", "options": [
        _seerr("seerrng", "SeerrNG", "movies, shows, music, books, games", "every event"),
        _seerr("seerr", "Seerr", "movies and shows", "every event"),
        _seerr("overseerr", "Overseerr", "movies and shows", "every event"),
        _seerr("jellyseerr", "Jellyseerr", "movies and shows", "every event"),
        _o("ombi", "Ombi", "movies, shows, music",
           "Then in Ombi → Settings → Notifications → Webhook, set the URL to {hook}/webhook/ombi.",
           test="ombi", fields=[_f(f"ombi.{n}", l, p) for n, l, _s, p in registry.BY_KEY["ombi"]["fields"]]),
        _none("I don't use one", "skip request emails"),
    ]},
    {"id": "apps", "title": "Other apps", "multi": True,
     "lead": "Pick any you run. They're all optional.", "options": [
         _app("sonarr", "Movies and shows", "Sonarr", "upcoming episodes, also its forks", [
             _f("arr.sonarr_url", "URL", "http://192.168.1.10:8989", param="url"),
             _f("arr.sonarr_api_key", "API key", param="api_key")]),
         _app("radarr", "Movies and shows", "Radarr", "upcoming movies, also its forks", [
             _f("arr.radarr_url", "URL", "http://192.168.1.10:7878", param="url"),
             _f("arr.radarr_api_key", "API key", param="api_key")]),
         _app("audiobookshelf", "Books", "Audiobookshelf", "audiobooks and podcasts", [
             _f("audiobookshelf.url", "URL", "http://192.168.1.10:13378"),
             _f("audiobookshelf.api_token", "API token")]),
         _app("kavita", "Books", "Kavita", "books, comics and manga", [
             _f("kavita.url", "URL", "http://192.168.1.10:5000"), _f("kavita.api_key", "API key")]),
         _extra("grimmory", "Books"), _extra("calibre", "Books"), _extra("calibre_web", "Books"),
         _extra("komga", "Books"),
         _app("shelfarr", "Books", "Shelfarr", "book requests", [
             _f("shelfarr.url", "URL", "http://192.168.1.10:3000"), _f("shelfarr.api_token", "API token")]),
         _app("bookshelf", "Books", "BookshelfNG", "also Bookshelf, Readarr and Chaptarr", [
             _f("bookshelf.url", "URL", "http://192.168.1.10:8787"), _f("bookshelf.api_key", "API key")]),
         _app("bindery", "Books", "Bindery", "book manager", [
             _f("bindery.url", "URL", "http://192.168.1.10:8585"), _f("bindery.api_key", "API key")]),
         _extra("lidarr", "Music"), _extra("navidrome", "Music"),
         _extra("romm", "Games"), _extra("romarr", "Games"), _extra("questarr", "Games"),
         _extra("wizarr", "Users and monitoring"), _extra("authentik", "Users and monitoring"),
         _app("organizr", "Users and monitoring", "Organizr", "user email addresses", [
             _f("organizr.url", "URL", "http://192.168.1.10:8000"), _f("organizr.api_key", "API key")]),
         _extra("maintainerr", "Users and monitoring"), _extra("uptime_kuma", "Users and monitoring"),
     ]},
    {"id": "mail", "title": "Mail", "lead": "Which account should the emails come from?", "options": [
        _mail("gmail", "Gmail", "", "Google needs an app password here, not your normal one: "
              "myaccount.google.com/apppasswords", "smtp.gmail.com"),
        _mail("icloud", "iCloud", "", "Make an app-specific password at account.apple.com.", "smtp.mail.me.com"),
        _mail("yahoo", "Yahoo", "", "Make an app password in Yahoo's account security page.",
              "smtp.mail.yahoo.com", 465, True),
        _mail("fastmail", "Fastmail", "", "Make an app password in Settings → Privacy & Security.",
              "smtp.fastmail.com", 465, True),
        _mail("brevo", "Brevo", "", "Use the SMTP login and key from Brevo's SMTP & API page.",
              "smtp-relay.brevo.com"),
        _mail("other", "Another provider", "any SMTP server"),
    ]},
    {"id": "look", "title": "Look", "lead": "Colors for this app and your emails. You can change them separately in Settings.",
     "options": [_o(t["id"], t["label"], swatch=[t["bg"], t["card"], t["accent"]], sets={
         "app.theme": t["id"], "email_theme.accent": t["accent"], "email_theme.bg": t["bg"],
         "email_theme.card_bg": t["card"]}) for t in themes.swatches()]},
    {"id": "emails", "title": "Emails", "lead": "What should MediaMailer send? You can change the wording and times later."},
    {"id": "try", "title": "Try it", "lead": "Send yourself a sample email."},
]
_BY_ID = {s["id"]: s for s in STEPS}
for _s in STEPS:
    for _opt in [*(_s.get("options") or []), *(o for group in (_s.get("by_server") or {}).values() for o in group)]:
        _opt["unlocks"] = unlocks.for_option(_s["id"], _opt["id"])
OPTIONAL = {"smtp.username", "smtp.password", "smtp.from_name"}   # a local relay needs no login
SERVER_LABELS = {"plex": "Plex", "jellyfin": "Jellyfin", "emby": "Emby", "silo": "Silo", "none": "Media"}
DEFAULT_NAME = "Media Server"
REQUEST_DEFAULTS = ["MEDIA_APPROVED", "MEDIA_AVAILABLE", "MEDIA_DECLINED"]
# id, label, when it's sent, config switch (or prefix of request event codes)
EMAILS = [
    ("digest", "Weekly digest", "what's new, Fridays at 6 PM"),
    ("requests", "Request updates", "to the person who asked: approved, available or declined"),
    ("issues", "Issue updates", "to admins and whoever reported the problem"),
    ("games", "Game request updates", "SeerrNG game and software requests"),
    ("episodes", "New episodes", "to people who follow a show"),
    ("calendar", "Release calendar", "what's coming this week"),
    ("welcome", "Welcome", "to each new user"),
    ("inactivity", "Inactivity warning", "to people who haven't watched in a while"),
    ("wrapped", "Personal recap", "each person's own watch stats"),
    ("alerts", "Admin alerts", "to you, when a service goes down"),
]
_SWITCH = {"episodes": ("follows", "enabled"), "calendar": ("arr", "calendar_enabled"),
           "welcome": ("welcome", "enabled"), "inactivity": ("inactivity", "enabled"),
           "wrapped": ("wrapped", "enabled"), "alerts": ("admin", "enabled")}
_CODES = {"requests": "MEDIA_", "issues": "ISSUE_", "games": "SOFTWARE_"}


def _get(cfg, path):
    section, key = path.split(".")
    return (cfg.get(section) or {}).get(key)


def options(step: dict, cfg: dict) -> list[dict]:
    if step.get("by_server") and not has_main_server(cfg):
        return []   # nothing chosen yet: don't assume Plex
    return step.get("options") or (step.get("by_server") or {}).get(server_type(cfg), [])


def _picked(cfg: dict) -> dict:
    """What an earlier run (or Settings) already chose. Empty = nothing is assumed."""
    st, smtp = server_type(cfg), cfg["smtp"]
    out = {"server": st if st == "none" or has_main_server(cfg) else "",
           "requests": (cfg["overseerr"].get("flavor") or "seerr") if cfg["overseerr"].get("url")
           else "ombi" if (cfg.get("ombi") or {}).get("url") else "",
           "look": cfg["app"].get("theme") or themes.DEFAULT,
           "mail": next((o["id"] for o in _BY_ID["mail"]["options"]
                         if o["preset"].get("smtp.host") == smtp["host"]), "other") if smtp["host"] else ""}
    provider = (cfg.get("watch_history") or {}).get("provider") or "auto"
    if st == "plex":
        out["history"] = "tautulli" if cfg["tautulli"].get("api_key") else "none" if provider == "none" else ""
    else:
        out["history"] = "" if provider == "auto" else provider
    out["apps"] = [o["id"] for o in _BY_ID["apps"]["options"] if _get(cfg, o["fields"][0]["path"])]
    return out


# Request apps can email people themselves, so only one system should be sending.
ONE_SENDER = ("Send emails from one place. {apps} can email people too, so if MediaMailer sends them, turn off "
              "email notifications in {apps}. Leave the webhook on: MediaMailer needs it.")


def app_groups() -> dict:
    """App -> category, the same ones setup uses."""
    return {**{o["id"]: o["group"] for o in _BY_ID["apps"]["options"]}, "ombi": "Requests"}


def one_sender(cfg: dict) -> str:
    """The note for anyone with a request app connected, or ""."""
    from .names import names
    requests = names(cfg)["requests"].replace(" or ", " and ")
    return ONE_SENDER.format(apps=requests) if requests else ""


def _emails(cfg: dict) -> list[dict]:
    from . import media
    from .instances import arrs, extras, request_client
    reqs, seerr = cfg["requests"], bool(cfg["overseerr"].get("url")) or request_client(cfg).configured
    watch, history = media.source(cfg).configured, media.history_source(cfg).configured
    ombi = bool((cfg.get("ombi") or {}).get("url") or extras(cfg, "requests", ["ombi"]))
    books = any((cfg.get(k) or {}).get("url") or extras(cfg, "app", [k]) for k in
                ("audiobookshelf", "kavita", "grimmory", "komga", "calibre", "calibre_web", "bookshelf", "bindery",
                 "romm", "romarr", "questarr", "lidarr", "navidrome"))
    need = {
        "digest": (watch or books, "a media server, book, music or game app"),
        "requests": (seerr or ombi, "a request app"),
        "issues": (seerr, "a Seerr app"), "games": (request_client(cfg).configured, "SeerrNG"),
        "episodes": (watch, "a media server"),
        "calendar": (bool(arrs(cfg)), "Sonarr or Radarr"),
        "welcome": (watch, "a media server"), "inactivity": (history, "watch history"),
        "wrapped": (history, "watch history"), "alerts": (True, ""),
    }
    out = []
    for eid, label, desc in EMAILS:
        if eid == "digest":
            on = any(d.get("enabled") for d in cfg["digests"])
        elif eid in _CODES:
            on = bool(reqs["enabled"]) and any(c.startswith(_CODES[eid]) for c in reqs["notify_on"])
        else:
            on = bool(_get(cfg, ".".join(_SWITCH[eid])))
        ok, why = need[eid]
        out.append({"id": eid, "label": label, "desc": desc, "on": on, "ok": bool(ok), "needs": why})
    return out


def state(cfg: dict) -> dict:
    """Everything the page needs. Secrets are reported as saved or not, never sent."""
    steps = [{**{k: s[k] for k in ("id", "title", "lead")}, "multi": bool(s.get("multi")),
              "options": [{k: v for k, v in o.items() if k != "sets"} for o in options(s, cfg)]} for s in STEPS]
    values, saved = {}, []
    for s in steps:
        for o in s["options"]:
            for f in o["fields"]:
                v = _get(cfg, f["path"])
                if f["kind"] == "password":
                    if v:
                        saved.append(f["path"])
                else:
                    values[f["path"]] = "" if v in (None, "http://") else v
    from .instances import ui
    return {"instances": ui(cfg), "one_sender": ONE_SENDER, "css": themes.css(cfg["app"].get("theme")), "steps": steps, "values": values, "saved": saved, "picked": _picked(cfg), "emails": _emails(cfg),
            "server_name": cfg.get("server_name", ""), "admin_email": (cfg["admin"]["admin_emails"] or [""])[0]}


def _set(cfg, path, value):
    section, key = path.split(".")
    cfg.setdefault(section, {})[key] = value


def save_step(cfg: dict, step_id: str, picks: list[dict]) -> str:
    """Apply one step to cfg. Returns an error message, or "" when saved."""
    step = _BY_ID.get(step_id)
    if not step or not (step.get("options") or step.get("by_server")):
        return "Unknown step."
    by_id = {o["id"]: o for o in options(step, cfg)}
    if not picks or (len(picks) > 1 and not step.get("multi")) or any(p.get("option") not in by_id for p in picks):
        return "Pick an option first."
    old_type = server_type(cfg)
    for p in picks:
        opt, given = by_id[p["option"]], p.get("values") or {}
        for path, value in opt["sets"].items():
            _set(cfg, path, value)
        for f in opt["fields"]:
            if f["path"] not in given:
                continue
            v = given[f["path"]]
            if f["kind"] == "checkbox":
                _set(cfg, f["path"], bool(v))
            elif f["kind"] == "number":
                try:
                    _set(cfg, f["path"], int(v))
                except (TypeError, ValueError):
                    return f"{f['label']} must be a number."
            else:
                v = str(v or "").strip()
                if not v and "optional" not in f["label"] and f["path"] not in OPTIONAL and not (
                        f["kind"] == "password" and _get(cfg, f["path"])):
                    return f"{opt['label']}: enter the {f['label']}, or skip this step."
                if f["kind"] == "password" and not v:
                    continue
                _set(cfg, f["path"], v.rstrip("/") if f["path"].endswith("url") else v)
    if step_id == "server":
        new = server_type(cfg)
        if new != old_type:
            cfg.setdefault("watch_history", {}).update(provider="auto", url="", api_key="")
        # Swap default names that mention another server; leave names people typed alone.
        if cfg.get("server_name") in (*SERVER_LABELS.values(), DEFAULT_NAME):
            cfg["server_name"] = DEFAULT_NAME if new == "none" else SERVER_LABELS[new]
        if cfg["smtp"].get("from_name") in [f"{n} Server" for n in SERVER_LABELS.values()]:
            cfg["smtp"]["from_name"] = f"{SERVER_LABELS[new]} Server"
    return ""


def save_emails(cfg: dict, wanted: dict, admin_email: str = "") -> str:
    admin_email = (admin_email or "").strip()
    if wanted.get("alerts") and not (admin_email or cfg["admin"]["admin_emails"]):
        return "Enter your email address for admin alerts."
    if admin_email and admin_email not in cfg["admin"]["admin_emails"]:
        cfg["admin"]["admin_emails"] = [admin_email, *cfg["admin"]["admin_emails"]]
    reqs = cfg["requests"]
    codes = list(reqs["notify_on"]) if reqs["enabled"] else []
    for eid, on in wanted.items():
        if eid == "digest":
            if on != any(d.get("enabled") for d in cfg["digests"]):
                for d in cfg["digests"][:1] if on else cfg["digests"]:
                    d["enabled"] = bool(on)
        elif eid in _SWITCH:
            _set(cfg, ".".join(_SWITCH[eid]), bool(on))
        elif eid in _CODES:
            prefix = _CODES[eid]
            if not on:
                codes = [c for c in codes if not c.startswith(prefix)]
            elif not any(c.startswith(prefix) for c in codes):
                codes += REQUEST_DEFAULTS if eid == "requests" else [
                    s[0] for s in emailmeta.REQUEST_STATUSES if s[0].startswith(prefix)]
    if any(e in wanted for e in _CODES):
        reqs["enabled"] = bool(codes)
        if codes:
            reqs["notify_on"] = codes
    return ""
