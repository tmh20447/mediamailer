"""Sign-in and webhook hardening: tokens can't be swapped, proxies don't open webhooks."""
import ipaddress
import os

import pytest
from fastapi.testclient import TestClient

from app import auth, main


@pytest.fixture
def site(monkeypatch):
    if os.path.exists(auth.AUTH_PATH):
        os.remove(auth.AUTH_PATH)
    monkeypatch.setattr(auth, "_TRUSTED_NETS", [ipaddress.ip_network("10.0.0.0/8")])
    monkeypatch.setattr(auth, "_failed", {})
    owner, osalt = auth.hash_password("owner-password")
    pw, salt = auth.hash_password("helper-password")
    auth.save_auth({"username": "tyler", "pw_hash": owner, "salt": osalt,
                    "totp_enabled": True, "totp_secret": auth.new_totp_secret(),
                    "accounts": [{"username": "helper", "pw_hash": pw, "salt": salt, "role": "admin"}]})
    yield
    os.remove(auth.AUTH_PATH)


def test_pending_2fa_token_is_not_a_session(site):
    c = TestClient(main.app, follow_redirects=False)
    r = c.post("/login", data={"username": "tyler", "password": "owner-password"})
    assert r.headers["location"] == "/login/2fa"
    pending = r.cookies.get(auth.PENDING_COOKIE)
    assert pending
    c2 = TestClient(main.app, follow_redirects=False, cookies={auth.SESSION_COOKIE: pending})
    assert c2.get("/security").headers.get("location") == "/login"
    # ...but it still opens the code page
    c3 = TestClient(main.app, follow_redirects=False, cookies={auth.PENDING_COOKIE: pending})
    assert c3.get("/login/2fa").status_code == 200


def test_backups_are_owner_only(site):
    c = TestClient(main.app, follow_redirects=False)
    r = c.post("/login", data={"username": "helper", "password": "helper-password"})
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert c.get("/backup/export").status_code in (303, 403)


def test_lockout_is_per_client_behind_the_proxy(site):
    bad = TestClient(main.app, client=("10.0.0.2", 1), follow_redirects=False)
    for _ in range(6):
        bad.post("/login", data={"username": "helper", "password": "nope"},
                 headers={"X-Forwarded-For": "8.8.8.8"})
    good = TestClient(main.app, client=("10.0.0.2", 1), follow_redirects=False)
    r = good.post("/login", data={"username": "helper", "password": "helper-password"},
                  headers={"X-Forwarded-For": "1.1.1.1"})
    assert r.status_code == 303


def test_webhook_through_proxy_needs_a_secret(site):
    body = {"notification_type": "TEST_NOTIFICATION"}
    proxied = TestClient(main.app, client=("10.0.0.2", 1))
    r = proxied.post("/webhook/overseerr", json=body, headers={"X-Forwarded-For": "8.8.8.8"})
    assert r.status_code == 401
    # a LAN client behind the same proxy is still local
    r = proxied.post("/webhook/overseerr", json=body, headers={"X-Forwarded-For": "192.168.1.20"})
    assert r.status_code != 401
    # forwarded by an untrusted hop: origin unknown
    other = TestClient(main.app, client=("192.168.1.5", 1))
    assert other.post("/webhook/overseerr", json=body,
                      headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 401


def test_webhook_rejects_non_object_json(site):
    c = TestClient(main.app, client=("192.168.1.5", 1))
    assert c.post("/webhook/overseerr", json=[1, 2]).status_code == 400


def test_cloudflare_tunnel_visitor_is_not_local(site):
    # tunnel -> proxy -> MediaMailer: the last X-Forwarded-For hop is the tunnel's private address
    proxied = TestClient(main.app, client=("10.0.0.2", 1))
    r = proxied.post("/webhook/overseerr", json={"notification_type": "TEST_NOTIFICATION"},
                     headers={"X-Forwarded-For": "8.8.8.8, 172.18.0.5", "CF-Connecting-IP": "8.8.8.8"})
    assert r.status_code == 401


def test_changing_the_password_signs_out_other_sessions(site):
    a = TestClient(main.app, follow_redirects=False)
    b = TestClient(main.app, follow_redirects=False)
    for c in (a, b):
        assert c.post("/login", data={"username": "helper", "password": "helper-password"}).status_code == 303
    assert b.get("/security").status_code == 200
    r = a.post("/security/password", data={"current": "helper-password", "new": "new-password-1",
                                           "confirm": "new-password-1"})
    assert r.status_code == 200
    assert a.get("/security").status_code == 200                           # this device stays in
    assert b.get("/security").headers.get("location") == "/login"          # the other one is out


def test_old_style_session_cookie_still_works(site):
    legacy = auth.signer().sign(b"helper").decode()
    c = TestClient(main.app, follow_redirects=False, cookies={auth.SESSION_COOKIE: legacy})
    assert c.get("/security").status_code == 200


def test_cookie_is_secure_over_https_via_proxy(site):
    c = TestClient(main.app, client=("10.0.0.2", 1), follow_redirects=False)
    r = c.post("/login", data={"username": "helper", "password": "helper-password"},
               headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "1.1.1.1"})
    assert "secure" in r.headers["set-cookie"].lower()
