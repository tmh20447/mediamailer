"""More than one of a service, the apps SeerrNG covers, and the newer app clients."""
import copy
import time

import httpx
import pytest
import respx

from app import config, db, instances, media, userdir, wizard
from app.integrations import extras
from app.integrations.multi import tag, untag
from app.jobs import digest, inactivity, welcome

NOW = time.time()


@pytest.fixture
def cfg():
    for t in ("poster_cache", "known_users"):
        db.conn().execute(f"DELETE FROM {t}")
    db.conn().commit()
    c = copy.deepcopy(config.DEFAULTS)
    c["digests"] = [config.default_digest()]
    return c


def add(cfg, kind, option, name="", history="", link="", **values):
    err = instances.save(cfg, {"kind": kind, "option": option, "name": name, "history": history, "link": link,
                               "values": {k.replace("__", "."): v for k, v in values.items()}})
    assert err == "", err
    return cfg["instances"][-1]


def tautulli(host, users, items):
    def reply(request):
        cmd = request.url.params["cmd"]
        data = {"get_users": users, "get_users_table": {"data": users}, "get_recently_added": {"recently_added": items},
                "get_history": {"data": []}, "arnold": "hi", "status": {}}.get(cmd, {})
        return httpx.Response(200, json={"response": {"result": "success", "data": data}})
    respx.get(url__startswith=f"http://{host}").mock(side_effect=reply)


def two_plex(cfg):
    cfg["plex"].update(url="http://p1:32400", token="a")
    cfg["tautulli"].update(url="http://t1:8181", api_key="a")
    return add(cfg, "server", "plex", "Cabin", "tautulli", plex__url="http://p2:32400", plex__token="b",
               tautulli__url="http://t2:8181", tautulli__api_key="b")


def u(name, email="", seen=None):
    return {"username": name, "friendly_name": name, "email": email, "is_active": 1, "last_seen": seen, "user_id": 7}


def test_tags():
    assert tag("", 5) == 5 and tag("ab", 5) == "ab~5" and untag("ab~5") == ("ab", "5") and untag("5") == ("", "5")


def test_secrets_are_encrypted_and_never_sent_to_the_page(cfg):
    two_plex(cfg)
    config.save(cfg)
    raw = open(config.CONFIG_PATH).read()
    assert '"tautulli.api_key": "b"' not in raw
    loaded = config.load()
    assert loaded["instances"][0]["values"]["tautulli.api_key"] == "b"
    item = instances.ui(loaded)["items"][0]
    assert "plex.token" in item["saved"] and "plex.token" not in item["values"]


def test_editing_keeps_blank_secrets_and_names_are_unique(cfg):
    i = two_plex(cfg)
    body = {"id": i["id"], "kind": "server", "option": "plex", "name": "Lake", "history": "tautulli",
            "values": {"plex.url": "http://p3:32400", "tautulli.url": "http://t2:8181"}}
    assert instances.save(cfg, body) == ""
    assert len(cfg["instances"]) == 1 and cfg["instances"][0]["values"]["plex.token"] == "b"
    assert cfg["instances"][0]["name"] == "Lake" and cfg["instances"][0]["values"]["plex.url"] == "http://p3:32400"
    assert "already used" in instances.save(cfg, {**body, "id": "", "values": {**body["values"], "plex.token": "x", "tautulli.api_key": "x"}})
    assert instances.save(cfg, {"kind": "nope"}) and instances.save(cfg, {"kind": "app", "option": "sonarr", "values": {}})


def test_default_names_count_up(cfg):
    for n in ("Sonarr 2", "Sonarr 3"):
        assert add(cfg, "app", "sonarr", arr__sonarr_url="http://s", arr__sonarr_api_key="k")["name"] == n
    assert [a[0] for a in instances.arrs(cfg)] == ["Sonarr 2", "Sonarr 3"]


@respx.mock
def test_same_id_on_two_servers_stays_apart(cfg):
    i = two_plex(cfg)["id"]
    item = {"rating_key": "1", "media_type": "movie", "title": "A", "added_at": str(int(NOW)), "thumb": "/library/metadata/1/thumb/2"}
    tautulli("t1:8181", [u("ann", "ann@x.com", 100)], [item])
    tautulli("t2:8181", [u("Ann", "", 500), u("bo", "bo@x.com")], [{**item, "title": "B"}])
    rows = media.source(cfg).recently_added(count=10)
    assert {(r["rating_key"], r["title"]) for r in rows} == {("1", "A"), (f"{i}~1", "B")}
    people = {p["username"]: p for p in userdir.get_users(cfg)}
    assert set(people) == {"ann", "bo"} and float(people["ann"]["last_seen"]) == 500


