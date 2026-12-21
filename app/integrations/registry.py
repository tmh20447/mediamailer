"""Settings, connection test and client factory for the apps in extras.py.

One entry per app drives the Settings card, saving the form, the Test
button and config defaults, so adding an app doesn't mean touching four files.
"""
from . import extras

# field: (name, label, secret, placeholder)
GAMES = ("romm", "romarr", "questarr")
BOOKS = ("grimmory", "komga", "calibre", "calibre_web")   # each has recently_added()

SPECS = [
    {"key": "romm", "label": "RomM", "hint": "new games in the digest",
     "fields": [("url", "URL", False, "http://192.168.1.10:8080"),
                ("api_token", "Client API token", True, "Profile → Client API tokens (scope roms.read)")],
     "make": lambda c: extras.RomM(c.get("url", ""), c.get("api_token", ""))},
    {"key": "romarr", "label": "ROMarr", "hint": "new games, also ROMarrNG",
     "fields": [("url", "URL", False, "http://192.168.1.10:6868"),
                ("api_key", "API key", True, "ROMarr → Settings")],
     "make": lambda c: extras.ROMarr(c.get("url", ""), c.get("api_key", ""))},
    {"key": "questarr", "label": "Questarr", "hint": "new games, also QuestarrNG",
     "fields": [("url", "URL", False, "http://192.168.1.10:5000"),
                ("api_key", "API key", True, "Questarr → Settings → API keys")],
     "make": lambda c: extras.Questarr(c.get("url", ""), c.get("api_key", ""))},
    {"key": "calibre", "label": "Calibre", "hint": "new books, from Calibre's content server",
     "fields": [("url", "URL", False, "http://192.168.1.10:8081"),
                ("username", "User name (if it asks for one)", False, ""),
                ("password", "Password (if it asks for one)", True, "")],
     "make": lambda c: extras.Calibre(c.get("url", ""), c.get("username", ""), c.get("password", ""))},
    {"key": "calibre_web", "label": "Calibre-Web", "hint": "new books, also Calibre-Web Automated",
     "fields": [("url", "URL", False, "http://192.168.1.10:8083"),
                ("username", "User name", False, "a Calibre-Web user"),
                ("password", "Password", True, "that user's password")],
     "make": lambda c: extras.CalibreWeb(c.get("url", ""), c.get("username", ""), c.get("password", ""))},
    {"key": "authentik", "label": "Authentik", "hint": "users and email addresses",
     "fields": [("url", "URL", False, "https://auth.example.com"),
                ("api_token", "API token", True, "Directory → Tokens and App passwords"),
                ("group", "Only this group (optional)", False, "e.g. Plex Friends")],
     "make": lambda c: extras.Authentik(c.get("url", ""), c.get("api_token", ""), c.get("group", ""))},
    {"key": "wizarr", "label": "Wizarr", "hint": "new users and their email addresses",
     "fields": [("url", "URL", False, "http://192.168.1.10:5690"),
                ("api_key", "API key", True, "Settings → API Keys")],
     "make": lambda c: extras.Wizarr(c.get("url", ""), c.get("api_key", ""))},
    {"key": "ombi", "label": "Ombi", "hint": "request emails (webhook) and user emails",
     "fields": [("url", "URL", False, "http://192.168.1.10:3579"),
                ("api_key", "API key", True, "Settings → Configuration → General"),
                ("webhook_secret", "Webhook application token (optional)", True, "same as Ombi's webhook Application Token")],
     "make": lambda c: extras.Ombi(c.get("url", ""), c.get("api_key", ""))},
    {"key": "grimmory", "label": "Grimmory", "hint": "new books",
     "fields": [("url", "URL", False, "http://192.168.1.10:6060"),
                ("username", "User name", False, "a Grimmory user (read-only is enough)"),
                ("password", "Password", True, "that user's password")],
     "make": lambda c: extras.Grimmory(c.get("url", ""), c.get("username", ""), c.get("password", ""))},
    {"key": "komga", "label": "Komga", "hint": "new comics and manga",
     "fields": [("url", "URL", False, "http://192.168.1.10:25600"),
                ("api_key", "API key", True, "Account settings → API keys")],
     "make": lambda c: extras.Komga(c.get("url", ""), c.get("api_key", ""))},
    {"key": "lidarr", "label": "Lidarr", "hint": "new music",
     "fields": [("url", "URL", False, "http://192.168.1.10:8686"),
                ("api_key", "API key", True, "Settings → General")],
     "make": lambda c: extras.Lidarr(c.get("url", ""), c.get("api_key", ""))},
    {"key": "navidrome", "label": "Navidrome", "hint": "new music",
     "fields": [("url", "URL", False, "http://192.168.1.10:4533"),
                ("username", "User name", False, "a Navidrome user"),
                ("password", "Password", True, "that user's password")],
     "make": lambda c: extras.Navidrome(c.get("url", ""), c.get("username", ""), c.get("password", ""))},
    {"key": "maintainerr", "label": "Maintainerr", "hint": "\"leaving soon\" in the digest",
     "fields": [("url", "URL", False, "http://192.168.1.10:6246"),
                ("days", "Warn this many days ahead", False, "14")],
     "make": lambda c: extras.Maintainerr(c.get("url", ""))},
    {"key": "uptime_kuma", "label": "Uptime Kuma", "hint": "monitor status in alerts and the weekly report",
     "fields": [("url", "URL", False, "http://192.168.1.10:3001"),
                ("slug", "Status page slug", False, "the part after /status/")],
     "make": lambda c: extras.UptimeKuma(c.get("url", ""), c.get("slug", ""))},
]
BY_KEY = {s["key"]: s for s in SPECS}


def defaults() -> dict:
    return {s["key"]: {f[0]: "" for f in s["fields"]} for s in SPECS}


def secret_fields() -> list[tuple[str, str]]:
    return [(s["key"], f[0]) for s in SPECS for f in s["fields"] if f[2]]


def client(cfg: dict, key: str):
    """Covers every connected one of this app."""
    from ..instances import app_client
    return app_client(cfg, key, BY_KEY[key]["make"])


def save_form(cfg: dict, form_get) -> None:
    """form_get(name) -> str. Secrets left blank keep their saved value."""
    for s in SPECS:
        block = cfg.setdefault(s["key"], {})
        for name, _label, secret, _ph in s["fields"]:
            v = (form_get(f"{s['key']}_{name}") or "").strip()
            if name == "url":
                v = v.rstrip("/")
            if secret:
                if v:
                    block[name] = v
                elif form_get(f"{s['key']}_{name}_clear"):
                    block[name] = ""
            else:
                block[name] = v


def summary(key: str, c) -> str:
    """One line for the Test button."""
    if key == "authentik":
        n = len(c.users())
        return f"Connected to Authentik: {n} users{' in that group' if c.group else ''}."
    if key in ("ombi", "wizarr"):
        users = c.users()
        return f"Connected to {c.label}: {len(users)} users, {sum(1 for u in users if u['email'])} with an email address."
    if key == "uptime_kuma":
        ms = c.monitors()
        down = [m["name"] for m in ms if m["up"] is False]
        return f"Connected to Uptime Kuma: {len(ms)} monitors" + (f", down: {', '.join(down)}." if down else ", all up.")
    if key == "maintainerr":
        n = len(c.leaving_soon(within_days=30))
        return f"Connected to Maintainerr: {n} titles leaving in the next 30 days."
    if key in (*GAMES, *BOOKS, "lidarr", "navidrome"):
        n = len(c.recently_added(days=30, limit=100))
        return f"Connected to {c.label}: {n} added in the last 30 days."
    return f"Connected to {c.label}."
