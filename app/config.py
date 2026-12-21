"""Config management: JSON file stored in /config (Unraid appdata).

Secrets (SMTP password, API keys, tokens) are encrypted at rest with Fernet
(AES-128-CBC + HMAC). The key lives in /config/.secret with 0600 permissions,
separate from config.json — so a leaked config backup does not leak secrets.
"""
import base64
import copy
import json
import os
import secrets as _secrets
import threading

from cryptography.fernet import Fernet, InvalidToken

CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
SECRET_PATH = os.path.join(CONFIG_DIR, ".secret")

ENC_PREFIX = "enc::"
SECRET_FIELDS = [
    ("smtp", "password"),
    ("plex", "token"),
    ("tautulli", "api_key"),
    ("overseerr", "api_key"),
    ("overseerr", "webhook_secret"),
    ("shelfarr", "api_token"),
    ("audiobookshelf", "api_token"),
    ("kavita", "api_key"),
    ("bindery", "api_key"),
    ("bindery", "password"),
    ("organizr", "api_key"),
    ("arr", "sonarr_api_key"),
    ("arr", "radarr_api_key"),
    ("cloudinary", "api_secret"),
    ("cloudinary", "api_key"),
    ("bookshelf", "api_key"),
    ("requests", "forward_url"),
    ("push", "admin_urls"),
    ("bounces", "imap_password"),
    ("media_server", "api_key"),
    ("watch_history", "api_key"),
    ("romm", "api_token"),
    ("romarr", "api_key"),
    ("questarr", "api_key"),
    ("calibre", "password"),
    ("calibre_web", "password"),
    ("authentik", "api_token"),
    ("ombi", "api_key"),
    ("ombi", "webhook_secret"),
    ("grimmory", "password"),
    ("komga", "api_key"),
    ("lidarr", "api_key"),
    ("navidrome", "password"),
    ("webhooks_out", "secret"),
    ("mqtt", "password"),
    ("wizarr", "secret"),
    ("wizarr", "api_key"),
]

_lock = threading.Lock()


