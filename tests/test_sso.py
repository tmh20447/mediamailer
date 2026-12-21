"""Single sign-on lets in exactly one person: the admin named for this site."""
import ipaddress
import os

import pytest
from fastapi.testclient import TestClient

from app import auth, main


@pytest.fixture
def site(monkeypatch):
    if os.path.exists(auth.AUTH_PATH):
        os.remove(auth.AUTH_PATH)
    monkeypatch.setenv("MM_PROXY_SECRET", "s3cret")
    monkeypatch.setattr(auth, "_TRUSTED_NETS", [ipaddress.ip_network("10.0.0.0/8")])
    pw, salt = auth.hash_password("helper-password")
    owner, osalt = auth.hash_password("owner-password")
    auth.save_auth({"username": "tyler", "pw_hash": owner, "salt": osalt,
                    "accounts": [{"username": "helper", "pw_hash": pw, "salt": salt, "role": "admin"}]})
    yield
    os.remove(auth.AUTH_PATH)


def get(user, path="/security", header="X-authentik-username", ip="10.0.0.5", secret="s3cret"):
    c = TestClient(main.app, client=(ip, 1), follow_redirects=False)
    return c.get(path, headers={header: user, "X-MediaMailer-Proxy": secret})


def test_only_the_admin(site):
    r = get("tyler")
    assert r.status_code == 200 and "signed in as tyler" in r.text
    for other in ("stranger", "helper", "Tyler", ""):       # not even another MediaMailer account
        assert get(other).headers.get("location") == "/login", other
    assert "stranger" in get("stranger", "/login").text


def test_needs_the_secret_and_the_proxy(site):
    assert get("tyler", secret="wrong").status_code == 303
    assert get("tyler", ip="192.168.1.9").status_code == 303
    assert "MM_SSO_ADMIN" not in get("tyler", "/login", secret="wrong").text


def test_naming_the_admin_and_another_sso(site):
    c = TestClient(main.app, client=("10.0.0.5", 1), follow_redirects=False)
    h = {"X-authentik-username": "tyler", "X-MediaMailer-Proxy": "s3cret"}
    assert c.post("/security/sso", data={"sso_admin": "akadmin", "sso_header": "bad header"}, headers=h).status_code == 200
    assert auth.sso_settings()["admin"] == "tyler"
    c.post("/security/sso", data={"sso_admin": "akadmin", "sso_header": "Remote-User"}, headers=h)
    assert "signed in as tyler" in get("akadmin", header="Remote-User").text       # acts as the owner
    assert get("tyler", header="Remote-User").status_code == 303
    assert get("akadmin").status_code == 303        # the old header no longer counts


def test_variable_overrides(site, monkeypatch):
    monkeypatch.setenv("MM_SSO_ADMIN", "boss")
    assert get("boss").status_code == 200 and get("tyler").status_code == 303


def test_admins_cannot_change_it(site):
    c = TestClient(main.app, client=("192.168.1.9", 1), follow_redirects=False)
    c.post("/login", data={"username": "helper", "password": "helper-password"})
    assert c.post("/security/sso", data={"sso_admin": "helper", "sso_header": "Remote-User"}).status_code == 403
    assert auth.sso_settings()["admin"] == "tyler" and 'id="sso"' not in c.get("/security").text
