"""Every SeerrNG notification type reaches the right people (no network).

Run: pip install pytest respx && pytest tests/test_seerr_notifications.py
"""
import copy
import time
from datetime import datetime, timezone

import httpx
import pytest
import respx

from app import config, db, emailmeta, emailpreview, i18n, mailer
from app.jobs import requests_notify as rn

SEERR = "http://seerr.test"
ALL = [s[0] for s in emailmeta.REQUEST_STATUSES]


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(db._local, "conn", None, raising=False)
    if hasattr(db, "init"):
        db.init()
    c = copy.deepcopy(config.DEFAULTS)
    c["requests"].update(enabled=True, notify_on=list(ALL))
    c["overseerr"].update(url=SEERR, api_key="k")
    c["admin"]["admin_emails"] = ["admin@x.test"]
    return c


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(mailer, "send", lambda cfg, kind, to, subject, html, bcc=None, queue=True:
                        out.append((kind, to, subject, html)) or True)
    monkeypatch.setattr(rn.posters, "details", lambda *a, **k: {})
    monkeypatch.setattr(rn.userdir, "get_users", lambda cfg: [])
    return out


def media(ntype, **kw):
    return {"notification_type": ntype, "subject": "Dune (2021)", "message": "Plot.",
            "media": {"media_type": "movie", "tmdbId": "438631"},
            "request": {"request_id": "7", "requestedBy_email": "alex@x.test",
                        "requestedBy_username": "alex"}, **kw}


def issue(ntype, by=None, reporter="alex@x.test"):
    p = {"notification_type": ntype, "subject": "Dune (2021)", "message": "No sound",
         "media": {"media_type": "movie", "tmdbId": "438631"}, "request": None,
         "issue": {"issue_id": "3", "issue_type": "AUDIO", "reportedBy_email": reporter,
                   "reportedBy_username": "alex"}}
    if by:
        p["comment"] = {"comment_message": "Fixed <now>", "commentedBy_email": by, "commentedBy_username": "sam"}
    return p


@respx.mock
@pytest.mark.parametrize("ntype", [c for c in ALL if c.startswith("MEDIA_")])
def test_media_types_go_to_requester(cfg, sent, ntype):
    respx.get(f"{SEERR}/api/v1/request/7").mock(return_value=httpx.Response(200, json={"isAutoRequest": False}))
    assert rn.handle_webhook(cfg, media(ntype))["sent"]
    assert [s[:2] for s in sent] == [("request", "alex@x.test")]
    assert f"{SEERR}/movie/438631" in sent[0][3]


@respx.mock
def test_auto_request_replaces_pending_email(cfg, sent):
    route = respx.get(f"{SEERR}/api/v1/request/7").mock(return_value=httpx.Response(200, json={"isAutoRequest": True}))
    rn.handle_webhook(cfg, media("MEDIA_PENDING"))
    assert sent[0][2].startswith("Requested for you") and len(sent) == 1
    cfg["requests"]["notify_on"].remove("MEDIA_AUTO_REQUESTED")
    rn.handle_webhook(cfg, media("MEDIA_PENDING"))
    assert sent[1][2].startswith("Request received") and route.call_count == 1


@respx.mock
def test_auto_lookup_failure_still_sends(cfg, sent):
    respx.get(f"{SEERR}/api/v1/request/7").mock(return_value=httpx.Response(500))
    rn.handle_webhook(cfg, media("MEDIA_PENDING"))
    assert sent[0][2].startswith("Request received")


def test_book_and_4k(cfg, sent):
    rn.handle_webhook(cfg, media("MEDIA_AVAILABLE", event="4K Book Now Available",
                                 media={"media_type": "book", "tmdbId": ""}))
    assert f"{SEERR}/requests" in sent[0][3] and "View request" in sent[0][3] and "4K" in sent[0][3]


