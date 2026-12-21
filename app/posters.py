"""Request-email posters: find the title's poster (Seerr webhook image, or a
Seerr/TMDB lookup by tmdbId). TMDB pictures are public, so they're linked, or
re-hosted once when Cloudinary is set up. Others are attached: see artwork.py.
"""
import hashlib

import httpx

from . import artwork, db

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
    """The img src for a title's picture: linked if it's public, otherwise hosted or attached."""
    if url and url.startswith("/"):
        url = (cfg.get("overseerr", {}).get("url") or "").rstrip("/") + url
    if not url.startswith("http"):
        return ""
    public = artwork.is_public(url)
    cl = artwork.cloudinary(cfg)
    if public and not cl.configured:
        return url
    if not public:
        return artwork.src(cfg, url, lambda: _download(url)) if tag == "poster" else ""
    key = f"req:{hashlib.sha1(url.encode()).hexdigest()[:20]}"
    hit = db.poster_get(key)
    if hit:
        return hit
    try:
        out = cl.upload(_download(url), f"mediamailer/requests/{tag}-{key[4:]}")
        if out:
            db.poster_set(key, out)
            return out
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Request poster upload failed: {e}")
    return url


def _download(url: str) -> bytes:
    r = httpx.get(url, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r.content
