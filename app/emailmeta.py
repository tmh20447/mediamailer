"""Central registry of every customizable email text.

Each editable field lives at a config path. Legacy fields keep their original
location (so the Settings page keeps working); newer fields live under
cfg["email_texts"]. An empty/missing value means "use the default".

Placeholders like {server_name} are substituted with simple string replace —
unknown braces are left alone, so nothing here can crash a send.
"""
import re

from . import config

REQUEST_STATUSES = [
    ("MEDIA_PENDING", "Pending", "Request received",
     "Your request is pending approval.", "#eab308"),
    ("MEDIA_APPROVED", "Approved", "Request approved!",
     "Your request was approved and is being processed.", "#4caf50"),
    ("MEDIA_AUTO_APPROVED", "Auto-approved", "Request approved!",
     "Your request was automatically approved.", "#4caf50"),
    ("MEDIA_AVAILABLE", "Available", "Now available!",
     "Your request is now available to watch.", "#4caf50"),
    ("MEDIA_DECLINED", "Declined", "Request declined",
     "Unfortunately your request was declined.", "#e53935"),
    ("MEDIA_FAILED", "Failed", "Request failed",
     "Something went wrong processing your request. An admin has been notified.",
     "#e53935"),
    ("MEDIA_PENDING_UPDATED", "Updated", "Request updated",
     "Your pending request was updated.", "#eab308"),
    ("MEDIA_AUTO_REQUESTED", "Auto-requested", "Requested for you",
     "This was requested for you automatically.", ""),
    ("ISSUE_CREATED", "Issue reported", "New issue reported",
     "{user} reported a problem with {media_title}.", "#eab308"),
    ("ISSUE_COMMENT", "Issue comment", "New comment on an issue",
     "{user} commented on the issue with {media_title}.", ""),
    ("ISSUE_RESOLVED", "Issue resolved", "Issue resolved",
     "The issue with {media_title} was marked as resolved.", "#4caf50"),
    ("ISSUE_REOPENED", "Issue reopened", "Issue reopened",
     "The issue with {media_title} was reopened.", "#eab308"),
    ("SOFTWARE_PENDING", "Game pending", "Game request received",
     "Your game request is pending approval.", "#eab308"),
    ("SOFTWARE_APPROVED", "Game approved", "Game request approved!",
     "Your game request was approved and is being processed.", "#4caf50"),
    ("SOFTWARE_AVAILABLE", "Game available", "Your game is ready!",
     "Your requested game is now available.", "#4caf50"),
    ("SOFTWARE_DECLINED", "Game declined", "Game request declined",
     "Unfortunately your game request was declined.", "#e53935"),
    ("SOFTWARE_FAILED", "Game failed", "Game request failed",
     "Something went wrong processing your game request.", "#e53935"),
]
BADGE = {s[0]: s[4] for s in REQUEST_STATUSES}


def _f(key, label, path, widget="input", default=None, section=None):
    return {"key": key, "label": label, "path": path, "widget": widget,
            "default": default, "section": section}


def _request_fields():
    fields = [_f("subject", "Subject line",
                 ("email_texts", "request", "subject"),
                 default="{headline} — {media_title}")]
    for code, label, headline, msg, _ in REQUEST_STATUSES:
        fields.append(_f(f"{code}_headline", "Headline",
                         ("email_texts", "request", f"{code}_headline"),
                         default=headline, section=label))
        fields.append(_f(f"{code}_message", "Message",
                         ("email_texts", "request", f"{code}_message"),
                         widget="textarea", default=msg))
    return fields


