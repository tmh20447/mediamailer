"""Single-admin authentication with optional TOTP 2FA.

Storage: /config/auth.json  (password hash, TOTP secret, backup-code hashes)
Sessions: signed cookie via itsdangerous, secret persisted in /config/.secret
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import re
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

from . import changelog
from . import config as appconfig
from .names import install as install_names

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
install_names(templates)


# ---------- storage ----------

def signer(purpose: str | None = None) -> TimestampSigner:
    # Session and prefs tokens keep the default salt so existing sign-ins and
    # emailed prefs links stay valid. Other token types get their own salt, so
    # one can never be replayed as another (e.g. a pending-2FA token as a session).
    if purpose:
        return TimestampSigner(appconfig.get_secret(), salt=f"mediamailer-{purpose}")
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


ROLES = ("admin", "viewer")


def role_of(username: str | None, auth: dict | None = None) -> str | None:
    """owner (the account made at setup) | admin | viewer | None (no such account)."""
    if not username:
        return None
    auth = auth if auth is not None else (load_auth() or {})
    if username == auth.get("username"):
        return "owner"
    for acc in auth.get("accounts") or []:
        if acc.get("username") == username:
            return acc.get("role") if acc.get("role") in ROLES else "viewer"
    return None


def _account(auth: dict, username: str) -> dict | None:
    if username == auth.get("username"):
        return auth
    return next((a for a in auth.get("accounts") or [] if a.get("username") == username), None)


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
    if len(_failed) > 1000:  # forget addresses that stopped trying
        for k in [k for k, v in _failed.items() if not v or now - v[-1] >= 300]:
            _failed.pop(k, None)
    attempts = [t for t in _failed.get(ip, []) if now - t < 300]
    _failed[ip] = attempts
    return len(attempts) >= 5


def record_failure(ip: str) -> None:
    _failed.setdefault(ip, []).append(time.time())


# ---------- session helpers ----------

def _unsign(value: str | None, max_age: int, purpose: str | None = None) -> str | None:
    if not value:
        return None
    try:
        return signer(purpose).unsign(value, max_age=max_age).decode()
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



# --- Single sign-on through a reverse proxy (Authentik, Authelia, oauth2-proxy...) ---
# The name is trusted only when ALL hold: the request comes from the proxy's
# address, carries the shared secret the proxy adds, and has the user header.
# Exactly one name may sign in this way: the admin set for this site, who gets
# the owner account. Everyone else the SSO lets through is refused.
SSO_HEADERS = [("X-authentik-username", "Authentik"), ("Remote-User", "Authelia"),
               ("X-Forwarded-User", "oauth2-proxy"), ("X-Auth-Request-User", "oauth2-proxy with nginx")]


def sso_settings(auth: dict | None = None) -> dict:
    """{admin, header} plus which of them the container's variables decide."""
    a = auth if auth is not None else (load_auth() or {})
    env_admin, env_header = os.environ.get("MM_SSO_ADMIN", "").strip(), os.environ.get("MM_SSO_HEADER", "").strip()
    return {"admin": env_admin or a.get("sso_admin") or a.get("username") or "",
            "header": env_header or a.get("sso_header") or SSO_HEADERS[0][0],
            "env_admin": bool(env_admin), "env_header": bool(env_header)}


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

def via_proxy(request: Request) -> bool:
    """True when the request reached us through a trusted reverse proxy."""
    try:
        host = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    return any(host in n for n in _TRUSTED_NETS)


def client_ip(request: Request) -> str:
    """The real client address. Behind a trusted proxy: Cloudflare's
    CF-Connecting-IP if present (a Cloudflare tunnel in front of the proxy
    would otherwise make every visitor look local), else the nearest
    X-Forwarded-For hop that isn't itself a trusted proxy. Otherwise the peer."""
    host = request.client.host if request.client else "?"
    if not via_proxy(request):
        return host
    cf = request.headers.get("cf-connecting-ip", "").strip()
    try:
        return str(ipaddress.ip_address(cf))
    except ValueError:
        pass
    for hop in reversed(request.headers.get("x-forwarded-for", "").split(",")):
        try:
            ip = ipaddress.ip_address(hop.strip())
        except ValueError:
            continue
        if not any(ip in n for n in _TRUSTED_NETS):
            return str(ip)
    return host


def _from_proxy(request: Request) -> dict:
    """What this request says about single sign-on, and whether to believe it."""
    secret, host = _proxy_secret(), request.client.host if request.client else ""
    try:
        trusted = any(ipaddress.ip_address(host) in n for n in _TRUSTED_NETS)
    except ValueError:
        trusted = False
    # X-PlexMailer-Proxy is still accepted from older proxy configs
    sent = request.headers.get("x-mediamailer-proxy") or request.headers.get("x-plexmailer-proxy", "")
    return {"secret": bool(secret), "ip": host, "trusted": trusted,
            "header": bool(secret) and hmac.compare_digest(sent.encode(), secret.encode())}


