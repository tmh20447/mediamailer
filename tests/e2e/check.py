"""MediaMailer end-to-end checks against real test servers (see up.sh).

Runs inside the MediaMailer image on the mm-e2e Docker network:
  python check.py prepare   # set up Jellyfin + write test configs
  python check.py test      # exercise every feature, print PASS/FAIL
Never prints secrets. All mail goes to the Mailpit test server.
"""
import sys
sys.path.insert(0, "/opt/mediamailer")  # the app, inside the MediaMailer image
import hashlib
import hmac
import json
import os
import shutil
import smtplib
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

E2E = "/e2e"
JF = "http://mm-e2e-jellyfin:8096"
MAILPIT = "http://mm-e2e-mailpit:8025"
NTFY = "http://mm-e2e-ntfy"
PLEX_MM = "http://mm-e2e-plex:8484"
JF_MM = "http://mm-e2e-jf:8484"
ADMIN, PW = "e2e-admin", "e2e-password-123"
HOOK_SECRET = "e2e-hook-secret"
HAS_LIVE = os.path.isdir("/live") and os.path.isfile("/live/config.json")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)


def skip(name: str, why: str):
    print(f"SKIP  {name}  ({why})", flush=True)


def py_with_config(config_dir: str, code: str, stdin: str = "") -> str:
    env = dict(os.environ, CONFIG_DIR=config_dir)
    r = subprocess.run([sys.executable, "-c", code], input=stdin, capture_output=True,
                       text=True, env=env, cwd="/opt/mediamailer", timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr[-600:])
    return r.stdout


# ------------------------------------------------------------------ prepare

def wait_http(url: str, secs: int = 180):
    end = time.time() + secs
    while time.time() < end:
        try:
            if httpx.get(url, timeout=5).status_code < 500:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3)
    return False


def _retry(fn, what: str, secs: int = 240):
    """Jellyfin answers 503 while it finishes starting / migrating; keep trying."""
    end = time.time() + secs
    last = None
    while time.time() < end:
        try:
            r = fn()
            if r.status_code < 500:
                return r
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = str(e)
        time.sleep(4)
    raise RuntimeError(f"Jellyfin {what}: {last}")


def setup_jellyfin() -> str:
    assert wait_http(f"{JF}/System/Info/Public", 300), "Jellyfin didn't start"
    c = httpx.Client(base_url=JF, timeout=30)
    info = _retry(lambda: c.get("/System/Info/Public"), "info").json()
    if not info.get("StartupWizardCompleted"):
        _retry(lambda: c.post("/Startup/Configuration", json={"UICulture": "en-US", "MetadataCountryCode": "US",
                                                              "PreferredMetadataLanguage": "en"}), "startup config")
        _retry(lambda: c.get("/Startup/User"), "startup user")
        _retry(lambda: c.post("/Startup/User", json={"Name": "e2e", "Password": "e2e-jellyfin-pw"}), "create user")
        _retry(lambda: c.post("/Startup/RemoteAccess", json={"EnableRemoteAccess": True,
                                                             "EnableAutomaticPortMapping": False}), "remote access")
        _retry(lambda: c.post("/Startup/Complete"), "complete")
    auth = 'MediaBrowser Client="e2e", Device="e2e", DeviceId="mm-e2e", Version="1.0"'
    r = _retry(lambda: c.post("/Users/AuthenticateByName", json={"Username": "e2e", "Pw": "e2e-jellyfin-pw"},
                              headers={"Authorization": auth}), "sign-in")
    r.raise_for_status()
    tok = r.json()["AccessToken"]
    h = {"Authorization": f'{auth}, Token="{tok}"'}
    c.post("/Auth/Keys", params={"app": "MediaMailer"}, headers=h)
    key = next(k["AccessToken"] for k in c.get("/Auth/Keys", headers=h).json()["Items"]
               if k.get("AppName") == "MediaMailer")
    for name, ctype, path in (("Movies", "movies", "/media/movies"), ("Shows", "tvshows", "/media/tv")):
        r = c.post("/Library/VirtualFolders", params={"name": name, "collectionType": ctype,
                                                      "paths": path, "refreshLibrary": "true"},
                   json={"LibraryOptions": {"PathInfos": [{"Path": path}]}}, headers=h)
        print(f"Jellyfin library {name}: HTTP {r.status_code}")
    end = time.time() + 300
    items, last_refresh = [], 0.0
    while time.time() < end:
        if time.time() - last_refresh > 45:
            c.post("/Library/Refresh", headers=h)
            last_refresh = time.time()
        items = c.get("/Items", params={"Recursive": "true", "IncludeItemTypes": "Movie,Episode"},
                      headers=h).json().get("Items", [])
        if len(items) >= 2:
            break
        time.sleep(5)
    if len(items) < 2:
        folders = c.get("/Library/VirtualFolders", headers=h).json()
        print("Jellyfin libraries:", [(f.get("Name"), f.get("Locations")) for f in folders])
    print(f"Jellyfin ready with {len(items)} items")
    return key


