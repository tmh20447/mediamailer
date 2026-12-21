"""Themes, wording that follows the connected services, Help and What's new."""
import copy
import re

import pytest

from app import changelog, config, emailmeta, helpdocs, i18n, mailer, themes, wizard
from app.names import names

OLD_WELCOME = ("You've been given access to {server_name}. Download the Plex app on your TV, phone, or computer, "
               "sign in, and start watching. Want something we don't have? Use the request site and it'll show up automatically.")


@pytest.fixture
def cfg():
    c = copy.deepcopy(config.DEFAULTS)
    c["digests"] = [config.default_digest()]
    return c


def connect(c, server="", requests=""):
    if server:
        c["media_server"].update(type=server, url="http://s", api_key="k")
        c["plex"]["token"] = "t" if server == "plex" else ""
    if requests == "ombi":
        c["ombi"]["url"] = "http://o"
    elif requests:
        c["overseerr"].update(url="http://r", flavor=requests)


@pytest.mark.parametrize("server,req,has,lacks", [
    ("", "", [], ["app on your", "ask for it"]),
    ("jellyfin", "", ["Download the Jellyfin app"], ["Plex", "ask for it"]),
    ("emby", "seerrng", ["Download the Emby app", "ask for it on SeerrNG"], ["Plex"]),
    ("plex", "ombi", ["Download the Plex app", "ask for it on Ombi"], []),
])
def test_welcome_names_what_is_set_up(cfg, server, req, has, lacks):
    connect(cfg, server, req)
    for lang in i18n.LANGUAGES:
        cfg["language"] = lang
        out = emailmeta.text(cfg, "welcome", "message")
        assert "{" not in out and out
        if lang == "en":
            assert all(h in out for h in has) and not any(x in out for x in lacks)
        elif server:
            assert names(cfg)["server"] in out


def test_saved_old_default_counts_as_default(cfg):
    connect(cfg, "jellyfin")
    cfg["welcome"]["message"] = OLD_WELCOME
    assert not emailmeta.is_customized(cfg, "welcome", "message")
    assert "Jellyfin app" in emailmeta.text(cfg, "welcome", "message")
    cfg["welcome"]["message"] = "Hi! Use {media_app} and {request_app}. Plex rules."
    assert emailmeta.text(cfg, "welcome", "message") == "Hi! Use Jellyfin and your request app. Plex rules."


def test_no_plex_wording_without_plex(cfg):
    from app import emailpreview
    connect(cfg, "jellyfin", "seerr")
    emailpreview.posters.details = lambda *a, **k: {}
    cfg["server_name"] = "Den"
    for e in emailmeta.CATALOG:
        subject, html = emailpreview.render_sample(cfg, e["id"])
        assert "Plex" not in subject + html and "Overseerr" not in html, e["id"]


def _contrast(a, b):
    def lum(h):
        v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
        return .2126 * r + .7152 * g + .0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)


@pytest.mark.parametrize("tid", list(themes.THEMES))
def test_theme_is_readable(tid):
    v = dict(re.findall(r"--([a-z0-9-]+):(#[0-9a-f]{6})", themes.css(tid)))
    assert _contrast(v["accent"], v["accent-ink"]) >= 4.4        # button text
    assert _contrast(v["accent2"], v["panel"]) >= 4.5            # links
    assert _contrast("#a3a3a3", v["raise"]) >= 4.5               # muted text


def test_default_look_is_oled_silver(cfg):
    t = themes.THEMES[themes.DEFAULT]
    assert cfg["app"]["theme"] == themes.DEFAULT
    assert (cfg["email_theme"]["accent"], cfg["email_theme"]["bg"], cfg["email_theme"]["card_bg"]) == t[1:]
    html = mailer.render("request.html", server_name="S", theme=cfg["email_theme"], headline="H", media_title="M",
                         status_label="H", badge_color="", media_url="http://x")
    assert "#111827" not in html.replace("color:#111827", "") and "6366f1" not in html


def test_wizard_theme_sets_app_and_emails(cfg):
    assert wizard.save_step(cfg, "look", [{"option": "emby"}]) == ""
    assert cfg["app"]["theme"] == "emby" and cfg["email_theme"]["accent"] == "#52b54b"
    assert "#52b54b" in wizard.state(cfg)["css"]


def test_changelog_is_parsed_and_escaped(tmp_path):
    rels = changelog.releases()
    assert {"1.9.0", "1.8.0"} <= {r["version"] for r in rels} and rels[-1]["version"] == "0.1.0" and rels[-1]["intro"]
    assert all(r["groups"] or r["intro"] for r in rels) and any(i["sub"] for r in rels for g in r["groups"] for i in g["items"])
    p = tmp_path / "c.md"
    p.write_text("## [9.0.0]\n- **a** `<b>` <script>\n  - [l](https://x.test)\n")
    item = changelog.releases(str(p))[0]["groups"][0]["items"][0]
    assert item["html"] == "<strong>a</strong> <code>&lt;b&gt;</code> &lt;script&gt;" and 'href="https://x.test"' in item["sub"][0]
    assert changelog.releases(str(tmp_path / "none.md")) == []


def test_stats_page_survives_unreachable_history(cfg, tmp_path, monkeypatch):
    from starlette.requests import Request

    from app import db, main
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(db._local, "conn", None, raising=False)
    connect(cfg, "plex")
    cfg["tautulli"].update(url="http://127.0.0.1:9", api_key="k")
    monkeypatch.setattr(config, "load", lambda: cfg)
    monkeypatch.setattr(main.auth, "current_user", lambda r: "admin")
    req = Request({"type": "http", "method": "GET", "path": "/stats", "headers": [], "query_string": b"", "app": main.app})
    assert "isn't answering" in main.stats_page(req).body.decode()


def test_help_follows_the_setup(cfg):
    connect(cfg, "jellyfin", "ombi")
    text = str(helpdocs.guide(cfg)) + str(helpdocs.faq(cfg))
    assert "/webhook/ombi" in text and "Playback Reporting" in text and "Tautulli" not in text and "SeerrNG doesn't share" not in text
    assert [g["done"] for g in helpdocs.guide(cfg)][:3] == [True, True, True]


def test_popup_after_an_update():
    """Each person sees every version they missed, once; a new install sees nothing."""
    import os
    from fastapi.testclient import TestClient
    from app import auth, changelog, db, main
    if os.path.exists(auth.AUTH_PATH):
        os.remove(auth.AUTH_PATH)
    c = TestClient(main.app)
    c.post("/setup", data={"username": "tester", "password": "long-enough-1", "confirm": "long-enough-1"})
    rels = changelog.releases()
    popup = lambda path="/": 'id="news"' in c.get(path).text  # noqa: E731
    assert not popup()
    db.poster_set("seen_version:tester", rels[2]["version"])
    assert [r["version"] for r in changelog.unseen("tester")] == [r["version"] for r in rels[:2]]
    assert "2 versions since you last looked" in c.get("/").text and not popup("/welcome")
    assert popup(), "it stays until dismissed"
    assert c.post("/api/whats-new/seen").json()["ok"] and not popup()
    db.conn().execute("DELETE FROM poster_cache WHERE key LIKE 'seen_version:%'")
    db.conn().commit()
    assert [r["version"] for r in changelog.unseen("tester")] == [rels[0]["version"]]    # updated from before this existed
    c.get("/changelog")
    assert not popup()
    os.remove(auth.AUTH_PATH)
