"""Request-email posters: find the title's poster (Seerr webhook image, or a
Seerr/TMDB lookup by tmdbId), re-host it on Cloudinary once, return the CDN URL.

Cached in the poster table so each title is uploaded only once.  Falls back to
the public TMDB URL when Cloudinary isn't configured or the upload fails —
TMDB images are public and safe to put in email.
"""
import hashlib

import httpx

from . import db
from .integrations.cloudinary import Cloudinary

TMDB_IMG = "https://image.tmdb.org/t/p/w500"


def _seerr_lookup(cfg: dict, media_type: str, tmdb_id) -> dict:
    o = cfg.get("overseerr", {})
    if not (o.get("url") and o.get("api_key") and tmdb_id):
        return {}
    kind = "movie" if str(media_type).lower() == "movie" else "tv"
    try:
        r = httpx.get(f"{o['url'].rstrip('/')}/api/v1/{kind}/{tmdb_id}",
                      headers={"X-Api-Key": o["api_key"]}, timeout=15)
        r.raise_for_status()
        return r.json()
    except Exception:  # noqa: BLE001
        return {}


def details(cfg: dict, media_type: str, tmdb_id) -> dict:
    """{poster, backdrop, year, overview} from Seerr (TMDB) — public URLs."""
    d = _seerr_lookup(cfg, media_type, tmdb_id)
    if not d:
        return {}
    return {
        "poster": TMDB_IMG + d["posterPath"] if d.get("posterPath") else "",
        "backdrop": "https://image.tmdb.org/t/p/w780" + d["backdropPath"] if d.get("backdropPath") else "",
        "year": (d.get("releaseDate") or d.get("firstAirDate") or "")[:4],
        "overview": d.get("overview") or "",
    }


def cdn(cfg: dict, url: str, tag: str = "poster") -> str:
    """Re-host a public image on Cloudinary (cached). Returns the best URL we have."""
    if not url:
        return ""
    key = f"req:{hashlib.sha1(url.encode()).hexdigest()[:20]}"
    hit = db.poster_get(key)
    if hit:
        return hit
    c = cfg.get("cloudinary", {})
    cl = Cloudinary(c.get("cloud_name", ""), c.get("api_key", ""), c.get("api_secret", ""))
    if not cl.configured:
        return url
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True)
        r.raise_for_status()
        out = cl.upload(r.content, f"mediamailer/requests/{tag}-{key[4:]}")
        if out:
            db.poster_set(key, out)
            return out
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Request poster upload failed: {e}")
    return url
