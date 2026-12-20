"""SMTP mailer with Jinja2 HTML templates and inline (CID) image embedding.

Any `src="cid:<filename>"` reference in the rendered HTML is attached inline
from /config/images, so logos and newsletter images display everywhere —
no public hosting needed.
"""
import os
import re
import smtplib
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import db

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates", "email")
IMAGES_DIR = os.path.join(os.environ.get("CONFIG_DIR", "/config"), "images")
env = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html"]),
)

from markupsafe import Markup, escape  # noqa: E402
env.filters["nl2br"] = lambda s: Markup("<br>".join(escape(s or "").splitlines()))

_CID_RE = re.compile(r'cid:([\w.\- ]+)')


def _luma(hexc: str) -> float:
    h = (hexc or "").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 128.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _mix(hexc: str, target: str, t: float) -> str:
    h1, h2 = hexc.lstrip("#"), target.lstrip("#")
    try:
        vals = [round(int(h1[i:i + 2], 16) * (1 - t) + int(h2[i:i + 2], 16) * t)
                for i in (0, 2, 4)]
        return "#" + "".join(f"{v:02x}" for v in vals)
    except (ValueError, IndexError):
        return hexc


def enrich_theme(theme: dict | None) -> dict:
    """Derive readable colors so a dark accent never produces invisible text:
    accent_text = accent adjusted for contrast against the card background;
    accent_fg   = black/white text for use ON accent-colored backgrounds."""
    t = dict(theme or {})
    accent = t.get("accent") or "#6366f1"
    card = t.get("card_bg") or "#1f2937"
    lc = _luma(card)
    at = accent
    for _ in range(30):
        if abs(_luma(at) - lc) >= 120:
            break
        at = _mix(at, "#ffffff" if lc < 128 else "#000000", 0.16)
    t["accent_text"] = at
    t["accent_fg"] = "#111827" if _luma(accent) >= 140 else "#ffffff"
    t.setdefault("header_align", "left")
    return t


def render(template_name: str, **ctx) -> str:
    if "theme" in ctx:
        ctx["theme"] = enrich_theme(ctx["theme"])
    ctx.setdefault("_tpl", template_name)
    return env.get_template(template_name).render(**ctx)


def resolve_inline_images(cfg: dict, html: str) -> str:
    """Swap cid: image refs for Cloudinary CDN URLs (uploaded once, cached),
    so logos/newsletter images don't appear as attachments in mail clients.
    Falls back to CID attachment when Cloudinary isn't configured."""
    from .integrations.cloudinary import Cloudinary
    c = cfg.get("cloudinary", {})
    cl = Cloudinary(c.get("cloud_name", ""), c.get("api_key", ""), c.get("api_secret", ""))
    if not cl.configured:
        return html
    for cid in sorted(set(_CID_RE.findall(html))):
        path = os.path.join(IMAGES_DIR, os.path.basename(cid))
        if not os.path.isfile(path):
            continue
        try:
            st = os.stat(path)
            key = f"asset:{cid}:{int(st.st_mtime)}:{st.st_size}"
            url = db.poster_get(key)
            if not url:
                import hashlib
                with open(path, "rb") as f:
                    data = f.read()
                pid = "mediamailer/assets/" + hashlib.sha1(key.encode()).hexdigest()[:16]
                url = cl.upload(data, pid)
                if url:
                    db.poster_set(key, url)
            if url:
                html = html.replace(f"cid:{cid}", url)
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Image CDN upload failed for {cid}: {e}")
    return html


def send(cfg: dict, kind: str, to: str, subject: str, html: str,
         bcc: list[str] | None = None) -> bool:
    from . import push
    try:
        if push.route(cfg, kind, to, subject, html):
            return True  # this user gets push only
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Push routing failed: {e}")
    smtp = cfg["smtp"]
    if not smtp["host"] or not smtp["from_email"]:
        db.log_email(kind, to, subject, "error", "SMTP not configured")
        return False
    html = resolve_inline_images(cfg, html)

    msg = MIMEMultipart("related")
    msg["Subject"] = subject
    msg["From"] = formataddr((smtp["from_name"] or "Plex", smtp["from_email"]))
    msg["To"] = to
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText("This email requires an HTML-capable client.", "plain"))
    alt.attach(MIMEText(html, "html"))
    msg.attach(alt)

    for cid in sorted(set(_CID_RE.findall(html))):
        path = os.path.join(IMAGES_DIR, os.path.basename(cid))
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                img = MIMEImage(f.read())
            img.add_header("Content-ID", f"<{cid}>")
            img.add_header("Content-Disposition", "inline", filename=cid)
            msg.attach(img)
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Could not embed image {cid}: {e}")

    recipients = [to] + (bcc or [])
    try:
        if smtp["use_ssl"]:
            server = smtplib.SMTP_SSL(smtp["host"], int(smtp["port"]), timeout=30)
        else:
            server = smtplib.SMTP(smtp["host"], int(smtp["port"]), timeout=30)
        with server:
            if smtp["use_tls"] and not smtp["use_ssl"]:
                server.starttls()
            if smtp["username"]:
                server.login(smtp["username"], smtp["password"])
            server.sendmail(smtp["from_email"], recipients, msg.as_string())
        db.log_email(kind, to, subject, "sent")
        return True
    except Exception as e:  # noqa: BLE001
        db.log_email(kind, to, subject, "error", str(e))
        db.applog("error", f"SMTP send to {to} failed: {e}")
        return False


def list_images() -> list[str]:
    try:
        return sorted(f for f in os.listdir(IMAGES_DIR)
                      if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")))
    except FileNotFoundError:
        return []