BASE_CFG = """
import json, sys
from app import config
cfg = config.load()
extra = json.loads(sys.stdin.read() or "{}")
for k, v in extra.items():
    if isinstance(v, dict) and isinstance(cfg.get(k), dict):
        cfg[k].update(v)
    else:
        cfg[k] = v
config.save(cfg)
print("saved")
"""


def common_cfg() -> dict:
    return {
        "smtp": {"host": "mm-e2e-mailpit", "port": 1025, "username": "", "password": "",
                 "use_tls": False, "use_ssl": False, "from_name": "MediaMailer E2E",
                 "from_email": "mediamailer@e2e.test"},
        "admin": {"admin_emails": ["admin@e2e.test"]},
        "requests": {"enabled": True,
                     "notify_on": ["MEDIA_PENDING", "MEDIA_APPROVED", "MEDIA_AUTO_APPROVED",
                                   "MEDIA_AVAILABLE", "MEDIA_DECLINED", "MEDIA_FAILED"]},
        "push": {"enabled": True, "admin_urls": "ntfy://mm-e2e-ntfy/e2e-admin"},
        "mqtt": {"enabled": True, "host": "mm-e2e-mqtt", "port": 1883, "topic": "mme2e", "discovery": True},
        "webhooks_out": {"urls": "http://mm-e2e-runner:9000/hook", "secret": HOOK_SECRET},
        "bounces": {"imap_enabled": True, "imap_host": "mm-e2e-greenmail", "imap_port": 3993,
                    "imap_user": "postmaster@e2e.test", "imap_password": "x",
                    "imap_verify_tls": False},
        "wizarr": {"send_welcome": True},
        "follows": {"enabled": True, "auto_follow_requests": True},
        "welcome": {"enabled": True},
        "server_name": "E2E Server",
    }


def prepare():
    key = setup_jellyfin()
    jf = common_cfg()
    jf["media_server"] = {"type": "jellyfin", "url": JF, "api_key": key}
    print(py_with_config(f"{E2E}/jf", BASE_CFG, json.dumps(jf)).strip(), "jellyfin instance")

    plex = common_cfg()
    if HAS_LIVE:
        live = json.loads(py_with_config("/live", """
import json
from app import config
c = config.load()
print(json.dumps({k: c[k] for k in ("plex", "tautulli", "overseerr", "arr", "email_theme", "digests",
                                    "server_name", "status_monitor", "cloudinary") if k in c}))
"""))
        for d in live.get("digests", []):
            d["enabled"] = False            # only sent when the test says so
            d["recipients_mode"] = "custom"  # never email real people, even via Mailpit
            d["custom_recipients"] = ["digest1@e2e.test", "digest2@e2e.test"]
        # Test webhooks come from inside the private test network; don't need your real secret
        live["overseerr"] = dict(live.get("overseerr") or {}, webhook_secret="")
        live["status_monitor"] = dict(live.get("status_monitor") or {}, enabled=False, notify_users=False)
        plex.update({k: v for k, v in live.items() if k != "server_name"})
        if os.path.isdir("/live/images"):
            shutil.copytree("/live/images", f"{E2E}/plex/images", dirs_exist_ok=True)
        print("copied live Tautulli/Seerr/arr settings (read-only use)")
    print(py_with_config(f"{E2E}/plex", BASE_CFG, json.dumps(plex)).strip(), "plex instance")


# ------------------------------------------------------------------ helpers