KINDS = [
    {
        "kind": "welcome", "label": "Welcome",
        "desc": "sent once when a new user gets access to the server",
        "placeholders": ["{server_name}", "{friendly_name}", "{media_app}", "{request_app}"],
        "fields": [
            _f("subject", "Subject line", ("welcome", "subject")),
            _f("title", "Heading", ("email_texts", "welcome", "title"),
               default="Welcome, {friendly_name}! 🎬"),
            _f("message", "Body", ("welcome", "message"), widget="textarea"),
        ],
    },
    {
        "kind": "request", "label": "Request updates",
        "desc": "sent when your request app reports a request status change",
        "placeholders": ["{server_name}", "{media_title}", "{headline}", "{user}"],
        "fields": _request_fields(),
        "note": ("If you customize a status message here, it replaces the text "
                 "your request app sends. Leave a field at its default "
                 "to keep the app's own message."),
    },
    {
        "kind": "new_episode", "label": "Followed show — new episode",
        "desc": "sent to followers when a new episode lands",
        "placeholders": ["{server_name}", "{friendly_name}", "{show}",
                         "{ep_label}", "{ep_title}"],
        "fields": [
            _f("subject", "Subject line",
               ("email_texts", "new_episode", "subject"),
               default="New on {server_name}: {show} {ep_label}"),
            _f("title", "Heading", ("email_texts", "new_episode", "title"),
               default="{show} — {ep_label} just landed 📺"),
            _f("body", "Body", ("email_texts", "new_episode", "body"),
               widget="textarea",
               default="It's ready to watch now, {friendly_name}."),
        ],
    },
    {
        "kind": "calendar", "label": "Weekly release calendar",
        "desc": "Sonarr/Radarr — what's coming this week",
        "placeholders": ["{server_name}"],
        "fields": [
            _f("subject", "Subject line", ("email_texts", "calendar", "subject"),
               default="Coming to {server_name} this week"),
            _f("title", "Heading", ("email_texts", "calendar", "title"),
               default="Coming this week 📅"),
        ],
    },
    {
        "kind": "wrapped", "label": "Personal recap (wrapped)",
        "desc": "per-user watch stats, monthly or yearly",
        "placeholders": ["{server_name}", "{friendly_name}", "{period}"],
        "fields": [
            _f("subject", "Subject line", ("wrapped", "subject")),
            _f("title", "Heading", ("email_texts", "wrapped", "title"),
               default="{friendly_name}, here's your recap 🍿"),
            _f("intro", "Intro line", ("email_texts", "wrapped", "intro"),
               default="What you watched {period}:"),
        ],
    },
    {
        "kind": "inactivity", "label": "Inactivity warning",
        "desc": "nudge for users who haven't streamed in a while",
        "placeholders": ["{media_app}", "{server_name}", "{friendly_name}", "{last_seen}"],
        "fields": [
            _f("subject", "Subject line", ("inactivity", "subject")),
            _f("title", "Heading", ("email_texts", "inactivity", "title"),
               default="Hey {friendly_name} 👋"),
            _f("message", "Body", ("inactivity", "message"), widget="textarea"),
        ],
    },
    {
        "kind": "goodbye", "label": "Goodbye",
        "desc": "sent manually when you remove an inactive user",
        "placeholders": ["{server_name}", "{friendly_name}"],
        "fields": [
            _f("subject", "Subject line", ("goodbye", "subject")),
            _f("title", "Heading", ("email_texts", "goodbye", "title"),
               default="Hey {friendly_name},"),
            _f("message", "Body", ("goodbye", "message"), widget="textarea"),
        ],
    },
    {
        "kind": "outage", "label": "Outage & recovery notices",
        "desc": "sent to everyone when the public service goes down / comes back",
        "placeholders": ["{name}", "{server_name}"],
        "fields": [
            _f("down_subject", "Down — subject", ("status_monitor", "down_subject"),
               section="Service down"),
            _f("down_message", "Down — message", ("status_monitor", "down_message"),
               widget="textarea"),
            _f("up_subject", "Recovered — subject", ("status_monitor", "up_subject"),
               section="Service recovered"),
            _f("up_message", "Recovered — message", ("status_monitor", "up_message"),
               widget="textarea"),
        ],
    },
    {
        "kind": "report", "label": "Weekly admin report",
        "desc": "requests / uptime / transcodes summary for admins",
        "placeholders": ["{server_name}"],
        "fields": [
            _f("subject", "Subject line", ("email_texts", "report", "subject"),
               default="[{server_name}] Weekly report"),
            _f("title", "Heading", ("email_texts", "report", "title"),
               default="Weekly server report"),
        ],
    },
    {
        "kind": "admin_alert", "label": "Admin alerts",
        "desc": "service down/up, stream load, disk & parity alerts",
        "placeholders": ["{server_name}", "{headline}"],
        "fields": [
            _f("subject", "Subject line", ("email_texts", "admin_alert", "subject"),
               default="[{server_name}] {headline}"),
        ],
        "note": ("Alert headlines and details are generated from what actually "
                 "happened, so only the subject format is customizable here."),
    },
]

_BY_KIND = {k["kind"]: k for k in KINDS}
_FIELDS = {(k["kind"], f["key"]): f for k in KINDS for f in k["fields"]}


# Defaults from before 1.8 that named Plex. They sit in saved settings of people who
# never edited them, so read them as today's default.
LEGACY = {
    ("It looks like you haven't watched anything in a while. If you'd like to keep your access, "
     "just fire up Plex and watch something!"): config.DEFAULTS["inactivity"]["message"],
    ("You've been given access to {server_name}. Download the Plex app on your "
     "TV, phone, or computer, sign in, and start watching. Want something we "
     "don't have? Use the request site and it'll show up automatically."): config.DEFAULTS["welcome"]["message"],
}