def sso_name(request: Request) -> str:
    """The verified name from the SSO, whether or not it's allowed in here."""
    p = _from_proxy(request)
    if not (p["header"] and p["trusted"]):
        return ""
    return request.headers.get(sso_settings()["header"], "").strip()


def sso_status(request: Request) -> dict:
    """What the Help and Account pages show while someone is setting this up."""
    st = sso_settings()
    return {**_from_proxy(request), "admin": st["admin"], "name_header": st["header"],
            "user": request.headers.get(st["header"], "").strip(), "active": bool(_sso_user(request))}


def _sso_user(request: Request) -> str | None:
    name = sso_name(request)
    if not name:
        return None
    a = load_auth() or {}
    admin = sso_settings(a)["admin"]
    if admin and hmac.compare_digest(name.encode(), admin.encode()):
        return a.get("username") or None
    return None


_SEP = "|"


def _pw_mark(auth: dict, username: str) -> str:
    """Short fingerprint of the account's password hash: a session only lasts
    as long as the password it was signed in with."""
    acc = _account(auth, username) or {}
    key = appconfig.get_secret()
    key = key if isinstance(key, bytes) else str(key).encode()
    return hmac.new(key, (acc.get("pw_hash") or "").encode(),
                    hashlib.sha256).hexdigest()[:16]


def current_user(request: Request) -> str | None:
    _sso = _sso_user(request)
    if _sso:
        return _sso
    value = _unsign(request.cookies.get(SESSION_COOKIE), SESSION_MAX_AGE)
    if not value:
        return None
    auth = load_auth() or {}
    user, sep, mark = value.rpartition(_SEP)
    if not (sep and re.fullmatch(r"[0-9a-f]{16}", mark)):
        user, mark = value, ""
    elif not hmac.compare_digest(mark, _pw_mark(auth, user)):
        return None     # the password changed since this session signed in
    # Cookies from before 1.10.2 have no mark; they still work until they expire (7 days).
    return user if role_of(user, auth) else None


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    return via_proxy(request) and request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def set_session(response, username: str, request: Request | None = None) -> None:
    value = username + _SEP + _pw_mark(load_auth() or {}, username)
    token = signer().sign(value.encode()).decode()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE, httponly=True,
                        samesite="lax", secure=bool(request and is_https(request)))


# ---------- middleware ----------

PUBLIC_PATHS = {"/health", "/metrics", "/login", "/login/2fa", "/setup", "/logout", "/prefs"}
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


VIEWER_ALLOWED_POSTS = {"/api/whats-new/seen", "/security/password", "/logout"}
# Backups hold every account's password hash, and a restore can replace the owner.
OWNER_ONLY_PREFIXES = ("/security/2fa/", "/security/sso", "/backup/")
SENSITIVE_GETS = ("/backup/export",)


def _role_denied(request: Request, path: str) -> str | None:
    role = role_of(current_user(request))
    if role == "owner":
        return None
    if path.startswith(OWNER_ONLY_PREFIXES):
        return "Only the owner account can change two-factor and single sign-on settings."
    if role == "viewer":
        if path.startswith(SENSITIVE_GETS):
            return "Read-only account."
        if request.method not in ("GET", "HEAD") and path not in VIEWER_ALLOWED_POSTS:
            return "Read-only account: ask an admin to make this change."
    return None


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
        elif (denied := _role_denied(request, path)):
            return JSONResponse({"ok": False, "message": denied}, status_code=403)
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
    changelog.mark_seen(username)      # a new install has nothing to catch up on
    resp = RedirectResponse("/welcome", status_code=303)
    set_session(resp, username, request)
    return resp


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if not account_exists():
        return RedirectResponse("/setup", status_code=303)
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {
        "request": request, "page": "login", "error": None, "stage": "password", "sso_refused": sso_name(request)})


@router.post("/login")
async def login_submit(request: Request):
    ip = client_ip(request)
    if too_many_failures(ip):
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "password",
            "error": "Too many failed attempts — wait 5 minutes."})
    form = await request.form()
    auth = load_auth() or {}
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    acc = _account(auth, username) if username else None
    if (not acc or not acc.get("pw_hash")
            or not verify_password(password, acc.get("pw_hash", ""), acc.get("salt", ""))):
        record_failure(ip)
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "page": "login", "stage": "password",
            "error": "Invalid username or password."})
    if acc is auth and auth.get("totp_enabled"):
        resp = RedirectResponse("/login/2fa", status_code=303)
        token = signer("2fa-pending").sign(username.encode()).decode()
        resp.set_cookie(PENDING_COOKIE, token, max_age=PENDING_MAX_AGE,
                        httponly=True, samesite="lax", secure=is_https(request))
        return resp
    resp = RedirectResponse("/", status_code=303)
    set_session(resp, username, request)
    return resp


