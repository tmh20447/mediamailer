"""SMTP mailer with Jinja2 HTML templates and inline (CID) image embedding.

Any `src="cid:<filename>"` reference in the rendered HTML is attached inline
from /config/images or /config/artwork, so logos and newsletter images display everywhere —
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
def _t(text: str, lang: str = "en") -> str:
    from .i18n import translate
    return translate(text, lang)


env.globals["t"] = _t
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
    accent = t.get("accent") or "#c8ccd2"
    card = t.get("card_bg") or "#0a0a0a"
    lc = _luma(card)
    at = accent
    for _ in range(30):
        if abs(_luma(at) - lc) >= 120:
            break
        at = _mix(at, "#ffffff" if lc < 128 else "#000000", 0.16)
    t["accent_text"] = at
    t["accent_fg"] = "#111827" if _luma(accent) >= 140 else "#ffffff"
    t["light"] = lc >= 160
    # The poster box in request emails stays dark on light themes.
    box = "#111827" if t["light"] else (t.get("bg") or "#000000")
    t["box"] = box
    try:
        t["box_rgb"] = ",".join(str(int(box[i:i + 2], 16)) for i in (1, 3, 5))
    except ValueError:
        t["box"], t["box_rgb"] = "#111827", "17,24,39"
    t.setdefault("header_align", "left")
    return t


# Dark-theme text colours in the templates and what they become on a light card.
_LIGHT_TEXT = {"#ffffff": "#111827", "#fff": "#111827", "white": "#111827",
               "#e5e7eb": "#1f2937", "#d1d5db": "#374151", "#9ca3af": "#4b5563",
               "#6b7280": "#4b5563", "#818cf8": "#4f46e5"}
_LIGHT_BG = {"#1f2937": "#f3f4f6", "#374151": "#e5e7eb", "#111827": "#ffffff"}
_STYLE_RE = re.compile(r'style="([^"]*)"')


def _lighten_style(style: str, accent: str) -> str:
    on_accent = accent and accent.lower() in style.lower() and "background" in style.lower()
    def col(m):
        prop, val = m.group(1), m.group(2)
        if prop.lower() == "color" and not on_accent:
            return f"{prop}:{_LIGHT_TEXT.get(val.lower(), val)}"
        if prop.lower() in ("background", "background-color"):
            return f"{prop}:{_LIGHT_BG.get(val.lower(), val)}"
        return m.group(0)
    style = re.sub(r"(color|background-color|background)\s*:\s*(#[0-9a-fA-F]{3,6}\b|white)", col, style)
    style = re.sub(r"(border(?:-top|-bottom|-left|-right)?\s*:\s*1px solid )(#374151|#1f2937)",
                   lambda m: m.group(1) + "#e5e7eb", style)
    if not on_accent:
        style = style.replace("rgba(255,255,255,0.1)", "rgba(0,0,0,0.1)").replace("rgba(255,255,255,.1)", "rgba(0,0,0,.1)")
    return style


def lighten(html: str, theme: dict) -> str:
    """Recolour hard-coded dark-theme text for a light email theme."""
    accent = (theme or {}).get("accent") or ""
    # Regions marked keep-dark (e.g. the backdrop box in request emails) stay as designed.
    parts = re.split(r"(<!--keep-dark-->.*?<!--/keep-dark-->)", html, flags=re.S)
    html = "".join(p if p.startswith("<!--keep-dark-->") else
                   _STYLE_RE.sub(lambda m: f'style="{_lighten_style(m.group(1), accent)}"', p)
                   for p in parts)
    return (html.replace('content="dark"', 'content="light"')
                .replace('class="gm-s"', 'class="gm-off"').replace('class="gm-d"', 'class="gm-off"'))


def render(template_name: str, **ctx) -> str:
    if "theme" in ctx:
        ctx["theme"] = enrich_theme(ctx["theme"])
    ctx.setdefault("_tpl", template_name)
    if "lang" not in ctx:
        try:
            from . import config as _config
            ctx["lang"] = _config.load().get("language") or "en"
        except Exception:  # noqa: BLE001
            ctx["lang"] = "en"
    html = env.get_template(template_name).render(**ctx)
    if (ctx.get("theme") or {}).get("light"):
        html = lighten(html, ctx["theme"])
    return html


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
        path = image_path(cid)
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


# Event-driven emails that may wait for quiet hours / be combined into one.
DEFERRABLE = {"request", "issue", "follow"}
# Codes that mean "this address will never work", not "try later".
HARD_BOUNCE_CODES = {550, 551, 553, 554}


def in_quiet_hours(cfg: dict, now=None) -> bool:
    dv = cfg.get("delivery") or {}
    if not dv.get("quiet_enabled"):
        return False
    import datetime as _dt
    h = (now or _dt.datetime.now()).hour
    start, end = int(dv.get("quiet_start", 22)), int(dv.get("quiet_end", 8))
    if start == end:
        return False
    return (start <= h < end) if start < end else (h >= start or h < end)


def _should_queue(cfg: dict, kind: str) -> bool:
    if kind not in DEFERRABLE:
        return False
    dv = cfg.get("delivery") or {}
    return in_quiet_hours(cfg) or int(dv.get("batch_minutes") or 0) > 0


def _is_hard_bounce(exc: Exception) -> bool:
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(int(code) in HARD_BOUNCE_CODES or 500 <= int(code) < 600
                   for code, _ in exc.recipients.values())
    if isinstance(exc, smtplib.SMTPResponseException):
        return int(exc.smtp_code) in HARD_BOUNCE_CODES
    return False


def _emit(cfg: dict, event: str, kind: str, to: str, subject: str, error: str = ""):
    try:
        from . import events
        data = {"kind": kind, "to": to, "subject": subject}
        if error:
            data["error"] = error[:300]
        events.emit(cfg, event, data)
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Event hook failed: {e}")


def send(cfg: dict, kind: str, to: str, subject: str, html: str,
         bcc: list[str] | None = None, queue: bool = True) -> bool:
    dv = cfg.get("delivery") or {}
    if kind != "test" and dv.get("skip_bounced", True) and db.bounce_get(to):
        db.log_email(kind, to, subject, "skipped", "address bounced before; fix it on the Users page")
        return False
    if queue and _should_queue(cfg, kind):
        db.outbox_add(kind, to, subject, html, ",".join(bcc or []))
        db.log_email(kind, to, subject, "queued",
                     "quiet hours" if in_quiet_hours(cfg) else "batching")
        _emit(cfg, "email.queued", kind, to, subject)
        return True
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
    msg["From"] = formataddr((smtp["from_name"] or "Media Server", smtp["from_email"]))
    msg["To"] = to
    # One-click unsubscribe (RFC 2369 + RFC 8058) for any email carrying a
    # per-user preferences link. Improves inbox placement for bulk senders.
    _pref = re.search(r'https?://[^\s"\'<>]+/prefs\?t=[^\s"\'<>]+', html)
    if _pref:
        _unsub = _pref.group(0).replace("&amp;", "&")
        _mailto = f'mailto:{smtp["from_email"]}?subject=unsubscribe'
        msg["List-Unsubscribe"] = f"<{_mailto}>, <{_unsub}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    alt = MIMEMultipart("alternative")
    text_body = push.to_text(html, 100000) or "View this email in an HTML-capable mail client."
    alt.attach(MIMEText(text_body, "plain"))
    alt.attach(MIMEText(html, "html"))
    msg.attach(alt)

    for cid in sorted(set(_CID_RE.findall(html))):
        path = image_path(cid)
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
        _emit(cfg, "email.sent", kind, to, subject)
        return True
    except Exception as e:  # noqa: BLE001
        hard = _is_hard_bounce(e)
        db.log_email(kind, to, subject, "bounced" if hard else "error", str(e))
        db.applog("error", f"SMTP send to {to} failed: {e}")
        if hard:
            db.bounce_add(to, str(e))
        _emit(cfg, "email.bounced" if hard else "email.failed", kind, to, subject, str(e))
        return False


def flush_outbox(cfg: dict, force: bool = False) -> int:
    """Send queued emails once quiet hours are over and the batch window has passed.
    Several queued updates for one person become a single email."""
    import time as _t
    if in_quiet_hours(cfg) and not force:
        return 0
    rows = db.outbox_all()
    if not rows:
        return 0
    window = int((cfg.get("delivery") or {}).get("batch_minutes") or 0) * 60
    by_to: dict[str, list] = {}
    for r in rows:
        by_to.setdefault(r["recipient"].lower(), []).append(r)
    sent = 0
    now = _t.time()
    for items in by_to.values():
        if not force and window and now - items[0]["ts"] < window:
            continue
        to = items[0]["recipient"]
        bcc = [b for b in (items[0]["bcc"] or "").split(",") if b]
        if len(items) == 1:
            r = items[0]
            ok = send(cfg, r["kind"], to, r["subject"], r["html"], bcc=bcc or None, queue=False)
        else:
            from . import push
            entries = [{"subject": r["subject"], "text": push.to_text(r["html"], 280)} for r in items]
            subject = f"{len(items)} updates from {cfg.get('server_name', 'Media Server')}"
            html = render("updates.html", server_name=cfg.get("server_name", "Media Server"),
                          theme=cfg.get("email_theme", {}), entries=entries, subject=subject)
            ok = send(cfg, "batch", to, subject, html, bcc=bcc or None, queue=False)
        db.outbox_delete(r["id"] for r in items)
        sent += 1 if ok else 0
    return sent


def image_path(name: str) -> str:
    """Uploaded images and downloaded artwork, by the name used in cid: links."""
    from .artwork import ART_DIR
    name = os.path.basename(name)
    return os.path.join(ART_DIR if name.startswith("art-") else IMAGES_DIR, name)


def list_images() -> list[str]:
    try:
        return sorted(f for f in os.listdir(IMAGES_DIR)
                      if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")))
    except FileNotFoundError:
        return []