def get_raw(cfg: dict, path: tuple) -> str | None:
    node = cfg
    for p in path:
        if not isinstance(node, dict) or p not in node:
            return None
        node = node[p]
    return LEGACY.get(node, node) if isinstance(node, str) and node.strip() else None


def default_for(field: dict) -> str:
    if field["default"] is not None:
        return field["default"]
    node = config.DEFAULTS
    for p in field["path"]:
        node = node[p]
    return node


def effective(cfg: dict, kind: str, key: str) -> str:
    """The saved text, or the default in the email language (Settings → General)."""
    fd = _FIELDS[(kind, key)]
    raw = get_raw(cfg, fd["path"])
    default = default_for(fd)
    if raw and raw != default:
        return raw
    from .i18n import translate
    return translate(default, cfg.get("language") or "en")


def is_customized(cfg: dict, kind: str, key: str) -> bool:
    fd = _FIELDS[(kind, key)]
    raw = get_raw(cfg, fd["path"])
    return raw is not None and raw != default_for(fd)


def text(cfg: dict, kind: str, key: str, **vars) -> str:
    out = effective(cfg, kind, key)
    if "{media_app}" in out or "{request_app}" in out:
        from .names import names
        n = names(cfg)
        if not is_customized(cfg, kind, key):
            # Our own text: leave out sentences about things that aren't set up.
            missing = [p for p, ok in (("{media_app}", n["server"]), ("{request_app}", n["requests"])) if not ok]
            out = " ".join(x for x in re.split(r"(?<=[.!?])\s+", out) if not any(p in x for p in missing))
        vars.setdefault("media_app", n["server_or"])
        vars.setdefault("request_app", n["requests_or"])
    vars.setdefault("server_name", cfg.get("server_name", "Media Server"))
    for k, v in vars.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def set_value(cfg: dict, kind: str, key: str, value: str) -> None:
    """Non-empty value = save it; empty = reset to default."""
    fd = _FIELDS[(kind, key)]
    path = fd["path"]
    node = cfg
    for p in path[:-1]:
        node = node.setdefault(p, {})
    value = (value or "").strip()
    if value:
        node[path[-1]] = value
    elif path[0] == "email_texts":
        node.pop(path[-1], None)
    else:
        node[path[-1]] = default_for(fd)


def values_for(cfg: dict) -> dict:
    """kind -> key -> effective text, for prefilling the editor UI."""
    return {k["kind"]: {f["key"]: effective(cfg, k["kind"], f["key"])
                        for f in k["fields"]}
            for k in KINDS}


# =========================================================================
# v2: one editor per individual email
#
# Every email MediaMailer can send is its own catalog entry (service down,
# service back up, request approved, request available, ...). Each entry
# picks the text fields it owns from the KINDS registry above and can carry
# its own look (accent, banner image, call-to-action button, footer) stored
# under cfg["email_custom"][<email id>] in /config/config.json.
# =========================================================================

KINDS.extend([
    {
        "kind": "forgotten", "label": "Forgotten request reminder",
        "desc": "nudge for something a user requested but never watched",
        "placeholders": ["{server_name}", "{friendly_name}", "{title}"],
        "fields": [
            _f("subject", "Subject line", ("forgotten", "subject")),
            _f("title", "Heading", ("forgotten", "title")),
            _f("message", "Body", ("forgotten", "message"), widget="textarea"),
        ],
    },
    {
        "kind": "new_book", "label": "Followed author — new book",
        "desc": "sent to followers when an author they follow gets a new book",
        "placeholders": ["{server_name}", "{friendly_name}", "{author}", "{book}"],
        "fields": [
            _f("subject", "Subject line", ("email_texts", "new_book", "subject"),
               default="New book from {author}: {book}"),
            _f("title", "Heading", ("email_texts", "new_book", "title"),
               default="New from {author} 📚"),
            _f("body", "Body", ("email_texts", "new_book", "body"), widget="textarea",
               default="{book} is now on {server_name}."),
        ],
    },
])

# Per-status subject lines for request emails (fall back to the shared one).
for _k in KINDS:
    if _k["kind"] == "request":
        for _code, _label, _h, _m, _c in REQUEST_STATUSES:
            _k["fields"].append(_f(f"{_code}_subject", "Subject line",
                                   ("email_texts", "request", f"{_code}_subject"),
                                   default="{headline} — {media_title}"))
        _k["placeholders"] = ["{server_name}", "{media_title}", "{headline}", "{user}"]

