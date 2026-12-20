"""Unit tests for the Jellyfin/Emby/Silo watch history providers (no network).

Run: pip install pytest respx && pytest tests/test_watch_history.py
"""
import json
import time
from datetime import datetime, timezone

import httpx
import respx

from app import media
from app.integrations.jellyfin import Jellyfin
from app.integrations import watch_history as wh

JF = "http://jf.test:8096"
NOW = time.time()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def jf_users(router):
    router.get(f"{JF}/Users").mock(return_value=httpx.Response(200, json=[
        {"Name": "alice", "Id": "aaaa-1111", "LastActivityDate": iso(NOW - 3600), "Policy": {}},
        {"Name": "bob", "Id": "bbbb-2222", "LastActivityDate": iso(NOW - 86400 * 40), "Policy": {}},
    ]))


def cfg(server_type, provider="auto", url="", key=""):
    return {"media_server": {"type": server_type, "url": JF, "api_key": "k"},
            "tautulli": {"url": "", "api_key": ""},
            "watch_history": {"provider": provider, "url": url, "api_key": key}}


def test_provider_selection():
    assert media.history_provider_name(cfg("plex")) == "tautulli"
    assert media.history_provider_name(cfg("jellyfin")) == "playback_reporting"
    assert media.history_provider_name(cfg("emby")) == "playback_reporting"
    assert media.history_provider_name(cfg("silo")) == "silo"
    assert media.history_provider_name(cfg("jellyfin", "jellystat")) == "jellystat"
    assert media.history_provider_name(cfg("jellyfin", "tautulli")) == "none"
    assert isinstance(media.history_source(cfg("emby")), wh.PlaybackReporting)
    assert isinstance(media.history_source(cfg("jellyfin", "jellystat", "http://js", "x")), wh.Jellystat)
    s = media.history_source(cfg("silo", url="http://silo:8090"))
    assert isinstance(s, wh.Silo) and s.api_key == "k"  # falls back to the media server key


@respx.mock
def test_playback_reporting_rows_and_stats():
    jf_users(respx)
    day = datetime.fromtimestamp(NOW - 7200).strftime("%Y-%m-%d %H:%M:%S")
    respx.post(f"{JF}/user_usage_stats/submit_custom_query").mock(return_value=httpx.Response(200, json={
        "colums": ["DateCreated", "UserName", "ItemId", "ItemType", "ItemName", "PlaybackMethod",
                   "ClientName", "DeviceName", "PlayDuration"],
        "results": [
            [day, "alice", "ep1", "Episode", "Zebrafinch - s01e02 - The Nest", "Transcode (v:h264 a:aac)", "Jellyfin Web", "Chrome", "1500"],
            [day, "alice", "mov1", "Movie", "Big Test", "DirectPlay", "Infuse", "Apple TV", "5400"],
            [day, "bob", "mov1", "Movie", "Big Test", "DirectStream", "Infuse", "iPad", "600"],
            [day, "bob", "ep2", "Episode", "Zebrafinch - s01e03 - Zebrafinch - S01E03 - Recap", "DirectPlay", "Infuse", "iPad", "60"],
        ],
        "message": ""}))
    p = wh.PlaybackReporting(Jellyfin(JF, "k"))
    assert p.ping()
    rows = p.history(length=10)
    assert len(rows) == 4
    ep = [r for r in rows if r["rating_key"] == "ep1"][0]
    odd = [r for r in rows if r["rating_key"] == "ep2"][0]
    assert odd["grandparent_title"] == "Zebrafinch" and odd["media_index"] == 3
    assert odd["title"] == "Zebrafinch - S01E03 - Recap"
    assert ep["grandparent_title"] == "Zebrafinch" and ep["title"] == "The Nest"
    assert ep["parent_media_index"] == 1 and ep["media_index"] == 2
    assert ep["transcode_decision"] == "transcode" and ep["duration"] == 1500
    # Wrapped asks by server user id; that maps to the username
    assert len(p.history(user_id="aaaa1111")) == 2
    assert len(p._cmd("get_history", user_id="bbbb-2222")["data"]) == 2
    stats = {s["stat_id"]: s["rows"] for s in p.home_stats(30, 5)}
    assert stats["top_movies"][0] == {"title": "Big Test", "total_plays": 2}
    assert stats["top_tv"][0]["title"] == "Zebrafinch"
    table = {u["username"]: u for u in p.users_table()}
    assert table["alice"]["plays"] == 2 and table["bob"]["plays"] == 2


