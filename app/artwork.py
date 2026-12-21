"""Pictures in emails.

Posters and covers sit on the media server or book app, usually on a LAN
address behind a key, so an inbox can't load them and the address must never
be in an email. MediaMailer downloads each one, shrinks it and attaches it to
the email (src="cid:..."). With Cloudinary set up it's hosted there instead.
Pictures that are already public, such as TMDB's, are linked as they are.
"""
import hashlib
import io
import ipaddress
import os
from urllib.parse import urlsplit

from PIL import Image

from . import db
from .integrations.cloudinary import Cloudinary

ART_DIR = os.path.join(os.environ.get("CONFIG_DIR", "/config"), "artwork")
SIZE = (240, 360)               # twice the largest size an email shows
MAX_BYTES = 20 * 1024 * 1024


def cloudinary(cfg: dict) -> Cloudinary:
    c = cfg.get("cloudinary") or {}
    return Cloudinary(c.get("cloud_name", ""), c.get("api_key", ""), c.get("api_secret", ""))


def is_public(url: str) -> bool:
    """An https address any inbox can load, with nothing private in it."""
    u = urlsplit(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa")):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return not any(k in u.query.lower() for k in ("key=", "token=", "password="))


def _shrink(data: bytes) -> bytes:
    """A small JPEG. Raises if data isn't a picture, such as a login page."""
    if len(data) > MAX_BYTES:
        raise ValueError("picture is too large")
    img = Image.open(io.BytesIO(data))
    img.thumbnail(SIZE)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=82)
    return out.getvalue()


def src(cfg: dict, key: str, fetch) -> str:
    """The img src for one picture, or "" if it can't be had. fetch() -> bytes runs once per key."""
    digest = hashlib.sha1(key.encode()).hexdigest()[:20]
    name = f"art-{digest}.jpg"
    path = os.path.join(ART_DIR, name)
    cl = cloudinary(cfg)
    if cl.configured:
        hosted = db.poster_get("cl:" + digest)
        if hosted:
            return hosted
    try:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
        else:
            data = _shrink(fetch())
        if cl.configured:
            hosted = cl.upload(data, f"mediamailer/{digest}")
            if hosted:
                db.poster_set("cl:" + digest, hosted)
                return hosted
            db.applog("warn", "Cloudinary upload failed, so the picture is attached to the email instead")
        if not os.path.isfile(path):
            os.makedirs(ART_DIR, exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
        return "cid:" + name
    except Exception as e:  # noqa: BLE001
        # The error can hold the address with its key, so only its type is logged.
        db.applog("warn", f"A poster or cover couldn't be loaded ({type(e).__name__})")
        return ""


def cover(cfg: dict, row: dict) -> str:
    """For a book, album or game row: cover_fetch if its app needs a sign-in, else its public address."""
    if row.get("cover_fetch"):
        return src(cfg, f"{row.get('source')}:{row['cover_key']}", row["cover_fetch"])
    url = row.get("cover_url") or row.get("cover") or ""
    return url if is_public(url) else ""
