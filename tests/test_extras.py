"""Unit tests for the RomM, Authentik, Grimmory, Komga, Lidarr, Navidrome,
Maintainerr, Ombi and Uptime Kuma integrations (no network).

Run: pip install pytest respx && pytest tests/test_extras.py
"""
import time
from datetime import datetime, timedelta, timezone

import httpx
import respx

from app.integrations import extras, registry
from app.jobs import requests_notify

NOW = datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def test_iso_epoch_variants():
    assert extras.iso_epoch("2026-12-20T10:00:00Z") == datetime(2026, 12, 20, 10, tzinfo=timezone.utc).timestamp()
    assert extras.iso_epoch("2026-12-20T10:00:00.1234567+00:00") > 0
    assert extras.iso_epoch("2026-12-20 10:00:00.000") > 0
    assert extras.iso_epoch(1766224800000) == 1766224800.0 and extras.iso_epoch(795225600000) == 795225600.0
    assert extras.iso_epoch("") == 0.0 and extras.iso_epoch("nonsense") == 0.0


@respx.mock
def test_romm_recent_games():
    route = respx.get("http://romm.test/api/roms").mock(return_value=httpx.Response(200, json={"items": [
        {"name": "Chrono Trigger", "platform_display_name": "SNES", "created_at": iso(NOW - timedelta(days=1)),
         "url_cover": "https://images.igdb.com/x.jpg", "summary": "Time travel.",
         "metadatum": {"first_release_date": 795225600000}},
        {"name": None, "fs_name_no_ext": "Old Rom", "platform_display_name": "NES",
         "created_at": iso(NOW - timedelta(days=30)), "url_cover": None},
    ], "total": 2}))
    r = extras.RomM("http://romm.test/", "tok")
    rows = r.recently_added(days=7, limit=10)
    assert route.calls.last.request.headers["authorization"] == "Bearer tok"
    assert route.calls.last.request.url.params["order_by"] == "created_at"
    assert [g["title"] for g in rows] == ["Chrono Trigger"]
    assert rows[0]["platform"] == "SNES" and rows[0]["year"] == 1995 and rows[0]["cover"].startswith("https://")


@respx.mock
def test_authentik_users_paged_and_group_filter():
    def page(request):
        p = request.url.params.get("page")
        if p == "1":
            return httpx.Response(200, json={"pagination": {"next": 2}, "results": [
                {"username": "dylan", "name": "Dylan", "email": "d@example.com", "is_active": True,
                 "type": "external", "groups_obj": [{"name": "Plex Friends"}]},
                {"username": "ak-outpost", "type": "internal_service_account", "groups_obj": []}]})
        return httpx.Response(200, json={"pagination": {"next": 0}, "results": [
            {"username": "morgan", "name": "Morgan", "email": "m@example.com", "is_active": True,
             "type": "internal", "groups_obj": []}]})
    respx.get("http://ak.test/api/v3/core/users/").mock(side_effect=page)
    assert [u["username"] for u in extras.Authentik("http://ak.test", "t").users()] == ["dylan", "morgan"]
    assert [u["username"] for u in extras.Authentik("http://ak.test", "t", "plex friends").users()] == ["dylan"]


@respx.mock
def test_grimmory_logs_in_and_retries_on_401():
    login = respx.post("http://grim.test/api/v1/auth/login").mock(
        side_effect=[httpx.Response(200, json={"accessToken": "a1"}), httpx.Response(200, json={"accessToken": "a2"})])
    calls = []

    def recent(request):
        calls.append(request.headers["authorization"])
        if len(calls) == 1:
            return httpx.Response(401)
        return httpx.Response(200, json=[
            {"title": "Dune", "authors": ["Frank Herbert"], "seriesName": "Dune", "seriesNumber": 1.0,
             "addedOn": iso(NOW - timedelta(days=2)), "primaryFileType": "epub"},
            {"title": "Old", "authors": [], "addedOn": iso(NOW - timedelta(days=40))}])
    respx.get("http://grim.test/api/v1/app/books/recently-added").mock(side_effect=recent)
    rows = extras.Grimmory("http://grim.test", "reader", "pw").recently_added(days=7)
    assert calls == ["Bearer a1", "Bearer a2"] and login.call_count == 2
    assert rows == [{"title": "Dune", "author": "Frank Herbert", "extra": "Dune #1",
                     "cover_url": "", "source": "Grimmory", "added": rows[0]["added"]}]


@respx.mock
def test_komga_new_series():
    respx.get("http://komga.test/api/v1/series/new").mock(return_value=httpx.Response(200, json={"content": [
        {"name": "saga", "metadata": {"title": "Saga"}, "booksCount": 3, "created": iso(NOW - timedelta(days=1)),
         "booksMetadata": {"authors": [{"name": "Brian K. Vaughan", "role": "writer"}, {"name": "Fiona Staples", "role": "artist"}]}}]}))
    rows = extras.Komga("http://komga.test", "k").recently_added(days=7)
    assert rows[0]["title"] == "Saga" and rows[0]["author"] == "Brian K. Vaughan" and rows[0]["extra"] == "3 books"


@respx.mock
def test_lidarr_groups_tracks_into_albums():
    album = {"id": 7, "title": "Mezzanine", "releaseDate": "1998-04-20T00:00:00Z",
             "images": [{"coverType": "cover", "remoteUrl": "https://coverart.example/m.jpg"}]}
    respx.get("http://lidarr.test/api/v1/history/since").mock(return_value=httpx.Response(200, json=[
        {"eventType": "trackFileImported", "albumId": 7, "album": album, "artist": {"artistName": "Massive Attack"},
         "date": iso(NOW - timedelta(hours=2))},
        {"eventType": "trackFileImported", "albumId": 7, "album": album, "artist": {"artistName": "Massive Attack"},
         "date": iso(NOW - timedelta(hours=2))},
        {"eventType": "grabbed", "albumId": 9, "album": {"id": 9, "title": "Not yet"}}]))
    rows = extras.Lidarr("http://lidarr.test", "k").recently_added(days=7)
    assert len(rows) == 1 and rows[0]["artist"] == "Massive Attack" and rows[0]["year"] == "1998"
    assert rows[0]["cover"] == "https://coverart.example/m.jpg"