@respx.mock
def test_one_person_with_two_user_names(cfg):
    two_plex(cfg)
    tautulli("t1:8181", [u("ann", "ann@x.com", 100)], [])
    tautulli("t2:8181", [u("annie", "ANN@x.com", 900)], [])
    (p,) = userdir.get_users(cfg)
    assert p["aliases"] == ["annie"] and float(p["last_seen"]) == 900
    assert set(userdir.by_name(cfg)) == {"ann", "annie"}


@respx.mock
def test_server_down_pauses_checks(cfg):
    two_plex(cfg)
    respx.get(url__startswith="http://p").respond(200, json={})
    tautulli("t1:8181", [u("ann", "ann@x.com", 100)], [])
    respx.get(url__startswith="http://t2").mock(side_effect=httpx.ConnectError("down"))
    cfg["inactivity"]["enabled"] = cfg["welcome"]["enabled"] = True
    assert media.down_servers(cfg) == ["Cabin"]
    assert inactivity.run(cfg)["skipped"] == "server down"
    assert welcome.run(cfg)["skipped"] == "server down"
    assert [p["username"] for p in userdir.get_users(cfg)] == ["ann"]


@respx.mock
def test_adding_a_server_does_not_welcome_its_users(cfg, monkeypatch):
    sent = []
    monkeypatch.setattr(welcome, "send_welcome", lambda c, un, *a, **k: sent.append(un) or True)
    cfg["welcome"]["enabled"] = True
    cfg["plex"].update(url="http://p1:32400", token="a")
    cfg["tautulli"].update(url="http://t1:8181", api_key="a")
    respx.get(url__startswith="http://p").respond(200, json={})
    tautulli("t1:8181", [u("ann", "ann@x.com")], [])
    welcome.run(cfg)
    two_plex(cfg)
    tautulli("t2:8181", [u("bo", "bo@x.com")], [])
    welcome.run(cfg)
    assert sent == []
    tautulli("t2:8181", [u("bo", "bo@x.com"), u("cy", "cy@x.com")], [])
    welcome.run(cfg)
    assert sent == ["cy"]


def test_request_app_links_to_its_server(cfg):
    cfg["plex"].update(url="http://p1:32400", token="a")
    j = add(cfg, "server", "jellyfin", history="none", media_server__url="http://j", media_server__api_key="k")
    s = add(cfg, "requests", "seerr", link=j["id"], overseerr__url="http://s2", overseerr__api_key="k")
    assert media.watch_label(cfg) == "Watch on Plex"
    assert media.watch_label(instances.overlay(cfg, s)) == "Watch on Jellyfin"
    instances.remove(cfg, j["id"])
    assert cfg["instances"][0]["link"] == ""


def test_webhooks_per_request_app(cfg, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    got = []
    monkeypatch.setattr(main.requests_notify, "handle_webhook", lambda c, p: got.append(c["overseerr"]["url"]) or {"ok": True})
    s = add(cfg, "requests", "seerr", overseerr__url="http://s2", overseerr__api_key="k", overseerr__webhook_secret="two")
    cfg["overseerr"].update(url="http://s1", api_key="k", webhook_secret="one")
    config.save(cfg)
    c = TestClient(main.app)

    def hook(path, secret):
        return c.post(f"/webhook/{path}", json={}, headers={"Authorization": secret}).status_code
    assert hook("overseerr", "one") == 200 and hook(f"overseerr/{s['id']}", "two") == 200
    assert hook(f"overseerr/{s['id']}", "one") == 401
    assert hook("overseerr/nope", "one") == 404 and hook(f"ombi/{s['id']}", "two") == 404
    assert got == ["http://s1", "http://s2"]
    assert c.post("/api/instances/delete", json={"id": s["id"]}, follow_redirects=False).status_code in (303, 307, 401)


def test_one_sender_note_names_only_request_apps(cfg):
    cfg["arr"].update(sonarr_url="http://s", sonarr_api_key="k")
    cfg["romarr"].update(url="http://r", api_key="k")
    assert wizard.one_sender(cfg) == ""     # these don't email anyone
    cfg["overseerr"].update(url="http://s", api_key="k", flavor="seerrng")
    note = wizard.one_sender(cfg)
    assert "turn off email notifications in SeerrNG." in note and "Sonarr" not in note
    add(cfg, "requests", "ombi", ombi__url="http://o", ombi__api_key="k")
    assert "SeerrNG and Ombi" in wizard.one_sender(cfg)


# ---------------------------------------------------------------- newer apps

def iso(ago_days):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(NOW - ago_days * 86400))


