"""Built-in color themes, used by both the web app and the emails.

Each theme is three colors; everything else is derived. The ones named after
other apps borrow only their colors, taken from each project's own stylesheet.
"""
from .mailer import _luma, _mix

DEFAULT = "oled"
# id: (label, accent, page background, card background)
THEMES = {
    "oled": ("OLED silver", "#c8ccd2", "#000000", "#0a0a0a"),
    "seerr": ("Seerr", "#6366f1", "#111827", "#1f2937"),
    "seerrng": ("SeerrNG", "#9773f6", "#0f1340", "#171d59"),
    "romm": ("RomM", "#8b74e8", "#07070f", "#181820"),
    "tautulli": ("Tautulli", "#cc7b19", "#1f1f1f", "#282828"),
    "plex": ("Plex", "#e5a00d", "#1a1b1d", "#282a2d"),
    "silo": ("Silo", "#e8e8ec", "#141417", "#1c1c20"),
    "emby": ("Emby", "#52b54b", "#101010", "#1e1e1e"),
    "jellyfin": ("Jellyfin", "#00a4dc", "#101010", "#202020"),
    "amber": ("OLED amber", "#f5a524", "#000000", "#0a0a0a"),
}
# Extra looks that only make sense in an email.
EMAIL_ONLY = {
    "blue": ("Midnight blue", "#4f8ef7", "#0a1020", "#131b30"),
    "crimson": ("Crimson", "#e34d5c", "#160a0d", "#241318"),
    "emerald": ("Emerald", "#2fbf8f", "#0a1512", "#12241d"),
    "light": ("Light", "#4f46e5", "#f3f4f6", "#ffffff"),
    "light-amber": ("Light, amber", "#b45309", "#f5f5f4", "#ffffff"),
}


def swatches(emails: bool = False) -> list[dict]:
    items = {**THEMES, **EMAIL_ONLY} if emails else THEMES
    return [{"id": k, "label": v[0], "accent": v[1], "bg": v[2], "card": v[3]} for k, v in items.items()]


def readable(color: str, on: str, gap: int = 120) -> str:
    """color, lightened until it reads as text on a dark surface."""
    for _ in range(30):
        if abs(_luma(color) - _luma(on)) >= gap:
            break
        color = _mix(color, "#ffffff", 0.16)
    return color


def css(theme_id: str) -> str:
    """The app's CSS variables for a theme."""
    _label, accent, bg, card = THEMES.get(theme_id) or THEMES[DEFAULT]
    text = readable(accent, card)
    v = {
        "bg": bg, "bg2": _mix(bg, card, 0.5), "panel": card, "panel2": _mix(card, "#ffffff", 0.03),
        "raise": _mix(card, "#ffffff", 0.06), "raise2": _mix(card, "#ffffff", 0.1),
        "accent": accent, "accent2": text, "accent3": _mix(text, "#ffffff", 0.3),
        "accent-hover": _mix(accent, "#ffffff", 0.18), "accent-dark": _mix(accent, "#000000", 0.15),
        "accent-ink": "#000000" if _luma(accent) >= 110 else "#ffffff",
    }
    return ":root{" + "".join(f"--{k}:{c};" for k, c in v.items()) + "}"