@respx.mock
def test_navidrome_subsonic_token_auth():
    route = respx.get("http://nd.test/rest/getAlbumList2").mock(return_value=httpx.Response(200, json={
        "subsonic-response": {"status": "ok", "albumList2": {"album": [
            {"name": "Blue Train", "artist": "John Coltrane", "year": 1957, "created": iso(NOW - timedelta(days=1))}]}}}))
    rows = extras.Navidrome("http://nd.test", "me", "secret").recently_added(days=7)
    q = route.calls.last.request.url.params
    import hashlib
    assert q["u"] == "me" and q["t"] == hashlib.md5(("secret" + q["s"]).encode()).hexdigest()
    assert "p" not in q and rows[0]["title"] == "Blue Train"


@respx.mock
def test_maintainerr_leaving_soon():
    respx.get("http://mt.test/api/collections").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "title": "Unwatched movies", "isActive": True, "deleteAfterDays": 30, "type": "movie"},
        {"id": 2, "title": "Paused", "isActive": False, "deleteAfterDays": 10}]))
    respx.get("http://mt.test/api/collections/media/1/content/1").mock(return_value=httpx.Response(200, json={
        "totalSize": 2, "items": [
            {"mediaServerId": "101", "tmdbId": 5, "addDate": iso(NOW - timedelta(days=25)),
             "mediaData": {"title": "Soon Gone", "type": "movie", "year": 2001}},
            {"mediaServerId": "102", "addDate": iso(NOW - timedelta(days=1)),
             "mediaData": {"title": "Later", "type": "movie"}}]}))
    rows = extras.Maintainerr("http://mt.test").leaving_soon(within_days=14)
    assert [r["title"] for r in rows] == ["Soon Gone"]
    assert 4 * 86400 < rows[0]["delete_at"] - time.time() < 6 * 86400 and rows[0]["collection"] == "Unwatched movies"


@respx.mock
def test_ombi_users_and_webhook_shape():
    respx.get("http://ombi.test/api/v1/Identity/Users").mock(return_value=httpx.Response(200, json=[
        {"userName": "dylan", "alias": "Dyl", "emailAddress": "d@example.com"},
        {"userName": "noemail", "emailAddress": ""}]))
    o = extras.Ombi("http://ombi.test", "k")
    assert o.user_email_map() == {"dylan": "d@example.com", "dyl": "d@example.com"}
    p = requests_notify.from_ombi({"notificationType": "RequestAvailable", "title": "Heat", "year": "1995",
                                   "type": "Movie", "requestedUser": "dylan", "providerId": "949",
                                   "posterImage": "https://image.tmdb.org/t/p/w300/x.jpg"})
    assert p["notification_type"] == "MEDIA_AVAILABLE" and p["subject"] == "Heat (1995)"
    assert p["media"] == {"media_type": "movie", "tmdbId": 949} and p["requestedBy"]["username"] == "dylan"
    t = requests_notify.from_ombi({"NotificationType": "RequestDeclined", "Title": "Show", "Type": "TvShow",
                                   "DenyReason": "Not on any service"})
    assert t["notification_type"] == "MEDIA_DECLINED" and t["media"]["media_type"] == "tv"
    assert t["message"] == "Not on any service"


@respx.mock
def test_uptime_kuma_monitors():
    respx.get("http://kuma.test/api/status-page/home").mock(return_value=httpx.Response(200, json={
        "publicGroupList": [{"name": "Media", "monitorList": [{"id": 1, "name": "Plex"}, {"id": 2, "name": "Seerr"}]}]}))
    respx.get("http://kuma.test/api/status-page/heartbeat/home").mock(return_value=httpx.Response(200, json={
        "heartbeatList": {"1": [{"status": 1, "time": "2026-12-20 10:00:00.000", "msg": ""}],
                          "2": [{"status": 1, "time": "2026-12-20 09:58:00.000"},
                                {"status": 0, "time": "2026-12-20 09:59:00.000", "msg": "timeout"},
                                {"status": 0, "time": "2026-12-20 10:00:00.000", "msg": "timeout"}]},
        "uptimeList": {"1_24": 1, "2_24": 0.9875}}))
    ms = {m["name"]: m for m in extras.UptimeKuma("http://kuma.test", "/home/").monitors()}
    assert ms["Plex"]["up"] is True and ms["Plex"]["uptime_24h"] == 100.0
    assert ms["Seerr"]["up"] is False and ms["Seerr"]["uptime_24h"] == 98.75
    assert ms["Seerr"]["down_since"] == extras.iso_epoch("2026-12-20T09:59:00")


def test_registry_save_form_keeps_secrets():
    cfg = {"romm": {"url": "", "api_token": "old"}}
    form = {"romm_url": "http://r/ ", "romm_api_token": "", "authentik_group": "Friends"}
    registry.save_form(cfg, lambda k: form.get(k, ""))
    assert cfg["romm"] == {"url": "http://r", "api_token": "old"}
    assert cfg["authentik"]["group"] == "Friends"
    assert set(registry.secret_fields()) >= {("romm", "api_token"), ("navidrome", "password"), ("ombi", "webhook_secret")}
