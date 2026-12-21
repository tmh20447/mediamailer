"""Importing people from other services, and joining accounts that are one person."""
import copy
import os
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import auth, config, db, main, people, userdir
from app.jobs import requests_notify, stats, welcome

c_router: dict = {}


@pytest.fixture
def cfg():
    for t in ("poster_cache", "known_users"):
        db.conn().execute(f"DELETE FROM {t}")
    db.conn().commit()
    stats.clear_cache()
    c = copy.deepcopy(config.DEFAULTS)
    c["plex"].update(url="http://p", token="t")
    c["tautulli"].update(url="http://t", api_key="k")
    c["overseerr"].update(url="http://s", api_key="k", flavor="seerrng")
    users = [{"username": n, "friendly_name": f, "email": e, "is_active": 1, "last_seen": s, "user_id": s}
             for n, f, e, s in (("tyler", "Tyler", "ty@plex.com", 100), ("sam", "Sam", "sam@x.com", 200))]
    plays = [{"user": "tyler", "friendly_name": "Tyler", "duration": 60}, {"user": "th", "friendly_name": "th", "duration": 60}]

    def reply(request):
        cmd = request.url.params["cmd"]
        data = {"get_users": users, "get_users_table": {"data": users}, "get_history": {"data": plays}}.get(cmd, {})
        return httpx.Response(200, json={"response": {"result": "success", "data": data}})
    with respx.mock(assert_all_called=False) as router:
        c_router["r"] = router
        router.get(url__startswith="http://t").mock(side_effect=reply)
        router.get("http://s/api/v1/user").respond(200, json={"pageInfo": {"results": 3}, "results": [
            {"username": "th", "displayName": "Tyler H", "email": "tyler@work.com"},
            {"plexUsername": "sam", "displayName": "sam", "email": "sam@x.com"},
            {"username": "guest", "displayName": "Guest", "email": "guest@x.com"}]})
        yield c


def names(cfg):
    return {u["username"]: u for u in userdir.get_users(cfg)}


def test_preview_and_import(cfg, monkeypatch):
    assert people.sources(cfg) == [{"id": "overseerr~", "label": "SeerrNG"}]
    rows = {u["username"]: u for u in people.preview(cfg, "overseerr~")}
    assert rows["sam"]["known"] and not rows["guest"]["known"] and rows["guest"]["same"] == ""
    n = people.do_import(cfg, "overseerr~", [{"username": "th", "into": "tyler"}, {"username": "guest", "into": ""}, {"username": "ghost"}])
    assert n == 2
    who = names(cfg)
    assert set(who) == {"tyler", "sam", "guest"}
    assert who["guest"]["email"] == "guest@x.com" and who["guest"]["sources"] == ["SeerrNG"]
    assert who["tyler"]["merged"] == ["th"] and who["tyler"]["email"] == "ty@plex.com" and who["tyler"]["other_emails"] == ["tyler@work.com"]
    assert all(u["known"] for u in people.preview(cfg, "overseerr~"))
    sent = []
    monkeypatch.setattr(welcome, "send_welcome", lambda c, n, *a, **k: sent.append(n) or True)
    cfg["welcome"]["enabled"] = True
    db.add_known_user("sam", welcomed=True)
    db.add_known_user("tyler", welcomed=True)
    welcome.run(cfg)
    assert sent == []
    assert people.remove(cfg, "guest") and set(names(cfg)) == {"tyler", "sam"} and not people.remove(cfg, "sam")


def test_merged_person_gets_everything_at_one_address(cfg):
    people.do_import(cfg, "overseerr~", [{"username": "th", "into": "tyler"}])
    assert requests_notify._email_for(cfg, "tyler@work.com", "th") == "ty@plex.com"
    assert requests_notify._email_for(cfg, "", "TH") == "ty@plex.com"
    assert requests_notify._email_for(cfg, "sam@x.com", "sam") == "sam@x.com"
    assert requests_notify._email_for(cfg, "new@x.com", "new") == "new@x.com"
    people.merge(cfg, "tyler", ["th"], "tyler@work.com")
    assert requests_notify._email_for(cfg, "ty@plex.com", "tyler") == "tyler@work.com"
    assert {u["user"]: u["plays"] for u in stats.leaderboard(cfg)["users"]} == {"Tyler": 2}
    people.separate(cfg, "th")
    assert set(names(cfg)) == {"tyler", "sam", "th"}


def test_merge_two_listed_people(cfg):
    cfg["user_overrides"]["sam"] = {"digest_optout": True}
    people.merge(cfg, "tyler", ["tyler", "sam"], "sam@x.com")
    (p,) = userdir.get_users(cfg)
    assert p["email"] == "sam@x.com" and p["digest_optout"] and float(p["last_seen"]) == 200
    assert set(p["other_emails"]) == {"ty@plex.com"}
    cfg["user_overrides"]["tyler"]["digest_optout"] = False     # turning it back on sticks
    assert not userdir.get_users(cfg)[0]["digest_optout"]
    people.merge(cfg, "sam", ["tyler"])         # changing your mind about the main one doesn't loop
    assert [u["username"] for u in userdir.get_users(cfg)] == ["sam"]


def test_page_and_api(cfg):
    pw, salt = auth.hash_password("long-enough-1")
    auth.save_auth({"username": "tyler", "pw_hash": pw, "salt": salt})
    config.save(cfg)
    c = TestClient(main.app)
    c.post("/login", data={"username": "tyler", "password": "long-enough-1"})
    c.get("/changelog")     # no what's-new popup in the way
    html = c.get("/users").text
    assert "Import from SeerrNG" in html and "opt-out" not in html and html.count('class="gets"') == 2
    assert c.post("/api/users/preview", json={"source": "overseerr~"}).json()["label"] == "SeerrNG"
    assert c.post("/api/users/import", json={"source": "nope~"}).status_code == 404
    assert c.post("/api/users/merge", json={"usernames": ["sam"], "main": "sam"}).status_code == 400
    assert c.post("/api/users/merge", json={"usernames": ["tyler", "sam"], "main": "tyler", "email": ""}).json()["ok"]
    assert "also sam" in c.get("/users").text
    c.post("/users/save", data={"username": "tyler", "calendar_optout": "on"})
    ov = config.load()["user_overrides"]["tyler"]
    assert ov["calendar_optout"] and "email" not in ov          # keeps following its source
    c_router["r"].get("http://s/api/v1/user").respond(403)
    assert "admin" in c.post("/api/users/preview", json={"source": "overseerr~"}).json()["message"]
    os.remove(auth.AUTH_PATH)