@pytest.mark.parametrize("ntype,by,expected", [
    ("ISSUE_CREATED", None, ["admin@x.test"]),
    ("ISSUE_COMMENT", "admin@x.test", ["alex@x.test"]),
    ("ISSUE_COMMENT", "Alex@x.test", ["admin@x.test"]),
    ("ISSUE_RESOLVED", None, ["alex@x.test", "admin@x.test"]),
    ("ISSUE_REOPENED", None, ["alex@x.test", "admin@x.test"]),
])
def test_issue_recipients(cfg, sent, ntype, by, expected):
    rn.handle_webhook(cfg, issue(ntype, by))
    assert [s[1] for s in sent] == expected
    assert f"{SEERR}/issues/3" in sent[0][3]
    assert ("Fixed &lt;now&gt;" if by else "No sound") in sent[0][3]


def test_issue_admin_copies_off(cfg, sent):
    cfg["requests"]["admin_copies"] = False
    assert "skipped" in rn.handle_webhook(cfg, issue("ISSUE_CREATED"))
    rn.handle_webhook(cfg, issue("ISSUE_RESOLVED"))
    assert [s[1] for s in sent] == ["alex@x.test"]


@respx.mock
def test_software_lifecycle(cfg, sent):
    state = {"status": "pending", "attempt": 0, "updatedAt": None}

    def rows(request):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return httpx.Response(200, json={"pageInfo": {"page": 1, "pages": 1}, "results": [
            {"status": state["status"], "request": {
                "id": 5, "title": "Hollow Knight", "attempt": state["attempt"], "coverUrl": None,
                "platform": {"name": "Switch"}, "updatedAt": state["updatedAt"] or now,
                "requestedBy": {"id": 2, "displayName": "Alex"}}}]})
    respx.get(f"{SEERR}/api/v1/request/software/status").mock(side_effect=rows)
    respx.get(f"{SEERR}/api/v1/user").mock(return_value=httpx.Response(200, json={
        "pageInfo": {"results": 1}, "results": [{"id": 2, "email": "alex@x.test"}]}))
    assert rn.software_check(cfg)["baseline"] and not sent      # first run stays quiet

    def step(status, attempt=0):
        sent.clear()
        state.update(status=status, attempt=attempt)
        rn.software_check(cfg)
        rn.software_check(cfg)                                   # never twice
        return [(s[1], s[2].split(" — ")[0]) for s in sent]
    assert step("approved") == [("alex@x.test", "Game request approved!")]
    assert step("downloading") == []
    assert step("failed") == [("alex@x.test", "Game request failed"), ("admin@x.test", "Game request failed")]
    assert step("searching", 1) == [("alex@x.test", "Game request approved!")]
    assert step("available", 1) == [("alex@x.test", "Your game is ready!")]
    assert step("declined", 2) == [("alex@x.test", "Game request declined")]
    state["updatedAt"] = datetime.fromtimestamp(time.time() - 9 * 86400, timezone.utc).isoformat()
    assert step("pending", 3) == []                              # old rows are ignored


@respx.mock
def test_software_on_other_seerr_versions(cfg, sent):
    respx.get(f"{SEERR}/api/v1/request/software/status").mock(return_value=httpx.Response(404))
    assert rn.software_check(cfg)["checked"] == 0


@pytest.mark.parametrize("code", ALL)
def test_every_type_has_preview_and_translations(cfg, code, monkeypatch):
    monkeypatch.setattr(emailpreview.posters, "details", lambda *a, **k: {})
    subject, html = emailpreview.render_sample(cfg, f"request_{code}")
    assert "{" not in subject and "{user}" not in html and "{media_title}" not in html
    s = next(x for x in emailmeta.REQUEST_STATUSES if x[0] == code)
    for text in (s[2], s[3]):
        assert set(i18n._T.get(text, {})) == {"es", "de", "fr"}, text


@pytest.mark.parametrize("flavor", ["", "seerr", "seerrng", "overseerr", "jellyseerr"])
def test_no_seerr_app_is_locked_out(flavor):
    """The picked name never switches anything off."""
    import copy
    from app import config, instances, wizard
    c = copy.deepcopy(config.DEFAULTS)
    c["overseerr"].update(url="http://s", api_key="k", flavor=flavor)
    assert instances.request_client(c).configured
    assert {e["id"] for e in wizard.state(c)["emails"] if e["ok"]} >= {"requests", "issues", "games"}
