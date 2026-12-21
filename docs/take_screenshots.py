"""Retake docs/screenshots with made-up data, on a throwaway config.

pip install playwright, then: python docs/take_screenshots.py [output folder]
Set CHROME=/path/to/chrome to use an installed browser.
"""
import copy
import os
import secrets
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["CONFIG_DIR"] = tempfile.mkdtemp()
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "docs", "screenshots")

import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from app import config, db, instances, themes, userdir  # noqa: E402
from app.main import app  # noqa: E402

NOW, PORT = time.time(), 8486
PEOPLE = [("Alex", 1), ("Casey", 6), ("Jamie", 61), ("Jordan", 0), ("Morgan", 12), ("Riley", 3), ("Sam", 0), ("Taylor", 33)]


def seed(server="plex", theme=themes.DEFAULT):
    c = copy.deepcopy(config.load())
    c["server_name"] = "Home Media"
    c["app"]["theme"] = theme
    c["email_theme"].update(zip(("accent", "bg", "card_bg"), themes.THEMES[theme][1:]))
    c["smtp"].update(host="smtp.example.com", from_email="media@example.com")
    c["media_server"].update(type=server, url="" if server == "plex" else "http://127.0.0.1:9", api_key="demo")
    c["plex"].update(url="http://127.0.0.1:9", token="demo")
    c["tautulli"].update(url="http://127.0.0.1:9", api_key="demo")
    c["overseerr"].update(url="http://127.0.0.1:9", api_key="demo", flavor="seerrng")
    c["arr"].update(sonarr_url="http://127.0.0.1:9", sonarr_api_key="demo", radarr_url="http://127.0.0.1:9",
                    radarr_api_key="demo", calendar_enabled=True)
    c["requests"].update(enabled=True, notify_on=["MEDIA_APPROVED", "MEDIA_AVAILABLE", "MEDIA_DECLINED", "ISSUE_CREATED",
                                                  "ISSUE_COMMENT", "ISSUE_RESOLVED", "SOFTWARE_AVAILABLE"])
    c["digests"][0]["enabled"] = True
    c["inactivity"]["enabled"] = True
    config.save(c)


def users(cfg):
    return [{"username": n.lower(), "friendly_name": n, "email": f"{n.lower()}@example.com", "email_source": "tautulli",
             "sources": ["tautulli", "overseerr"], "last_seen": NOW - d * 86400, "is_active": True, "digest_optout": False,
             "inactivity_optout": False, "calendar_optout": False} for n, d in PEOPLE]


def _session(title, user, player, decision, res, mbps, where, state, progress):
    return {"title": title, "user": user, "player": player, "decision": decision, "res": res, "quality": "Original",
            "mbps": mbps, "location": where, "state": state, "progress": progress, "thumb": "", "key": 1, "id": "1"}


def _req(i, title, kind, by, hours, status, media=""):
    return {"id": i, "title": title, "year": "2026", "type": kind, "seasons": "S1" if kind == "tv" else "", "by": by,
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - hours * 3600)), "poster": "", "status": status,
            "media_status": media}


PENDING = [_req(1, "Lantern Street", "movie", "Alex", 7, "pending"), _req(2, "Paper Kites", "tv", "Casey", 14, "pending")]
PANELS = {
    "activity": {"configured": True, "count": 3, "mbps": 52, "wan_mbps": 14, "direct": 1, "direct_stream": 1, "transcodes": 1, "sessions": [
        _session("Harbor Lights - S02E04 - Low Tide", "Sam", "Living Room (Roku)", "direct play", "4K", 38, "LAN", "playing", 42),
        _session("Tidewater", "Jordan", "iPhone (iOS)", "transcode", "720p", 4.2, "WAN", "playing", 71),
        _session("Copper Valley - S01E08 - The Assay", "Riley", "Chrome (Web)", "direct stream", "1080p", 9.8, "WAN", "paused", 15)]},
    "requests": {"configured": True, "counts": {"total": 214, "pending": 2, "processing": 3, "available": 198, "declined": 4},
                 "pending": PENDING, "recent": PENDING + [
                     _req(3, "The Last Cartographer", "movie", "Sam", 21, "approved"),
                     _req(4, "Glass Garden", "tv", "Jordan", 26, "approved", "available"),
                     _req(5, "Tidewater", "movie", "Riley", 30, "approved", "available"),
                     _req(6, "Saltwater Kings", "tv", "Taylor", 50, "approved")]},
    "upcoming": {"configured": True, "items": [{"when": "2026-12-22", "title": "Midnight Ledger - S01E03", "sub": "Double Entry", "kind": "tv", "has_file": False}]},
    "downloads": {"configured": True, "arrs": [{"name": "Sonarr", "queue": 3, "missing": 7, "problems": [], "error": "", "items": [
        {"title": "Copper Valley S01E09", "pct": 64, "status": "downloading", "eta": "6 min", "client": "SABnzbd", "health": "ok"}]}]},
    "storage": {"unraid": True, "free_h": "22.6 TB", "total_h": "84 TB", "used_pct": 73, "parity": None, "disks": []},
}