@respx.mock
def test_jellystat_flattens_grouped_history():
    js = "http://js.test:3000"
    route = respx.get(f"{js}/api/getHistory").mock(return_value=httpx.Response(200, json={
        "current_page": 1, "pages": 1, "results": [
            {"NowPlayingItemId": "series9", "EpisodeId": "ep9", "UserId": "u1", "results": [
                {"Id": "a1", "UserName": "alice", "UserId": "u1", "NowPlayingItemId": "series9",
                 "EpisodeId": "ep9", "NowPlayingItemName": "Pilot", "SeriesName": "Zebrafinch",
                 "SeasonNumber": 1, "EpisodeNumber": 1, "PlaybackDuration": 1200,
                 "ActivityDateInserted": iso(NOW - 600), "PlayMethod": "DirectPlay",
                 "Client": "Jellyfin Android", "DeviceName": "Pixel"},
                {"Id": "a2", "UserName": "alice", "UserId": "u1", "NowPlayingItemId": "series9",
                 "EpisodeId": "ep9", "NowPlayingItemName": "Pilot", "SeriesName": "Zebrafinch",
                 "SeasonNumber": 1, "EpisodeNumber": 1, "PlaybackDuration": 300,
                 "ActivityDateInserted": iso(NOW - 86400), "PlayMethod": "Transcode",
                 "Client": "Jellyfin Web", "DeviceName": "Chrome"}]}]}))
    p = wh.Jellystat(js, "secret")
    assert p.ping()
    assert route.calls.last.request.headers["x-api-token"] == "secret"
    rows = p.history()
    assert [r["duration"] for r in rows] == [1200, 300]  # newest first
    assert rows[0]["rating_key"] == "ep9" and rows[0]["grandparent_rating_key"] == "series9"
    assert rows[0]["full_title"] == "Zebrafinch - S01E01 - Pilot"


@respx.mock
def test_silo_history_users_and_paging():
    base = "http://silo.test:8090"
    entry = {"media_type": "episode", "media_title": "Pilot", "series_title": "Zebrafinch",
             "season_number": 1, "episode_number": 1, "media_item_id": "item-1",
             "username": "carol", "user_id": "acct1", "profile_name": "carol",
             "ended_at": iso(NOW - 100), "played_seconds": 1300.0, "duration_seconds": 1500,
             "end_position_seconds": 1450, "completed": False, "video_decision": "transcode",
             "device_platform": "tvOS", "client_name": "Silo"}
    pages = [
        {"items": [entry], "page": {"has_more": True, "next_cursor": "c2"}},
        {"items": [dict(entry, media_type="movie", media_title="Big Test", series_title="",
                        season_number=None, episode_number=None, completed=True,
                        video_decision="direct", ended_at=iso(NOW - 5000))],
         "page": {"has_more": False}},
    ]
    calls = []

    def hist(request):
        calls.append(dict(request.url.params))
        return httpx.Response(200, json=pages[len(calls) - 1])

    respx.get(f"{base}/api/v2/admin/playback-history").mock(side_effect=hist)
    respx.get(f"{base}/api/v2/admin/users").mock(return_value=httpx.Response(200, json={
        "items": [{"id": "acct1", "username": "carol", "email": "carol@example.com",
                   "enabled": True, "last_active_at": iso(NOW - 50)}], "page": {"has_more": False}}))
    respx.get(f"{base}/api/v2/admin/playback-history/capabilities").mock(
        return_value=httpx.Response(200, json={"available": True}))
    p = wh.Silo(base + "/api/v2", "sa_test")
    assert p.base == base and p.ping()
    rows = p.history()
    assert len(rows) == 2 and calls[1]["cursor"] == "c2"
    assert rows[0]["media_type"] == "episode" and rows[0]["duration"] == 1300
    assert rows[0]["percent_complete"] == 97 and rows[0]["transcode_decision"] == "transcode"
    assert rows[1]["percent_complete"] == 100 and rows[1]["transcode_decision"] == "direct play"
    users = p.users()
    assert users == [{"username": "carol", "friendly_name": "carol", "email": "carol@example.com",
                      "is_active": True, "user_id": "acct1"}]
    assert len(p.history(user_id="acct1")) == 2
    assert p.users_table()[0]["plays"] == 2


def test_seerr_media_key():
    from app.jobs import stats
    assert stats.media_key({"ratingKey": 123}) == "123"
    assert stats.media_key({"jellyfinMediaId": "ABCD-ef01"}) == "abcdef01"
    assert stats.play_keys({"rating_key": "ep9", "grandparent_rating_key": "series9"}) == ["ep9", "series9"]


def test_library_media_info_matches_by_title_when_ids_differ():
    class FakeServer:
        configured = True
        def library_items(self, lib_id, limit=5000):
            return [{"rating_key": "compat-id-1", "title": "Big Test", "media_type": "movie",
                     "play_count": 0, "last_played": 0},
                    {"rating_key": "compat-id-2", "title": "Zebrafinch", "media_type": "show",
                     "play_count": 0, "last_played": 0},
                    {"rating_key": "compat-id-3", "title": "Unwatched", "media_type": "movie",
                     "play_count": 0, "last_played": 0}]
    p = wh.HistoryProvider(FakeServer())
    p._cache = (time.time(), [
        wh._row(user="carol", rating_key="local-1", title="Big Test", media_type="movie",
                stopped=NOW, duration=60),
        wh._row(user="carol", rating_key="local-2", title="Pilot", media_type="episode",
                show="Zebrafinch", season=1, episode=1, stopped=NOW, duration=60)])
    rows = {r["title"]: r for r in p.library_media_info("lib")}
    assert rows["Big Test"]["play_count"] == 1 and rows["Zebrafinch"]["play_count"] == 1
    assert rows["Unwatched"]["play_count"] == 0