@respx.mock
def test_romarr():
    respx.get("http://r/api/v1/history").respond(200, json={"items": [
        {"kind": "imported", "game": "Metroid", "platform": "nes", "at": iso(1)},
        {"kind": "imported", "game": "Metroid", "platform": "nes", "at": iso(2)},
        {"kind": "grabbed", "game": "Zelda", "platform": "nes", "at": iso(1)},
        {"kind": "imported", "game": "Old", "platform": "nes", "at": iso(30)}]})
    assert [g["title"] for g in extras.ROMarr("http://r/", "k").recently_added(7)] == ["Metroid"]


@respx.mock
def test_questarr_counts_a_game_from_when_it_arrived(cfg):
    old = {"id": "1", "title": "Old", "status": "owned", "addedAt": iso(90), "platforms": ["PC"], "releaseDate": "2020-01-01"}
    route = respx.get("http://q/api/integration/library")
    route.respond(200, json={"games": [old]})
    q = extras.Questarr("http://q", "k")
    assert q.recently_added(7) == []
    route.respond(200, json={"games": [old, {**old, "id": "2", "title": "Wanted for months"}]})
    assert [g["title"] for g in q.recently_added(7)] == ["Wanted for months"]
    assert [g["title"] for g in q.recently_added(7)] == ["Wanted for months"]


@respx.mock
def test_calibre_signs_in_with_what_the_server_asks_for():
    def guard(body):
        def reply(request):
            if not request.headers.get("authorization", "").startswith("Digest "):
                return httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="calibre", nonce="n", algorithm="MD5", qop="auth"'})
            return httpx.Response(200, json=body)
        return reply
    respx.get("http://c/ajax/search").mock(side_effect=guard({"book_ids": [2, 1]}))
    respx.get("http://c/ajax/books").mock(side_effect=guard({
        "2": {"title": "New", "authors": ["A", "B"], "timestamp": iso(1), "series": "S", "series_index": 2.0},
        "1": {"title": "Old", "authors": ["A"], "timestamp": iso(60)}}))
    (b,) = extras.Calibre("http://c", "me", "pw").recently_added(7)
    assert (b["title"], b["author"], b["extra"]) == ("New", "A, B", "S #2")


@respx.mock
def test_calibre_web():
    entry = "<entry><title>{}</title><updated>{}</updated><author><name>Ann &amp; Co</name></author><publisher><name>P</name></publisher></entry>"
    respx.get("http://w/opds/new").respond(200, text='<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><author><name>x</name></author>'
                                           + entry.format("New", iso(1)) + entry.format("Old", iso(40)) + "</feed>")
    (b,) = extras.CalibreWeb("http://w", "me", "pw").recently_added(7)
    assert b["title"] == "New" and b["author"] == "Ann & Co"


@respx.mock
def test_digest_lists_a_game_once(cfg):
    cfg["romm"].update(url="http://m", api_token="k")
    cfg["romarr"].update(url="http://r", api_key="k")
    respx.get("http://m/api/roms").respond(200, json={"items": [
        {"name": "Metroid", "created_at": iso(1), "platform_display_name": "NES"}]})
    respx.get("http://r/api/v1/history").respond(200, json={"items": [
        {"kind": "imported", "game": g, "platform": "nes", "at": iso(1)} for g in ("Metroid", "Contra")]})
    assert "Metroid" in str(digest._extra_groups(cfg, cfg["digests"][0], "games"))
    assert str(digest._extra_groups(cfg, cfg["digests"][0], "games")).count("'title': 'Metroid'") == 1


@respx.mock
def test_wizarr_users(cfg):
    respx.get("http://z/api/users").respond(200, json={"count": 1, "users": [{"username": "Ann", "email": "ann@x.com"}]})
    cfg["wizarr"].update(url="http://z", api_key="k")
    cfg["plex"].update(url="http://p1", token="a")
    cfg["tautulli"].update(url="http://t1:8181", api_key="a")
    tautulli("t1:8181", [u("ann")], [])
    (p,) = userdir.get_users(cfg)
    assert (p["email"], p["email_source"]) == ("ann@x.com", "wizarr")


def test_every_option_has_a_working_overlay(cfg):
    for kind, step in instances.STEP.items():
        for o in instances._options(kind):
            values = {f["path"]: "http://x" if "url" in f["path"] else "v" for f in o["fields"]}
            c = copy.deepcopy(cfg)
            hist = (instances._history(o["id"]) or [{"id": ""}])[-1]["id"] if kind == "server" else ""
            assert instances.save(c, {"kind": kind, "option": o["id"], "history": hist, "values": values}) == "", o["id"]
            over = instances.overlay(c, c["instances"][0])
            assert all(wizard._get(over, p) == v for p, v in values.items()), o["id"]
            assert instances.tests(c["instances"][0]), o["id"]
