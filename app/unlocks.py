"""What each service lets MediaMailer do, in plain words. Shown when someone
turns a service on, in setup and in Settings, and together on the Help page.

Keep this true: if a job starts or stops using a service, change its line here.
"""
_LIBRARY = ["Put new movies, shows and music in digests, with posters",
            "Email people when a show they follow gets a new episode",
            "Welcome new users",
            "Show what's playing now, and stop a stream"]
_HISTORY = ["Show stats: most watched, top users and forgotten titles",
            "Send each person a recap of what they watched",
            "Warn people who haven't watched in a while",
            "Put each person's favorites first in their digest",
            "Remind people about requests they never watched, together with a Seerr app"]
_JELLY = [*_LIBRARY, "Alert you when the server goes down"]
_SEERR = ["Email people when their request is approved, available or declined",
          "Email you and the reporter about issues",
          "Look up people's email addresses, and import its users",
          "Let you approve or decline requests from the Server page"]
_CALENDAR = "Email a weekly calendar of what's coming"
_ARR = ["Show downloads on the Server page", "Alert you when a download gets stuck or fails"]
_BOOKS = "Put new books in digests, with covers"
_MANAGER = ["Put new books in digests", "Email people when an author they follow gets a new book", "Add book totals to your weekly report"]

UNLOCKS = {
    "plex": ["Alert you when Plex, or its remote access, goes down", "Rescan your libraries from the Server page",
             "Link emails straight to Plex", "Do the rest together with Tautulli"],
    "tautulli": [*_LIBRARY, *_HISTORY, "Look up people's email addresses"],
    "jellyfin": _JELLY, "emby": _JELLY, "silo": _JELLY,
    "playback_reporting": _HISTORY, "jellystat": _HISTORY,
    "history:silo": [*_HISTORY, "Look up people's email addresses"],
    "seerr": _SEERR, "overseerr": _SEERR, "jellyseerr": _SEERR,
    "seerrng": [*_SEERR, "Email people about game and software requests"],
    "ombi": ["Email people when their request is approved, available or declined", "Look up people's email addresses, and import its users"],
    "sonarr": [f"{_CALENDAR}: episodes", *_ARR, "Search for missing episodes from the Server page"],
    "radarr": [f"{_CALENDAR}: movies", *_ARR, "Search for missing movies from the Server page"],
    "audiobookshelf": ["Put new audiobooks in digests, with covers", "Add listening time to each person's recap",
                       "Add library totals to your weekly report", "Import its users"],
    "kavita": ["Put new books, comics and manga in digests, with covers", "Add reading to each person's recap",
               "Add library totals to your weekly report", "Import its users"],
    "grimmory": [_BOOKS, "Import its users"],
    "calibre": [_BOOKS], "calibre_web": [_BOOKS],
    "komga": ["Put new comics and manga in digests, with covers", "Import its users"],
    "shelfarr": ["Put finished book requests in digests", "Add book requests to your weekly report"],
    "bookshelf": _MANAGER, "bindery": _MANAGER,
    "lidarr": ["Put new albums in digests, with covers"],
    "navidrome": ["Put new albums in digests, with covers"],
    "romm": ["Put new games in digests, with covers", "Import its users"],
    "romarr": ["Put newly downloaded games in digests"],
    "questarr": ["Put new games in digests, with covers"],
    "wizarr": ["Welcome people as soon as they accept an invitation", "Use the email address they signed up with", "Import its users"],
    "authentik": ["Look up people's email addresses", "Import its users"],
    "organizr": ["Look up people's email addresses", "Import its users"],
    "maintainerr": ["Add a “leaving soon” list to digests"],
    "uptime_kuma": ["Alert you when one of its monitors goes down", "Add uptime to your weekly report"],
    "cloudinary": ["Host pictures online, so emails are smaller"],
}


def for_option(step: str, option: str) -> list[str]:
    """Silo is both a media server and a watch history source."""
    return UNLOCKS.get(f"{step}:{option}") or UNLOCKS.get(option) or []