_BY_KIND.clear()
_BY_KIND.update({k["kind"]: k for k in KINDS})
_FIELDS.clear()
_FIELDS.update({(k["kind"], f["key"]): f for k in KINDS for f in k["fields"]})


def request_subject(cfg: dict, code: str, **vars) -> str:
    key = f"{code}_subject"
    if (("request", key) in _FIELDS and is_customized(cfg, "request", key)):
        return text(cfg, "request", key, **vars)
    return text(cfg, "request", "subject", **vars)


REQUEST_INFO = {
    "MEDIA_PENDING": ("Request received", "when someone submits a request"),
    "MEDIA_APPROVED": ("Request approved", "when you (or an admin) approve a request"),
    "MEDIA_AUTO_APPROVED": ("Request auto-approved", "when a request is approved automatically"),
    "MEDIA_AVAILABLE": ("Request done — now available", "when the requested title lands and is ready to watch"),
    "MEDIA_DECLINED": ("Request declined", "when a request is declined"),
    "MEDIA_FAILED": ("Request failed", "when the request app could not process a request"),
    "MEDIA_PENDING_UPDATED": ("Request updated", "when a request that is still pending gets changed"),
    "MEDIA_AUTO_REQUESTED": ("Auto-requested", "when the request app asks for something on their behalf, e.g. from their watchlist"),
    "ISSUE_CREATED": ("Issue reported", "sent to admins when someone reports a problem with a title"),
    "ISSUE_COMMENT": ("Issue comment", "sent to the person who reported the issue, and admins, when someone else comments"),
    "ISSUE_RESOLVED": ("Issue resolved", "sent to the person who reported the issue, and admins"),
    "ISSUE_REOPENED": ("Issue reopened", "sent to the person who reported the issue, and admins"),
    "SOFTWARE_PENDING": ("Game request received", "when someone requests a game or software"),
    "SOFTWARE_APPROVED": ("Game request approved", "when their game or software request is approved"),
    "SOFTWARE_AVAILABLE": ("Game request done — now available", "when the requested game or software is ready"),
    "SOFTWARE_DECLINED": ("Game request declined", "when their game or software request is declined"),
    "SOFTWARE_FAILED": ("Game request failed", "when their game or software request fails"),
}


def _request_entry(code: str, label: str) -> dict:
    label, desc = REQUEST_INFO.get(code, (label, ""))
    group = ("Issues" if code.startswith("ISSUE_")
             else "Games & software" if code.startswith("SOFTWARE_") else "Requests")
    note = ("A customized message replaces the text your request app sends; leave it at "
            "the default to use the app's own text.")
    if group == "Issues":
        note = "The report or comment itself is quoted below your message."
    elif group == "Games & software":
        note = "SeerrNG only. It doesn't send these to webhooks, so MediaMailer checks its API every 5 minutes."
    elif code == "MEDIA_AUTO_REQUESTED":
        note = ("Replaces the pending or auto-approved email for requests the app made by itself. "
                "Needs its URL and API key.")
    return _entry(f"request_{code}", group, label,
                  desc if group == "Issues" else "sent to the requester " + desc, "request",
                  [f"{code}_subject", f"{code}_headline", f"{code}_message"],
                  enable=("requests", "notify_on", code), note=note)


def _entry(eid, group, label, desc, kind, keys, enable=None, note=""):
    return {"id": eid, "group": group, "label": label, "desc": desc,
            "kind": kind, "keys": keys, "enable": enable, "note": note}