hooks: list[tuple[dict, str, bytes]] = []


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        hooks.append((dict(self.headers), self.path, body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def mailpit_messages():
    return httpx.get(f"{MAILPIT}/api/v1/messages", params={"limit": 500}, timeout=10).json().get("messages", [])


def mails_to(addr: str):
    return [m for m in mailpit_messages() if any(t.get("Address") == addr for t in m.get("To") or [])]


def mail_text(msg_id: str) -> str:
    m = httpx.get(f"{MAILPIT}/api/v1/message/{msg_id}", timeout=10).json()
    return (m.get("HTML") or "") + (m.get("Text") or "")


def wait_for(fn, secs=20, step=1.0):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


def login(base: str) -> httpx.Client:
    c = httpx.Client(base_url=base, timeout=60, follow_redirects=False)
    c.post("/setup", data={"username": ADMIN, "password": PW, "password2": PW, "confirm": PW})
    c.post("/login", data={"username": ADMIN, "password": PW})
    return c


def seerr_payload(ntype, title, email, username, mtype="movie", tmdb=None):
    return {"notification_type": ntype, "subject": title, "message": "", "image": "",
            "media": {"media_type": mtype, "tmdbId": tmdb},
            "request": {"requestedBy_email": email, "requestedBy_username": username}}


def set_cfg(config_dir: str, patch: dict):
    py_with_config(config_dir, BASE_CFG, json.dumps(patch))


# ------------------------------------------------------------------ tests

def test_common(base: str, label: str, cfgdir: str) -> httpx.Client:
    h = httpx.get(f"{base}/health", timeout=10).json()
    check(f"[{label}] health", h.get("status") == "ok", f"version {h.get('version')}")
    c = login(base)
    r = c.get("/")
    check(f"[{label}] admin login", r.status_code == 200, f"status {r.status_code}")
    bad = []
    for p in ["/", "/settings", "/emails", "/digests", "/users", "/follows", "/stats", "/archive",
              "/logs", "/server", "/security", "/welcome"]:
        s = c.get(p).status_code
        if s != 200:
            bad.append(f"{p}={s}")
    check(f"[{label}] every page loads", not bad, ", ".join(bad))
    for panel in ["activity", "libraries", "recent", "requests", "upcoming", "downloads", "storage", "users"]:
        d = c.get(f"/api/server/{panel}").json()
        check(f"[{label}] server panel {panel}", d.get("ok") is not False, d.get("message", "") or
              ("configured" if d.get("configured") else "not configured"))
    from app import emailmeta
    failed = [e["id"] for e in emailmeta.CATALOG
              if c.get(f"/emails/view/{e['id']}").status_code != 200
              or "Preview failed" in c.get(f"/emails/view/{e['id']}").text]
    check(f"[{label}] every email preview renders", not failed, ", ".join(failed))
    return c


def test_plex(c: httpx.Client):
    L, D = "plex", f"{E2E}/plex"
    # SMTP
    fd = {"to": "smtp-test@e2e.test"}
    d = c.post("/action/test-email", data=fd).json()
    check("[plex] test email over real SMTP", d.get("ok") is not False and wait_for(lambda: mails_to("smtp-test@e2e.test")), d.get("message", ""))

    if HAS_LIVE:
        users = c.get("/users").text.count('name="username"')
        check("[plex] users from your real Tautulli/Seerr", users > 0, f"{users} users")
        dig = c.get("/digests").text
        import re
        ids = re.findall(r"/action/run-digest/([\w-]+)", c.get("/").text)
        if ids:
            r = c.post(f"/action/run-digest/{ids[0]}", timeout=300).json()
            got = wait_for(lambda: mails_to("digest1@e2e.test"), 60)
            check("[plex] digest built from real Tautulli and sent", bool(got), r.get("message", ""))
            if got:
                body = mail_text(got[-1]["ID"])
                check("[plex] digest has real titles", len(body) > 3000, f"{len(body)} bytes")
            rss = httpx.get(f"{PLEX_MM}/public/newsletters.rss", timeout=10)
            check("[plex] RSS has the archived digest", rss.status_code == 200 and "<item>" in rss.text)
        else:
            skip("[plex] digest", "no digest configured in your live config")
        cal = c.post("/action/send-calendar").json()
        check("[plex] release calendar from real Sonarr/Radarr", cal.get("ok") is not False, cal.get("message", ""))
        wr = c.post("/action/run-report").json()
        check("[plex] weekly report", wr.get("ok") is not False and wait_for(lambda: mails_to("admin@e2e.test"), 30),
              wr.get("message", ""))
        # personal digest
        if ids:
            set_cfg(D, {"digests": [dict(json.loads(py_with_config(D, "from app import config;import json;print(json.dumps(config.load()['digests'][0]))")),
                                    personalize=True, recipients_mode="custom", custom_recipients=["digest3@e2e.test"])]})
            r = c.post(f"/action/run-digest/{ids[0]}", timeout=300).json()
            check("[plex] personal digest runs", bool(wait_for(lambda: mails_to("digest3@e2e.test"), 60)), r.get("message", ""))
    else:
        skip("[plex] real Tautulli/Seerr/arr checks", "LIVE_CONFIG not given")

    # Seerr webhook → request email + auto-follow
    r = c.post("/webhook/overseerr", json=seerr_payload("MEDIA_AVAILABLE", "Slow Horses (2022)",
                                                         "requester@e2e.test", "e2e-requester", "tv"))
    check("[plex] Seerr webhook → request email", r.status_code == 200 and bool(wait_for(lambda: mails_to("requester@e2e.test"))),
          json.dumps(r.json())[:120])
    check("[plex] requesting a show follows it", "Slow Horses" in c.get("/follows").text)

    # bounce: Mailpit rejects bounce@ with a real 550
    for _ in range(2):
        c.post("/webhook/overseerr", json=seerr_payload("MEDIA_APPROVED", "Dune", "bounce@e2e.test", "e2e-bouncer"))
    tok = c.post("/settings/api-token", json={"name": "e2e"}).json().get("token", "")
    api = httpx.Client(base_url=PLEX_MM, headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    em = api.get("/api/v1/emails", params={"limit": 20}).json()
    statuses = [e["status"] for e in em if e["to"] == "bounce@e2e.test"]
    check("[plex] real 550 marks the address bounced", "bounced" in statuses, ",".join(statuses))
    check("[plex] bounced address is skipped next time", "skipped" in statuses, ",".join(statuses))
    check("[plex] bounced address shown on Overview", "bounced" in c.get("/").text)

    # API
    check("[plex] API rejects missing token", httpx.get(f"{PLEX_MM}/api/v1/status", timeout=10).status_code == 401)
    st = api.get("/api/v1/status").json()
    check("[plex] API status", "next_send" in st and st.get("bounced", 0) >= 1, f"bounced={st.get('bounced')}")
    check("[plex] API runs a job", api.post("/api/v1/run/health").json().get("ok") is True)

    # push: a push-only user + admin push
    c.post("/users/save", data={"username": "e2e-push", "email": "push@e2e.test", "notify_via": "push",
                                "push_url": "ntfy://mm-e2e-ntfy/e2e-user"})
    c.post("/webhook/overseerr", json=seerr_payload("MEDIA_AVAILABLE", "Paddington in Peru", "push@e2e.test", "e2e-push"))
    got = wait_for(lambda: httpx.get(f"{NTFY}/e2e-user/json", params={"poll": 1}, timeout=10).text.strip())
    check("[plex] push-only user gets a real ntfy push", "Paddington" in (got or ""))
    check("[plex] push-only user gets no email", not mails_to("push@e2e.test"))
    d = c.post("/api/test-push", json={"urls": ""}).json()
    got = wait_for(lambda: httpx.get(f"{NTFY}/e2e-admin/json", params={"poll": 1}, timeout=10).text.strip())
    check("[plex] admin push to ntfy", d.get("ok") and "MediaMailer test" in (got or ""), d.get("message", ""))

    # outgoing webhooks (signed)
    hooks.clear()
    c.post("/api/test-webhook-out")
    ok = wait_for(lambda: hooks, 10)
    good_sig = bool(ok) and hooks[-1][0].get("X-Mediamailer-Signature", hooks[-1][0].get("X-MediaMailer-Signature")) == \
        "sha256=" + hmac.new(HOOK_SECRET.encode(), hooks[-1][2], hashlib.sha256).hexdigest()
    check("[plex] outgoing webhook delivered with valid signature", good_sig)
    hooks.clear()
    c.post("/action/test-email", data={"to": "hook@e2e.test"})
    check("[plex] email.sent event fires", bool(wait_for(lambda: [h for h in hooks if b"email.sent" in h[2]], 10)))

    # MQTT / Home Assistant discovery
    d = c.post("/api/test-mqtt").json()
    import paho.mqtt.subscribe as sub
    try:
        msgs = sub.simple(["mme2e/state", "homeassistant/sensor/mediamailer/+/config"], hostname="mm-e2e-mqtt",
                          msg_count=7, retained=True)
        topics = {m.topic for m in msgs}
        state = next((json.loads(m.payload) for m in msgs if m.topic == "mme2e/state"), {})
        check("[plex] MQTT state + Home Assistant discovery on a real broker",
              d.get("ok") and "mme2e/state" in topics and len(topics) == 7 and "held" in state, f"{len(topics)} topics")
    except Exception as e:  # noqa: BLE001
        check("[plex] MQTT", False, str(e))

    # Wizarr webhook → welcome email once
    p = {"event": "user_joined", "data": {"username": "e2e-newbie", "email": "newbie@e2e.test"}}
    r1 = c.post("/webhook/wizarr", json=p).json()
    r2 = c.post("/webhook/wizarr", json=p).json()
    check("[plex] Wizarr join → welcome email, no duplicate",
          r1.get("welcomed") is True and r2.get("welcomed") is False and len(wait_for(lambda: mails_to("newbie@e2e.test"))) == 1,
          f"{r1} / {r2}")

    # batching: two updates → one combined email
    set_cfg(D, {"delivery": {"batch_minutes": 30, "quiet_enabled": False}})
    for t in ("Batch One", "Batch Two"):
        c.post("/webhook/overseerr", json=seerr_payload("MEDIA_APPROVED", t, "batch@e2e.test", "e2e-batch"))
    held = api.get("/api/v1/status").json().get("held")
    api.post("/api/v1/run/flush")
    got = wait_for(lambda: mails_to("batch@e2e.test"))
    check("[plex] updates held then combined into one email", held == 2 and len(got) == 1 and "2 updates" in got[0]["Subject"],
          f"held={held}, emails={len(got)}")
    set_cfg(D, {"delivery": {"batch_minutes": 0}})

    # IMAP bounce report via a real mail server
    dsn = ("From: MAILER-DAEMON@e2e.test\r\nTo: postmaster@e2e.test\r\n"
           "Subject: Undelivered Mail Returned to Sender\r\nMIME-Version: 1.0\r\n"
           'Content-Type: multipart/report; report-type=delivery-status; boundary="B"\r\n\r\n'
           "--B\r\nContent-Type: text/plain\r\n\r\nSorry.\r\n"
           "--B\r\nContent-Type: message/delivery-status\r\n\r\n"
           "Reporting-MTA: dns; mx.e2e.test\r\n\r\nFinal-Recipient: rfc822; gone@e2e.test\r\n"
           "Action: failed\r\nStatus: 5.1.1\r\n--B--\r\n")
    try:
        with smtplib.SMTP("mm-e2e-greenmail", 3025, timeout=20) as s:
            s.sendmail("MAILER-DAEMON@e2e.test", ["postmaster@e2e.test"], dsn)
        r = wait_for(lambda: (lambda x: x if (x.get("result") or {}).get("marked", 0) >= 1 else None)(
            api.post("/api/v1/run/bounces").json()), secs=20, step=2)
        why = "" if r else py_with_config(D, "from app import db\nprint([l for l in db.recent_logs(30) if 'ounce' in str(l)][:2])").strip()
        check("[plex] bounce report read over IMAPS", bool(r), json.dumps(r)[:120] if r else why[:300])
    except Exception as e:  # noqa: BLE001
        check("[plex] bounce report over IMAPS", False, str(e))

    # translations, light preview, branding, roles
    set_cfg(D, {"language": "de"})
    check("[plex] German email texts", "Jetzt verfügbar" in c.get("/emails/view/request_MEDIA_AVAILABLE").text)
    set_cfg(D, {"language": "en"})
    r = c.post("/emails/preview/request_MEDIA_AVAILABLE", json={"preview_mode": "light"})
    check("[plex] light-theme preview", r.status_code == 200 and "#111827" in r.text)
    png = open("/opt/mediamailer/app/static/icon.png", "rb").read()
    c.post("/images/upload", data={"use_as": "app", "back": "/settings"}, files={"file": ("e2e-logo.png", png, "image/png")})
    check("[plex] uploaded logo shows in the app", '/media/e2e-logo.png' in c.get("/").text)
    c.post("/security/accounts/add", data={"username": "e2e-viewer", "password": "viewer-pass-123", "role": "viewer"})
    v = httpx.Client(base_url=PLEX_MM, timeout=30)
    v.post("/login", data={"username": "e2e-viewer", "password": "viewer-pass-123"})
    check("[plex] viewer can look but not change", v.get("/settings").status_code == 200
          and v.post("/settings/save", data={}).status_code == 403)
    rss = httpx.get(f"{PLEX_MM}/public/newsletters.rss", timeout=10)
    check("[plex] RSS feed", rss.status_code == 200 and rss.text.startswith("<?xml"))


def test_jellyfin(c: httpx.Client):
    d = c.post("/api/test/jellyfin", json={}).json()
    check("[jellyfin] connection test", d.get("ok") is True, d.get("message", ""))
    recent = c.get("/api/server/recent").json()
    titles = [i["title"] for i in recent.get("items", [])]
    check("[jellyfin] recently added", any("Big Test" in t for t in titles) and any("Zebrafinch Mailtest" in t for t in titles), ", ".join(titles))
    thumb = next((i.get("thumb") for i in recent.get("items", []) if i.get("thumb")), "")
    check("[jellyfin] poster proxy", bool(thumb) and c.get("/server/img", params={"thumb": thumb}).status_code == 200)
    users = c.get("/users").text
    libs = c.get("/api/server/libraries").json()
    check("[jellyfin] library counts", libs.get("configured") is True and
          any(l["name"] == "Movies" and l["count"] >= 1 for l in libs.get("libs", [])), json.dumps(libs)[:150])
    ul = c.get("/api/server/users").json()
    check("[jellyfin] users panel", ul.get("configured") is True and any(u["user"] == "e2e" for u in ul.get("users", [])))
    check("[jellyfin] Jellyfin users listed", "e2e" in users)
    act = c.get("/api/server/activity").json()
    check("[jellyfin] now playing panel", act.get("configured") is True and "sessions" in act)
    tok = c.post("/settings/api-token", json={"name": "e2e"}).json().get("token", "")
    api = httpx.Client(base_url=JF_MM, headers={"Authorization": f"Bearer {tok}"}, timeout=60)
    set_cfg(f"{E2E}/jf", {"digests": [dict(json.loads(py_with_config(f"{E2E}/jf", "from app import config;import json;print(json.dumps(config.load()['digests'][0]))")),
                                       recipients_mode="custom", custom_recipients=["jf-digest@e2e.test"], include_posters=False)]})
    r = api.post("/api/v1/run/digest:default").json()
    got = wait_for(lambda: mails_to("jf-digest@e2e.test"), 30)
    check("[jellyfin] digest from Jellyfin", bool(got) and "Big Test" in mail_text(got[-1]["ID"]), json.dumps(r)[:150])
    c.post("/users/save", data={"username": "e2e", "email": "jf-follower@e2e.test", "notify_via": "email"})
    py_with_config(f"{E2E}/jf", "from app import db; db.follow_add('e2e', 'Zebrafinch Mailtest')")
    api.post("/api/v1/run/follows")
    got = wait_for(lambda: mails_to("jf-follower@e2e.test"), 30)
    check("[jellyfin] new-episode email for a followed show", bool(got) and "Zebrafinch Mailtest" in got[-1]["Subject"],
          got[-1]["Subject"] if got else "none")


def main():
    if sys.argv[1:] == ["prepare"]:
        prepare()
        return
    srv = HTTPServer(("0.0.0.0", 9000), Hook)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for base, label, d, fn in ((PLEX_MM, "plex", f"{E2E}/plex", test_plex), (JF_MM, "jellyfin", f"{E2E}/jf", test_jellyfin)):
        try:
            c = test_common(base, label, d)
            fn(c)
        except Exception as e:  # noqa: BLE001
            import traceback
            check(f"[{label}] run", False, f"{type(e).__name__}: {e}")
            traceback.print_exc()
    passed = sum(1 for r in results if r[1])
    print(f"\n{passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
