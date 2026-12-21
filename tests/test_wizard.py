"""First-run wizard: no service is assumed, and each pick saves where the app reads it."""
import copy

import pytest

from app import config, emailpreview, media, wizard


@pytest.fixture
def cfg():
    c = copy.deepcopy(config.DEFAULTS)
    c["digests"] = [config.default_digest()]
    return c


def step(cfg, sid):
    return next(s for s in wizard.state(cfg)["steps"] if s["id"] == sid)


def pick(cfg, sid, option, **values):
    return wizard.save_step(cfg, sid, [{"option": option, "values": {k.replace("__", "."): v for k, v in values.items()}}])


def server(cfg, kind):
    if kind == "plex":
        return pick(cfg, "server", "plex", plex__url="http://p:32400/", plex__token="t")
    return pick(cfg, "server", kind, media_server__url="http://s:8096", media_server__api_key="k")


def test_fresh_install_assumes_nothing(cfg):
    s = wizard.state(cfg)
    assert not any(v for k, v in s["picked"].items() if k != "look")
    assert step(cfg, "history")["options"] == []
    assert [e["id"] for e in s["emails"] if e["ok"]] == ["alerts"]


@pytest.mark.parametrize("kind,history", [
    ("plex", ["tautulli", "none"]), ("jellyfin", ["playback_reporting", "jellystat", "none"]),
    ("emby", ["playback_reporting", "jellystat", "none"]), ("silo", ["silo", "none"])])
def test_history_choices_follow_the_server(cfg, kind, history):
    assert server(cfg, kind) == "" and media.server_type(cfg) == kind
    assert [o["id"] for o in step(cfg, "history")["options"]] == history
    assert cfg["server_name"] == wizard.SERVER_LABELS[kind]
    assert wizard.state(cfg)["picked"]["server"] == kind


def test_no_server(cfg):
    assert pick(cfg, "server", "none") == ""
    assert media.history_provider_name(cfg) == "none" and media.watch_label(cfg) == "View request"
    assert step(cfg, "history")["options"] == []


def test_switching_server_resets_history_and_keeps_custom_name(cfg):
    server(cfg, "jellyfin")
    pick(cfg, "history", "jellystat", watch_history__url="http://j:3000", watch_history__api_key="x")
    assert media.history_provider_name(cfg) == "jellystat"
    cfg["server_name"] = "Movie Night"
    server(cfg, "plex")
    assert media.history_provider_name(cfg) == "tautulli" and cfg["server_name"] == "Movie Night"


def test_secrets_stay_put_and_are_never_sent(cfg):
    server(cfg, "plex")
    assert pick(cfg, "server", "plex", plex__url="http://p2:32400", plex__token="") == ""
    assert cfg["plex"] == {"url": "http://p2:32400", "token": "t"}
    s = wizard.state(cfg)
    assert "plex.token" in s["saved"] and "plex.token" not in s["values"]


def test_bad_picks(cfg):
    assert wizard.save_step(cfg, "server", []) and wizard.save_step(cfg, "nope", [{"option": "x"}])
    assert pick(cfg, "server", "kodi") and "Token" in pick(cfg, "server", "plex", plex__url="http://p", plex__token="")
    assert wizard.save_step(cfg, "server", [{"option": "plex"}, {"option": "emby"}])
    # only the picked option's own fields can be written
    pick(cfg, "requests", "ombi", ombi__url="http://o", ombi__api_key="k", smtp__host="evil")
    assert cfg["smtp"]["host"] == "" and wizard.state(cfg)["picked"]["requests"] == "ombi"


def test_apps_multi(cfg):
    err = wizard.save_step(cfg, "apps", [
        {"option": "sonarr", "values": {"arr.sonarr_url": "http://s:8989", "arr.sonarr_api_key": "k"}},
        {"option": "romm", "values": {"romm.url": "http://r", "romm.api_token": "t"}}])
    assert err == "" and wizard.state(cfg)["picked"]["apps"] == ["sonarr", "romm"]
    ok = {e["id"] for e in wizard.state(cfg)["emails"] if e["ok"]}
    assert {"calendar", "digest"} <= ok and "requests" not in ok


def test_emails_on_and_off(cfg):
    assert wizard.save_emails(cfg, {"alerts": True})            # needs an address
    assert wizard.save_emails(cfg, {"alerts": True, "digest": True, "issues": True, "requests": False}, "me@x.test") == ""
    assert cfg["admin"] | {"enabled": True, "admin_emails": ["me@x.test"]} == cfg["admin"]
    assert cfg["digests"][0]["enabled"] and cfg["requests"]["enabled"]
    assert all(c.startswith("ISSUE_") for c in cfg["requests"]["notify_on"])
    wizard.save_emails(cfg, {"requests": True, "issues": False})
    assert cfg["requests"]["notify_on"] == wizard.REQUEST_DEFAULTS
    cfg["requests"]["notify_on"] = ["MEDIA_AVAILABLE"]          # a custom choice survives a re-run
    wizard.save_emails(cfg, {"requests": True})
    assert cfg["requests"]["notify_on"] == ["MEDIA_AVAILABLE"]
    wizard.save_emails(cfg, {"requests": False, "digest": False})
    assert not cfg["requests"]["enabled"] and not cfg["digests"][0]["enabled"]


def test_every_field_exists_in_config(cfg):
    for s in wizard.STEPS:
        for o in s.get("options") or [o for v in s.get("by_server", {}).values() for o in v]:
            for f in o["fields"]:
                section, key = f["path"].split(".")
                assert key in cfg[section], f["path"]


def test_watch_button_names_the_server(cfg, monkeypatch):
    monkeypatch.setattr(emailpreview.posters, "details", lambda *a, **k: {})
    server(cfg, "jellyfin")
    assert "Watch on Jellyfin" in emailpreview.render_sample(cfg, "request_MEDIA_AVAILABLE")[1]


def test_every_service_says_what_it_adds(cfg):
    from app import helpdocs, instances, unlocks
    from app.integrations import registry
    for sid in ("server", "requests", "apps"):
        for o in wizard._BY_ID[sid]["options"]:
            assert o["id"] == "none" or o["unlocks"], o["id"]
    for opts in wizard._BY_ID["history"]["by_server"].values():
        assert all(o["unlocks"] for o in opts if o["id"] != "none")
    assert set(registry.BY_KEY) <= set(unlocks.UNLOCKS)
    assert all(o["unlocks"] for opts in instances.ui(cfg)["options"].values() for o in opts)
    pick(cfg, "apps", "romm", romm__url="http://r", romm__api_token="t")
    html = helpdocs._services(cfg)
    assert html.count("connected</span>") == 1 and "<strong>RomM</strong> <span" in html