@router.get("/login/2fa", response_class=HTMLResponse)
def twofa_page(request: Request):
    if not _unsign(request.cookies.get(PENDING_COOKIE), PENDING_MAX_AGE, "2fa-pending"):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "page": "login", "error": None, "stage": "2fa"})


@router.post("/login/2fa")
async def twofa_submit(request: Request):
    ip = client_ip(request)
    username = _unsign(request.cookies.get(PENDING_COOKIE), PENDING_MAX_AGE, "2fa-pending")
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
    set_session(resp, username, request)
    return resp


@router.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


def _security_ctx(request: Request, auth: dict, **extra) -> dict:
    me = current_user(request) or auth.get("username", "")
    role = role_of(me, auth)
    return {"request": request, "page": "security",
            "totp_enabled": auth.get("totp_enabled", False),
            "backup_count": len(auth.get("backup_codes", [])),
            "username": me, "role": role, "current_user": me,
            "owner": auth.get("username", ""),
            "accounts": auth.get("accounts") or [] if role in ("owner", "admin") else [],
            "pending_secret": None, "otpauth": None, "backup_codes": None, "error": None,
            "sso": sso_status(request), "sso_set": sso_settings(auth), "sso_headers": SSO_HEADERS,
            **extra}


@router.get("/security", response_class=HTMLResponse)
def security_page(request: Request):
    return templates.TemplateResponse(request, "security.html", _security_ctx(request, load_auth() or {}))


@router.post("/security/sso", response_class=HTMLResponse)
async def sso_save(request: Request):
    form = await request.form()
    auth = load_auth() or {}
    if role_of(current_user(request), auth) != "owner":
        return JSONResponse({"ok": False, "message": "Not allowed."}, status_code=403)
    admin, header = str(form.get("sso_admin", "")).strip(), str(form.get("sso_header", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header):
        return templates.TemplateResponse(request, "security.html", _security_ctx(
            request, auth, sso_error="A header name can only have letters, numbers and dashes."))
    auth.update(sso_admin=admin, sso_header=header)
    save_auth(auth)
    return templates.TemplateResponse(request, "security.html", _security_ctx(request, auth, sso_saved=True))


@router.post("/security/accounts/add", response_class=HTMLResponse)
async def account_add(request: Request):
    form = await request.form()
    auth = load_auth() or {}
    if role_of(current_user(request), auth) not in ("owner", "admin"):
        return JSONResponse({"ok": False, "message": "Not allowed."}, status_code=403)
    uname = str(form.get("username", "")).strip()
    pw = str(form.get("password", ""))
    role = str(form.get("role", "viewer"))
    error = None
    if not uname or not re.fullmatch(r"[A-Za-z0-9._@-]{2,64}", uname):
        error = "Usernames are 2–64 letters, numbers or . _ @ -"
    elif role_of(uname, auth):
        error = "That username already exists."
    elif len(pw) < 10:
        error = "Passwords for new accounts must be at least 10 characters."
    elif role not in ROLES:
        error = "Pick a role."
    if not error:
        pw_hash, salt = hash_password(pw)
        auth.setdefault("accounts", []).append({"username": uname, "pw_hash": pw_hash, "salt": salt,
                                                "role": role, "created": int(time.time())})
        save_auth(auth)
        changelog.mark_seen(uname)
    return templates.TemplateResponse(request, "security.html", _security_ctx(
        request, auth, error=error, flash=None if error else f"Added {uname} ({role})."))


@router.post("/security/accounts/remove")
async def account_remove(request: Request):
    form = await request.form()
    auth = load_auth() or {}
    if role_of(current_user(request), auth) not in ("owner", "admin"):
        return JSONResponse({"ok": False, "message": "Not allowed."}, status_code=403)
    uname = str(form.get("username", ""))
    auth["accounts"] = [a for a in auth.get("accounts") or [] if a.get("username") != uname]
    save_auth(auth)
    return RedirectResponse("/security", status_code=303)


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
    current_user_name = current_user(request) or ""
    acc = _account(auth, current_user_name) or {}
    current = str(form.get("current", ""))
    new = str(form.get("new", ""))
    confirm = str(form.get("confirm", ""))
    error = None
    if not verify_password(current, acc.get("pw_hash", ""), acc.get("salt", "")):
        error = "Current password is incorrect."
    elif len(new) < 8:
        error = "New password must be at least 8 characters."
    elif new != confirm:
        error = "New passwords do not match."
    if not error:
        pw_hash, salt = hash_password(new)
        acc.update(pw_hash=pw_hash, salt=salt)
        save_auth(auth)
    resp = templates.TemplateResponse(request, "security.html", _security_ctx(
        request, auth, error=error, pw_changed=error is None))
    if not error and request.cookies.get(SESSION_COOKIE):
        # Other devices signed in with the old password are now signed out; keep this one.
        set_session(resp, current_user_name, request)
    return resp
