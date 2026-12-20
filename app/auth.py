"""Single-admin authentication with optional TOTP 2FA.

Storage: /config/auth.json  (password hash, TOTP secret, backup-code hashes)
Sessions: signed cookie via itsdangerous, secret persisted in /config/.secret
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import struct
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, TimestampSigner
from starlette.middleware.base import BaseHTTPMiddleware

from . import config as appconfig

CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config")
AUTH_PATH = os.path.join(CONFIG_DIR, "auth.json")
TOTP_FIELDS = ("totp_secret", "totp_pending_secret")

SESSION_COOKIE = "pm_session"
PENDING_COOKIE = "pm_pending"
SESSION_MAX_AGE = 7 * 86400
PENDING_MAX_AGE = 300

_lock = threading.Lock()
_failed: dict[str, list[float]] = {}  # ip -> [timestamps]

templates = Jinja2Templates(
    directory=os.path.join(os.path.dirname(__file__), "templates", "ui"))


# ---------- storage ----------

def signer() -> TimestampSigner:
    return TimestampSigner(appconfig.get_secret())


def load_auth() -> dict | None:
    with _lock:
        try:
            with open(AUTH_PATH) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None
    for k in TOTP_FIELDS:
        if data.get(k):
            data[k] = appconfig.decrypt_value(data[k])
    return data


def save_auth(data: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    out = dict(data)
    for k in TOTP_FIELDS:
        if out.get(k):
            out[k] = appconfig.encrypt_value(out[k])
    with _lock:
        tmp = AUTH_PATH + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=2)
        os.replace(tmp, AUTH_PATH)
        try:
            os.chmod(AUTH_PATH, 0o600)
        except OSError:
            pass


def account_exists() -> bool:
    a = load_auth()
    return bool(a and a.get("pw_hash"))


# ---------- password hashing ----------

def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000)
    return dk.hex(), salt


def verify_password(password: str, pw_hash: str, salt: str) -> bool:
    dk, _ = hash_password(password, salt)
    return hmac.compare_digest(dk, pw_hash)


# ---------- TOTP (RFC 6238, SHA1, 6 digits, 30s) ----------

def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret_b32: str, at: float | None = None, offset: int = 0) -> str:
    pad = "=" * (-len(secret_b32) % 8)
    key = base64.b32decode(secret_b32.upper() + pad)
    counter = int((at if at is not None else time.time()) // 30) + offset
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    o = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(secret_b32: str, code: str) -> bool:
    code = code.strip().replace(" ", "")
    return any(hmac.compare_digest(totp_code(secret_b32, offset=o), code)
               for o in (-1, 0, 1))


def make_backup_codes() -> tuple[list[str], list[str]]:
    """Returns (plaintext codes, sha256 hashes)."""
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
    return codes, [hashlib.sha256(c.encode()).hexdigest() for c in codes]


def use_backup_code(auth: dict, code: str) -> bool:
    h = hashlib.sha256(code.strip().lower().encode()).hexdigest()
    hashes = auth.get("backup_codes", [])
    if h in hashes:
        hashes.remove(h)
        auth["backup_codes"] = hashes
        save_auth(auth)
        return True
    return False


# ---------- rate limiting ----------

def too_many_failures(ip: str) -> bool:
    now = time.time()
    attempts = [t for t in _failed.get(ip, []) if now - t < 300]
    _failed[ip] = attempts
    return len(attempts) >= 5


def record_failure(ip: str) -> None:
    _failed.setdefault(ip, []).append(time.time())


# ---------- session helpers ----------

def _unsign(value: str | None, max_age: int) -> str | None:
    if not value:
        return None
    try:
        return signer().unsign(value, max_age=max_age).decode()
    except (BadSignature, SignatureExpired):
        return None


PREFS_MAX_AGE = 180 * 86400


def prefs_url(cfg: dict, username: str | None) -> str | None:
    """Signed self-serve preferences link for email footers."""
    base = (cfg.get("app", {}).get("base_url") or "").rstrip("/")
    if not base or not username:
        return None
    from urllib.parse import quote
    token = signer().sign(f"prefs:{username}".encode()).decode()
    return f"{base}/prefs?t={quote(token)}"


def prefs_username(token: str) -> str | None:
    val = _unsign(token, PREFS_MAX_AGE)
    if val and val.startswith("prefs:"):
        return val[len("prefs:"):]
    return None



# --- Authentik forward auth via NPM ---
# Trusted only when ALL hold: request comes from the NPM source address,
# carries the shared proxy secret NPM injects, and has X-authentik-username.
def _proxy_secret() -> str:
    s = os.environ.get("MM_PROXY_SECRET") or os.environ.get("PM_PROXY_SECRET", "")
    if not s:
        try:
            with open(os.path.join(os.environ.get("CONFIG_DIR", "/config"), ".proxy_secret")) as f:
                s = f.read().strip()
        except OSError:
            s = ""
    return s

_TRUSTED_NETS = []
for _n in (os.environ.get("MM_TRUSTED_PROXIES") or os.environ.get("PM_TRUSTED_PROXIES") or "172.17.0.1/32").split(","):
    _n = _n.strip()
    if _n:
        try:
            _TRUSTED_NETS.append(ipaddress.ip_network(_n, strict=False))
        except ValueError:
            pass

def _authentik_user(request) -> str | None:
    secret = _proxy_secret()
    if not secret or request.client is None:
        return None
    # X-MediaMailer-Proxy; X-PlexMailer-Proxy still accepted from older proxy configs
    sent = (request.headers.get("x-mediamailer-proxy")
            or request.headers.get("x-plexmailer-proxy", ""))
    if not hmac.compare_digest(sent, secret):
        return None
    user = request.headers.get("x-authentik-username", "").strip()
    if not user:
        return None
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return None
    if not any(ip in n for n in _TRUSTED_NETS):
        return None
    a = load_auth() or {}
    return a.get("username") or user

def current_user(request: Request) -> str | None:
    _ak = _authentik_user(request)
    if _ak:
        return _ak
    return _unsign(request.cookies.get(SESSION_COOKIE), SESSION_MAX_AGE)


def set_session(response, username: str) -> None:
    token = signer().sign(username.encode()).decode()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE,
                        httponly=True, samesite="lax")


# ---------- middleware ----------

PUBLIC_PATHS = {"/health", "/login", "/login/2fa", "/setup", "/logout", "/prefs"}
PUBLIC_PREFIXES = ("/static/", "/webhook/", "/public/", "/media/", "/api/v1/")
FRAMEABLE_PREFIXES = ("/public/",)


def _cross_site(request: Request) -> bool:
    """CSRF guard for cookie-authed state changes (defense in depth on top of
    SameSite=lax): reject POSTs whose Origin/Referer/Sec-Fetch-Site indicate a
    different site. Same-host and non-browser (no headers) requests pass."""
    sfs = request.headers.get("sec-fetch-site")
    if sfs and sfs not in ("same-origin", "same-site", "none"):
        return True
    origin = request.headers.get("origin") or request.headers.get("referer")
    if origin:
        try:
            from urllib.parse import urlparse
            ohost = urlparse(origin).netloc
            if ohost and ohost != request.headers.get("host", ""):
                return True
        except ValueError:
            pass
    return False


SEC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}


ARCHIVE_HOST_ALLOWED = ("/public/", "/static/", "/media/", "/webhook/")
ARCHIVE_HOST_EXACT = {"/health", "/prefs"}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Public newsletter domain (e.g. newsletters.example.com): serve ONLY
        # the public archive + prefs; the admin UI never answers on this host.
        archive_domain = appconfig.get_app_setting("archive_domain").strip().lower()
        if archive_domain:
            host = (request.headers.get("x-forwarded-host")
                    or request.headers.get("host", "")).split(":")[0].strip().lower()
            if host == archive_domain:
                if path == "/":
                    return RedirectResponse("/public/newsletters", status_code=302)
                if not (path in ARCHIVE_HOST_EXACT
                        or path.startswith(ARCHIVE_HOST_ALLOWED)):
                    return JSONResponse({"error": "not found"}, status_code=404)
                resp = await call_next(request)
                for k, v in SEC_HEADERS.items():
                    if k != "X-Frame-Options":
                        resp.headers.setdefault(k, v)
                return resp
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            if (request.method not in ("GET", "HEAD")
                    and not path.startswith(("/webhook/", "/api/v1/"))
                    and path != "/prefs"
                    and _cross_site(request)):
                return JSONResponse({"ok": False, "message": "Cross-site request blocked."},
                                    status_code=403)
            resp = await call_next(request)
        elif not account_exists():
            return RedirectResponse("/setup", status_code=303)
        elif current_user(request) is None:
            return RedirectResponse("/login", status_code=303)
        elif request.method not in ("GET", "HEAD") and _cross_site(request):
            return JSONResponse({"ok": False, "message": "Cross-site request blocked."},
                                status_code=403)
        else:
            resp = await call_next(request)
        for k, v in SEC_HEADERS.items():
            if k == "X-Frame-Options" and path.startswith(FRAMEABLE_PREFIXES):
                continue  # public newsletter archive must embed in Organizr iframes
            resp.headers.setdefault(k, v)
        return resp


# ---------- routes ----------

router = APIRouter()


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    if account_exists():
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "setup.html", {"request": request, "page": "setup", "error": None})


@router.post("/setup")
async def setup_submit(request: Request):
    if account_exists():
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    confirm = str(form.get("confirm", ""))
    error = None
    if not username or len(username) < 3:
        error = "Username must be at least 3 characters."
    elif len(password) < 8:
        error = "Password must be at least 8 characters."
    elif password != confirm:
        error = "Passwords do not match."
    if error:
        return templates.TemplateResponse(request, "setup.html", {"request": request, "page": "setup", "error": error})
    pw_hash, salt = hash_password(password)
    save_auth({"username": username, "pw_hash": pw_hash, "salt": salt,
               "totp_secret": None, "totp_enabled": False, "backup_codes": [],
               "created": time.time()})
    resp = RedirectResponse("/welcome", status_code=303)
    set_session(resp, username)
    return resp


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if not account_exists():
        return RedirectResponse("/setup", status_code=303)
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "page": "login", "error": None, "stage": "password"})


@router.post("/login")
async def login_submit(request: Request):
    ip = request.client.host if request.client else "?"
    if too_many_failures(ip):
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "password",
            "error": "Too many failed attempts — wait 5 minutes."})
    form = await request.form()
    auth = load_auth() or {}
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    if (username != auth.get("username")
            or not verify_password(password, auth.get("pw_hash", ""), auth.get("salt", ""))):
        record_failure(ip)
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "password",
            "error": "Invalid username or password."})
    if auth.get("totp_enabled"):
        resp = RedirectResponse("/login/2fa", status_code=303)
        token = signer().sign(username.encode()).decode()
        resp.set_cookie(PENDING_COOKIE, token, max_age=PENDING_MAX_AGE,
                        httponly=True, samesite="lax")
        return resp
    resp = RedirectResponse("/", status_code=303)
    set_session(resp, username)
    return resp


@router.get("/login/2fa", response_class=HTMLResponse)
def twofa_page(request: Request):
    if not _unsign(request.cookies.get(PENDING_COOKIE), PENDING_MAX_AGE):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "page": "login", "error": None, "stage": "2fa"})


@router.post("/login/2fa")
async def twofa_submit(request: Request):
    ip = request.client.host if request.client else "?"
    username = _unsign(request.cookies.get(PENDING_COOKIE), PENDING_MAX_AGE)
    if not username:
        return RedirectResponse("/login", status_code=303)
    if too_many_failures(ip):
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "2fa",
            "error": "Too many failed attempts — wait 5 minutes."})
    form = await request.form()
    code = str(form.get("code", ""))
    auth = load_auth() or {}
    ok = verify_totp(auth.get("totp_secret") or "", code) or use_backup_code(auth, code)
    if not ok:
        record_failure(ip)
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "2fa",
            "error": "Invalid code."})
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(PENDING_COOKIE)
    set_session(resp, username)
    return resp


@router.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@router.get("/security", response_class=HTMLResponse)
def security_page(request: Request):
    auth = load_auth() or {}
    return templates.TemplateResponse(request, "security.html", {
        "request": request, "page": "security",
        "totp_enabled": auth.get("totp_enabled", False),
        "backup_count": len(auth.get("backup_codes", [])),
        "username": auth.get("username", ""),
        "pending_secret": None, "otpauth": None, "backup_codes": None, "error": None})


@router.post("/security/2fa/start", response_class=HTMLResponse)
def twofa_start(request: Request):
    auth = load_auth() or {}
    secret = new_totp_secret()
    auth["totp_pending_secret"] = secret
    save_auth(auth)
    otpauth = (f"otpauth://totp/MediaMailer:{auth.get('username', 'admin')}"
               f"?secret={secret}&issuer=MediaMailer")
    return templates.TemplateResponse(request, "security.html", {
        "request": request, "page": "security",
        "totp_enabled": False, "backup_count": 0,
        "username": auth.get("username", ""),
        "pending_secret": secret, "otpauth": otpauth,
        "backup_codes": None, "error": None})


@router.post("/security/2fa/confirm", response_class=HTMLResponse)
async def twofa_confirm(request: Request):
    form = await request.form()
    code = str(form.get("code", ""))
    auth = load_auth() or {}
    secret = auth.get("totp_pending_secret")
    if not secret or not verify_totp(secret, code):
        otpauth = (f"otpauth://totp/MediaMailer:{auth.get('username', 'admin')}"
                   f"?secret={secret}&issuer=MediaMailer") if secret else None
        return templates.TemplateResponse(request, "security.html", {
            "request": request, "page": "security",
            "totp_enabled": False, "backup_count": 0,
            "username": auth.get("username", ""),
            "pending_secret": secret, "otpauth": otpauth,
            "backup_codes": None,
            "error": "Code didn't match — scan the QR and try again."})
    codes, hashes = make_backup_codes()
    auth.update(totp_secret=secret, totp_enabled=True,
                backup_codes=hashes, totp_pending_secret=None)
    save_auth(auth)
    return templates.TemplateResponse(request, "security.html", {
        "request": request, "page": "security",
        "totp_enabled": True, "backup_count": len(codes),
        "username": auth.get("username", ""),
        "pending_secret": None, "otpauth": None,
        "backup_codes": codes, "error": None})


@router.post("/security/2fa/disable", response_class=HTMLResponse)
async def twofa_disable(request: Request):
    form = await request.form()
    code = str(form.get("code", ""))
    auth = load_auth() or {}
    ok = verify_totp(auth.get("totp_secret") or "", code) or use_backup_code(auth, code)
    if not ok:
        return templates.TemplateResponse(request, "security.html", {
            "request": request, "page": "security",
            "totp_enabled": True, "backup_count": len(auth.get("backup_codes", [])),
            "username": auth.get("username", ""),
            "pending_secret": None, "otpauth": None, "backup_codes": None,
            "error": "Enter a valid authenticator or backup code to disable 2FA."})
    auth.update(totp_secret=None, totp_enabled=False, backup_codes=[])
    save_auth(auth)
    return RedirectResponse("/security", status_code=303)


@router.post("/security/password", response_class=HTMLResponse)
async def change_password(request: Request):
    form = await request.form()
    auth = load_auth() or {}
    current = str(form.get("current", ""))
    new = str(form.get("new", ""))
    confirm = str(form.get("confirm", ""))
    error = None
    if not verify_password(current, auth.get("pw_hash", ""), auth.get("salt", "")):
        error = "Current password is incorrect."
    elif len(new) < 8:
        error = "New password must be at least 8 characters."
    elif new != confirm:
        error = "New passwords do not match."
    if not error:
        pw_hash, salt = hash_password(new)
        auth.update(pw_hash=pw_hash, salt=salt)
        save_auth(auth)
    return templates.TemplateResponse(request, "security.html", {
        "request": request, "page": "security",
        "totp_enabled": auth.get("totp_enabled", False),
        "backup_count": len(auth.get("backup_codes", [])),
        "username": auth.get("username", ""),
        "pending_secret": None, "otpauth": None, "backup_codes": None,
        "error": error, "pw_changed": error is None})