CATALOG = [
    _entry("outage_down", "Service status", "Service down",
           "emailed to every user when the public service goes down",
           "outage", ["down_subject", "down_message"],
           enable=("status_monitor", "notify_users"),
           note="Sent once per outage after the configured number of failed checks. "
                "The heading uses the subject line."),
    _entry("outage_up", "Service status", "Service back up",
           "emailed when the service recovers (only after a down notice went out)",
           "outage", ["up_subject", "up_message"],
           enable=("status_monitor", "send_recovery"),
           note="The heading uses the subject line."),
]
CATALOG += [_request_entry(s[0], s[1]) for s in REQUEST_STATUSES]
CATALOG += [
    _entry("welcome", "People", "Welcome", "sent once when a new user gets access",
           "welcome", ["subject", "title", "message"], enable=("welcome", "enabled")),
    _entry("inactivity", "People", "Inactivity warning",
           "nudge for users who haven't streamed in a while",
           "inactivity", ["subject", "title", "message"], enable=("inactivity", "enabled")),
    _entry("goodbye", "People", "Goodbye",
           "sent manually from the Dashboard/Users page when you remove someone",
           "goodbye", ["subject", "title", "message"]),
    _entry("forgotten", "People", "Forgotten request reminder",
           "nudge for something a user requested but never watched",
           "forgotten", ["subject", "title", "message"], enable=("forgotten", "enabled")),
    _entry("new_episode", "New content", "Followed show — new episode",
           "sent to followers when a new episode lands",
           "new_episode", ["subject", "title", "body"], enable=("follows", "enabled")),
    _entry("new_book", "New content", "Followed author — new book",
           "sent to followers when a new book arrives in Bookshelf",
           "new_book", ["subject", "title", "body"], enable=("books", "follow_alerts")),
    _entry("calendar", "New content", "Weekly release calendar",
           "Sonarr/Radarr — what's coming this week",
           "calendar", ["subject", "title"], enable=("arr", "calendar_enabled")),
    _entry("wrapped", "New content", "Personal recap",
           "per-user watch stats, monthly or yearly",
           "wrapped", ["subject", "title", "intro"], enable=("wrapped", "enabled")),
    _entry("report", "Admin", "Weekly admin report",
           "requests / uptime / transcodes summary for admins",
           "report", ["subject", "title"], enable=("admin_report", "enabled")),
    _entry("admin_alert", "Admin", "Admin alerts",
           "service down/up, stream load, download problems, disk & parity",
           "admin_alert", ["subject"], enable=("admin", "enabled"),
           note="Alert headlines and details come from what actually happened, so only "
                "the subject format and the look are customizable."),
]
_CATALOG_BY_ID = {e["id"]: e for e in CATALOG}

STYLE_KEYS = ("accent", "bg", "card_bg", "header_title", "footer_text",
              "logo_image", "banner_image", "button_text", "button_url")


def catalog_entry(eid: str) -> dict | None:
    return _CATALOG_BY_ID.get(eid)


def entry_fields(entry: dict) -> list[dict]:
    return [_FIELDS[(entry["kind"], k)] for k in entry["keys"] if (entry["kind"], k) in _FIELDS]


def entry_placeholders(entry: dict) -> list[str]:
    return list(_BY_KIND.get(entry["kind"], {}).get("placeholders", []))


def is_enabled(cfg: dict, eid: str):
    """True/False, or None when the email has no on/off switch (manual sends)."""
    e = catalog_entry(eid)
    if not e or not e["enable"]:
        return None
    path = e["enable"]
    if len(path) == 3:  # ("requests", "notify_on", CODE)
        return path[2] in (cfg.get(path[0], {}).get(path[1]) or [])
    node = cfg.get(path[0], {})
    if path == ("status_monitor", "send_recovery"):
        return bool(node.get("send_recovery", True))
    return bool(node.get(path[1]))


def set_enabled(cfg: dict, eid: str, on: bool) -> None:
    e = catalog_entry(eid)
    if not e or not e["enable"]:
        return
    path = e["enable"]
    node = cfg.setdefault(path[0], {})
    if len(path) == 3:
        lst = list(node.get(path[1]) or [])
        if on and path[2] not in lst:
            lst.append(path[2])
        if not on and path[2] in lst:
            lst.remove(path[2])
        node[path[1]] = lst
    else:
        node[path[1]] = bool(on)


def style_for(cfg: dict, eid: str) -> dict:
    raw = (cfg.get("email_custom") or {}).get(eid) or {}
    return {k: str(raw.get(k) or "") for k in STYLE_KEYS}


def set_style(cfg: dict, eid: str, values: dict) -> None:
    clean = {k: str(values.get(k) or "").strip() for k in STYLE_KEYS}
    clean = {k: v for k, v in clean.items() if v}
    store = cfg.setdefault("email_custom", {})
    if clean:
        store[eid] = clean
    else:
        store.pop(eid, None)


def theme_for(cfg: dict, eid: str) -> dict:
    """Global email theme with this email's own overrides applied."""
    t = dict(cfg.get("email_theme") or {})
    sn = cfg.get("server_name", "Media Server")
    for k, v in style_for(cfg, eid).items():
        if v:
            t[k] = v.replace("{server_name}", sn) if k in (
                "header_title", "footer_text", "button_text", "button_url") else v
    t.setdefault("banner_image", "")
    t.setdefault("button_text", "")
    t.setdefault("button_url", "")
    return t


def is_entry_customized(cfg: dict, eid: str) -> bool:
    e = catalog_entry(eid)
    if not e:
        return False
    if any(is_customized(cfg, e["kind"], k) for k in e["keys"]
           if (e["kind"], k) in _FIELDS):
        return True
    return any(style_for(cfg, eid).values())