def get_secret() -> bytes:
    """32-byte app secret; created once, chmod 600."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:
        with open(SECRET_PATH, "rb") as f:
            s = f.read()
        if len(s) >= 32:
            return s[:32]
    except FileNotFoundError:
        pass
    s = _secrets.token_bytes(32)
    fd = os.open(SECRET_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(s)
    return s


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(get_secret()))


def encrypt_value(value: str) -> str:
    if not value or value.startswith(ENC_PREFIX):
        return value
    return ENC_PREFIX + _fernet().encrypt(value.encode()).decode()


def decrypt_value(value: str) -> str:
    if not value or not isinstance(value, str) or not value.startswith(ENC_PREFIX):
        return value or ""
    try:
        return _fernet().decrypt(value[len(ENC_PREFIX):].encode()).decode()
    except (InvalidToken, ValueError):
        return ""

DEFAULTS = {
    "app": {
        "base_url": "",           # external URL of this app (optional, for links)
        "sidebar_logo": "",       # "" = same as the email logo, "mediamailer" = app icon, or an uploaded file
        "theme": "oled",          # app colors, see themes.py
        "archive_domain": "",     # e.g. newsletters.example.com — public-only host
        "timezone": os.environ.get("TZ", "America/New_York"),
    },
    "smtp": {
        "host": "",
        "port": 587,
        "username": "",
        "password": "",
        "use_tls": True,          # STARTTLS
        "use_ssl": False,         # implicit SSL (port 465)
        "from_name": "Media Server",
        "from_email": "",
    },
    "plex": {
        "url": "http://",         # e.g. http://192.168.1.10:32400
        "token": "",
    },
    "tautulli": {
        "url": "",                # e.g. http://192.168.1.10:8181
        "api_key": "",
    },
    "overseerr": {
        "url": "",                # e.g. http://192.168.1.10:5055
        "api_key": "",
        "webhook_secret": "",     # optional shared secret checked on webhook
        "flavor": "",             # seerrng | seerr | overseerr | jellyseerr: only changes what it's called
        "public_url": "",         # address users open, for links in emails
    },
    "shelfarr": {
        "url": "",                # e.g. http://192.168.1.10:3000
        "api_token": "",          # Shelfarr Settings -> API token
    },
    "audiobookshelf": {
        "url": "",                # e.g. http://192.168.1.10:13378
        "api_token": "",          # Settings -> Users -> your user -> API Token
    },
    "kavita": {
        "url": "",                # e.g. http://192.168.1.10:5000
        "api_key": "",            # Settings -> Account -> API Key
    },
    "bindery": {
        "url": "",                # e.g. http://192.168.1.10:8585
        "api_key": "",            # sent as X-Api-Key when set
        "username": "",           # fallback: form login when there is no key
        "password": "",
    },
    "organizr": {
        "url": "",                # e.g. http://192.168.1.10:8000
        "api_key": "",
    },
    "books": {
        "in_digest": True,        # add recently-added books to the digest
        "digest_limit": 10,
        "in_wrapped": True,       # reading/listening stats in the user recap
        "in_report": True,        # library totals in the weekly admin report
        "follow_alerts": False,   # email users when a followed author lands
        "follow_check_minutes": 180,
    },
    "forgotten": {
        "enabled": False,
        "min_age_days": 30,        # how long a request sits before we nudge
        "stagger_days": 7,         # at most one reminder per user this often
        "max_per_run": 10,         # ceiling per job run
        "scan_limit": 2000,        # Overseerr requests to scan
        "check_hour": 10,
        "subject": "Still want to watch {title}?",
        "title": "Still want to watch this?",
        "message": ("Hi {friendly_name}, you asked for this a while back and it has been "
                    "waiting on {server_name} ever since. If you have gone off the idea, "
                    "no problem \u2014 just let me know and I will clear it out."),
        "in_report": True,         # reminder stats in the weekly admin report
    },
    "stats": {
        "forgotten_months": 12,           # "nobody has played this in N months"
        "never_watched_min_age_days": 30,  # ignore things that just arrived
        "leaderboard_days": 30,
        "leaderboard_limit": 10,
        "growth_weeks": 12,
        "accountability_days": 0,          # 0 = all time
        "in_report": True,                 # include the stats block in the report
        "list_limit": 25,                  # rows per list in the report email
    },
    "cloudinary": {
        "cloud_name": "",
        "api_key": "",
        "api_secret": "",
    },
    "email_theme": {
        "accent": "#c8ccd2",
        "header_title": "",       # empty = server name
        "footer_text": "",
        "bg": "#000000",
        "card_bg": "#0a0a0a",
        "logo_image": "",         # filename in /config/images, embedded inline
        "header_align": "left",   # left | center | right
    },
    "digests": [],                # list of digest schedules (see default_digest)
    "digest": {
        "enabled": False,
        "schedule": "weekly",     # daily | weekly
        "day_of_week": "fri",     # for weekly
        "hour": 18,
        "minute": 0,
        "lookback_days": 7,
        "subject": "New on {server_name} this week",
        "intro": "Here's what was recently added:",
        "include_posters": True,
        "recipients_mode": "all_users",   # all_users | custom
        "custom_recipients": [],          # list of emails
        "libraries_exclude": [],          # library section names to skip
    },
    "requests": {
        "enabled": False,
        "notify_on": ["MEDIA_APPROVED", "MEDIA_AVAILABLE", "MEDIA_DECLINED"],
        "bcc_admin": False,
        "admin_copies": True,     # admins also get issue emails and pending/failed game requests
    },
    "inactivity": {
        "enabled": False,
        "warn_after_days": 30,
        "check_hour": 9,
        "resend_every_days": 7,   # don't spam: min days between warnings per user
        "remove_after_days": 0,   # 0 = never auto-flag; N = flag for removal in UI
        "subject": "We miss you on {server_name}!",
        "message": "It looks like you haven't watched anything in a while. If you'd like to keep your access, just open {media_app} and watch something!",
        "exempt_users": [],       # usernames to skip
    },
    "api": {"tokens": []},      # [{name, hash (sha256), created, id}]
    "webhooks_out": {
        "urls": "",               # one per line
        "secret": "",             # HMAC-SHA256 signs each body
        "events": [],             # empty = all
    },
    "mqtt": {
        "enabled": False,
        "host": "",
        "port": 1883,
        "username": "",
        "password": "",
        "topic": "mediamailer",
        "discovery": True,
    },
    # People imported from other services, and accounts joined into one: see people.py
    "people": {},
    "merges": {},
    # Additional connections of any service, see instances.py
    "instances": [],
    "wizarr": {
        "url": "",                # optional: Wizarr's own address, to read users and emails
        "api_key": "",
        "secret": "",             # optional; without it only LAN requests are accepted
        "send_welcome": True,
    },
    "media_server": {
        "type": "plex",           # plex | jellyfin | emby | silo
        "url": "",                # Jellyfin/Emby URL (Silo: its Jellyfin listener), e.g. http://192.168.1.10:8096
        "api_key": "",
    },
    # Where watch history (stats, recaps, inactivity, personal digests) comes from
    # when the media server isn't Plex+Tautulli.
    # Apps around the server (see integrations/registry.py)
    "romm": {"url": "", "api_token": ""},
    "romarr": {"url": "", "api_key": ""},
    "questarr": {"url": "", "api_key": ""},
    "calibre": {"url": "", "username": "", "password": ""},
    "calibre_web": {"url": "", "username": "", "password": ""},
    "authentik": {"url": "", "api_token": "", "group": ""},
    "ombi": {"url": "", "api_key": "", "webhook_secret": ""},
    "grimmory": {"url": "", "username": "", "password": ""},
    "komga": {"url": "", "api_key": ""},
    "lidarr": {"url": "", "api_key": ""},
    "navidrome": {"url": "", "username": "", "password": ""},
    "maintainerr": {"url": "", "days": 14},
    "uptime_kuma": {"url": "", "slug": ""},
    "watch_history": {
        "provider": "auto",       # auto | playback_reporting | jellystat | silo | none
        "url": "",                # Jellystat URL, or Silo's main URL (e.g. http://192.168.1.10:8090)
        "api_key": "",            # Jellystat API key, or a Silo sa_ key (blank: use the media server key)
    },
    "delivery": {
        "quiet_enabled": False,
        "quiet_start": 22,        # hour, server time zone
        "quiet_end": 8,
        "batch_minutes": 0,       # 0 = send right away; else combine updates per user
        "skip_bounced": True,
    },
    "bounces": {
        "imap_enabled": False,
        "imap_host": "",
        "imap_port": 993,
        "imap_user": "",
        "imap_password": "",
        "imap_folder": "INBOX",
        "imap_verify_tls": True,  # turn off only for a self-signed mail server
    },
    "push": {
        "enabled": False,
        "admin_urls": "",       # Apprise URLs, one per line
    },
    "admin": {
        "enabled": False,
        "admin_emails": [],
        "check_interval_min": 5,
        "check_plex": True,
        "check_tautulli": True,
        "check_overseerr": False,
        "alert_on_recovery": True,
        "stream_count_alert": 0,  # 0 = off; alert when concurrent streams >= N
        "check_remote_access": False,  # Plex remote-access watchdog
    },
    "welcome": {
        "enabled": False,
        "subject": "Welcome to {server_name}!",
        "message": ("You've been given access to {server_name}. Download the {media_app} app on your "
                    "TV, phone, or computer, sign in, and start watching. If something's missing, "
                    "ask for it on {request_app} and it'll show up automatically."),
    },
    "wrapped": {
        "enabled": False,
        "period": "monthly",      # monthly | yearly
        "hour": 10,
        "subject": "Your {server_name} recap",
    },
    "admin_report": {
        "enabled": False,
        "day_of_week": "mon",
        "hour": 9,
        "include_requests": True,
        "include_book_requests": True,
        "include_uptime": True,
        "include_transcodes": True,
    },
    "status_monitor": {
        "enabled": False,
        "external_url": "",       # e.g. https://plex.example.com  (Cloudflare-fronted)
        "external_name": "",
        "fails_before_notice": 2,
        "check_interval_min": 2,
        "notify_users": True,
        "cooldown_hours": 6,
        "down_subject": "{name} is temporarily down",
        "down_message": ("{name} is currently unavailable — we're on it and it should be "
                         "back shortly. No need to do anything; this same address will "
                         "start working again automatically."),
        "up_subject": "{name} is back online",
        "up_message": "{name} is back up — happy streaming!",
    },
    "arr": {
        "sonarr_url": "", "sonarr_api_key": "",
        "radarr_url": "", "radarr_api_key": "",
        "calendar_enabled": False,
        "calendar_day": "sun",
        "calendar_hour": 18,
        "calendar_recipients_mode": "all_users",   # all_users | custom
        "calendar_custom": [],
        "failed_alerts": False,
    },
    "follows": {
        "enabled": False,
        "check_interval_min": 30,
        "watchlist_autofollow": False,   # sync server owner's Plex watchlist shows
        "watchlist_user": "",            # which MediaMailer user receives those emails
        "auto_follow_requests": True,    # requesting a show follows it
    },
    "unraid_mon": {
        "parity_enabled": False,
        "disk_enabled": False,
        "disk_threshold_pct": 10,
    },
    "goodbye": {
        "subject": "Your {server_name} access",
        "message": ("Due to inactivity, your access to {server_name} has been removed. "
                    "If you'd like back in, just reply to this email."),
    },
    "server_name": "Media Server",
    "language": "en",             # language of default email texts: en, es, de, fr
    "email_texts": {},            # per-kind custom text overrides (see emailmeta.py)
    "user_overrides": {},         # username -> {"email": ..., "digest": bool, "inactivity": bool}
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def default_digest(did: str = "default") -> dict:
    return {
        "id": did,
        "name": "Weekly Digest",
        "enabled": False,
        "schedule": "weekly",
        "day_of_week": "fri",
        "hour": 18,
        "minute": 0,
        "lookback_days": 7,
        "subject": "New on {server_name} this week",
        "intro": "Here's what was recently added:",
        "include_posters": True,
        "recipients_mode": "all_users",
        "custom_recipients": [],
        "libraries_exclude": [],
        "personalize": False,
        "sections": [
            {"type": "recently_added", "title": "Recently Added", "media": "all"},
        ],
    }


def get_app_setting(key: str) -> str:
    """Cheap raw read of one app.* setting (no decryption) — safe per-request."""
    try:
        with open(CONFIG_PATH) as f:
            return str(json.load(f).get("app", {}).get(key, "") or "")
    except (FileNotFoundError, json.JSONDecodeError):
        return ""


def _instance_secrets(cfg: dict, fn) -> None:
    for inst in cfg.get("instances") or []:
        for path, value in inst["values"].items():
            if tuple(path.split(".")) in SECRET_FIELDS:
                inst["values"][path] = fn(value)


def load() -> dict:
    with _lock:
        try:
            with open(CONFIG_PATH) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            data = {}
    # deepcopy so in-place edits to the loaded config can never leak back into
    # the module-level DEFAULTS via shared nested dict/list references
    cfg = _deep_merge(copy.deepcopy(DEFAULTS), data)
    # Decrypt secrets for in-app use
    for section, key in SECRET_FIELDS:
        cfg[section][key] = decrypt_value(cfg.get(section, {}).get(key, ""))
    _instance_secrets(cfg, decrypt_value)
    for ov in (cfg.get("user_overrides") or {}).values():
        if ov.get("push_url"):
            ov["push_url"] = decrypt_value(ov["push_url"])
    # Migrate legacy single-digest config to the digests list
    if not cfg.get("digests"):
        legacy = cfg.get("digest", {})
        d = default_digest()
        for k in ("enabled", "schedule", "day_of_week", "hour", "minute",
                  "lookback_days", "subject", "intro", "include_posters",
                  "recipients_mode", "custom_recipients", "libraries_exclude"):
            if k in legacy:
                d[k] = legacy[k]
        cfg["digests"] = [d]
    for d in cfg["digests"]:
        base = default_digest(d.get("id", "default"))
        for k, v in base.items():
            d.setdefault(k, v)
    return cfg


def save(cfg: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    out = json.loads(json.dumps(cfg))  # deep copy — never mutate caller's view
    for section, key in SECRET_FIELDS:
        if section in out and key in out[section]:
            out[section][key] = encrypt_value(out[section][key])
    _instance_secrets(out, encrypt_value)
    for ov in (out.get("user_overrides") or {}).values():
        if ov.get("push_url"):
            ov["push_url"] = encrypt_value(ov["push_url"])
    with _lock:
        tmp = CONFIG_PATH + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=2)
        os.replace(tmp, CONFIG_PATH)
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except OSError:
            pass


# ---- v2 defaults ----------------------------------------------------------
DEFAULTS["bookshelf"] = {"url": "", "api_key": ""}  # Readarr-API book manager (replaced Bindery)
DEFAULTS["requests"]["forward_url"] = ""             # also relay Seerr webhooks here (e.g. Home Assistant)
DEFAULTS["status_monitor"]["send_recovery"] = True   # "we're back" email after an outage notice
DEFAULTS["email_custom"] = {}                        # per-email look overrides (see emailmeta.CATALOG)