def m_get(page, path):
    """Status of a real API call, past the demo data route."""
    return page.context.request.get(f"http://127.0.0.1:{PORT}{path}").status


def main():
    userdir.get_users = users
    seed()
    for kind, name, subject, status in [
            ("digest", "14 subscribers", "New on Home Media this week", "sent"), ("request", "sam", "Now available! — Glass Garden", "sent"),
            ("follow", "3 followers", "Harbor Lights — S2E4 just landed", "sent"), ("welcome", "jamie", "Welcome to Home Media!", "sent"),
            ("issue", "riley", "Issue resolved — Tidewater", "sent"), ("inactivity", "taylor", "We miss you on Home Media!", "error")]:
        db.log_email(kind, name if " " in name else f"{name}@example.com", subject, status, "Mailbox unavailable" if status == "error" else "")
    db.kv_touch("webhook:overseerr")
    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    pw, base, errors = secrets.token_urlsafe(12), f"http://127.0.0.1:{PORT}", []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--no-sandbox", "--no-proxy-server"])
        g = b.new_page(viewport={"width": 1440, "height": 960})
        g.on("pageerror", lambda e: errors.append(f"{g.url}: {e}"))
        g.route("**/api/server/*", lambda r: r.fulfill(json={"ok": True, **PANELS.get(r.request.url.rsplit("/", 1)[1], {"configured": False})}))

        def shot(name, path, wait=500):
            r = g.goto(base + path)
            assert r is None or r.ok, (path, r.status)   # None: only the #hash changed
            g.wait_for_timeout(wait)
            g.screenshot(path=os.path.join(OUT, name + ".png"))

        g.goto(base)
        for field, v in (("username", "admin"), ("password", pw), ("confirm", pw)):
            g.fill(f"[name={field}]", v)
        g.click("button[type=submit]")
        g.wait_for_selector(".opt")
        shot("overview", "/")
        shot("server", "/server", 900)
        shot("emails", "/emails?e=request_ISSUE_COMMENT", 1500)
        shot("digests", "/digests")
        shot("users", "/users")
        shot("branding", "/settings#branding")
        shot("themes", "/settings#theme-picker")
        shot("help", "/help")
        shot("changelog", "/changelog")
        shot("settings", "/settings#tab-connections")
        shot("setup", "/welcome#step-1")
        g.goto("about:blank")
        shot("setup-look", "/welcome#step-6")
        for page in ("/archive", "/follows", "/stats", "/logs", "/security", "/settings"):
            assert g.goto(base + page).ok, page
        tiles = []
        for t in themes.THEMES:
            seed(theme=t)
            g.goto(base + "/")
            g.wait_for_timeout(250)
            path = os.path.join(tempfile.gettempdir(), f"theme-{t}.png")
            g.screenshot(path=path)
            tiles.append(path)
        # Pages must also hold up with a second server and request app, neither answering.
        seed()
        c = config.load()
        for body in ({"kind": "server", "option": "jellyfin", "history": "playback_reporting",
                      "values": {"media_server.url": "http://127.0.0.1:9", "media_server.api_key": "demo"}},
                     {"kind": "requests", "option": "ombi", "values": {"ombi.url": "http://127.0.0.1:9", "ombi.api_key": "demo"}},
                     {"kind": "app", "option": "sonarr", "values": {"arr.sonarr_url": "http://127.0.0.1:9", "arr.sonarr_api_key": "demo"}}):
            assert instances.save(c, body) == ""
        config.save(c)
        for page in ("/", "/server", "/users", "/stats", "/settings", "/help", "/digests", "/follows", "/emails", "/welcome"):
            assert g.goto(base + page).ok, page
        for panel in ("activity", "requests", "upcoming", "downloads", "libraries"):
            r = m_get(g, f"/api/server/{panel}")
            assert r < 500, (panel, r)
        c["instances"] = []
        config.save(c)
        seed(server="jellyfin")
        for page in ("/", "/server", "/users", "/stats", "/settings", "/help", "/digests", "/follows"):
            assert g.goto(base + page).ok, page
            left = [w for w in g.inner_text("main").split("\n") if "Tautulli" in w or "Overseerr" in w]
            if page not in ("/settings",) and left:
                print("jellyfin wording:", page, left[:4])
        seed()
        m = b.new_context(viewport={"width": 390, "height": 760}, device_scale_factor=2).new_page()
        m.goto(base + "/login")
        m.screenshot(path=os.path.join(OUT, "login-mobile.png"))
        b.close()
    print("page errors:", errors or "none")
    print("themes:", *tiles, sep="\n")


if __name__ == "__main__":
    main()
