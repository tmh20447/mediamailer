"""Pictures in emails: they show without Cloudinary, and never leak an address or key."""
import copy
import email
import io
import os
import re
import time

import httpx
import pytest
import respx
from PIL import Image

from app import artwork, config, db, mailer, posters
from app.integrations import extras
from app.jobs import digest

NOW = time.time()


def picture(size=(1000, 1500), kind="PNG"):
    out = io.BytesIO()
    Image.new("RGBA", size, (200, 30, 30, 255)).save(out, kind)
    return out.getvalue()


def iso(ago):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(NOW - ago * 86400))


@pytest.fixture
def cfg():
    db.conn().execute("DELETE FROM poster_cache")
    db.conn().commit()
    for f in os.listdir(artwork.ART_DIR) if os.path.isdir(artwork.ART_DIR) else []:
        os.remove(os.path.join(artwork.ART_DIR, f))
    c = copy.deepcopy(config.DEFAULTS)
    c["smtp"].update(host="mail", from_email="me@x.com", use_tls=False)
    return c


@pytest.mark.parametrize("url,ok", [
    ("https://image.tmdb.org/t/p/w500/a.jpg", True), ("http://image.tmdb.org/a.jpg", False), ("https://192.168.1.5/a.jpg", False),
    ("https://tower.local/a.jpg", False), ("https://tower/a.jpg", False), ("https://x.com/a?apikey=1", False), ("", False)])
def test_public(url, ok):
    assert artwork.is_public(url) is ok


@respx.mock
def test_digest_poster_is_attached(cfg, monkeypatch):
    cfg["plex"].update(url="http://p:32400", token="plex-secret")
    cfg["tautulli"].update(url="http://t:8181", api_key="taut-secret")
    fetched = []

    def reply(request):
        if request.url.params["cmd"] == "pms_image_proxy":
            fetched.append(request)
            return httpx.Response(200, content=picture())
        return httpx.Response(200, json={"response": {"result": "success", "data": {"recently_added": [
            {"rating_key": str(n), "media_type": "movie", "title": f"M{n}", "added_at": str(int(NOW)), "thumb": f"/library/metadata/{n}/thumb/1"}
            for n in range(5)]}}})
    respx.get(url__startswith="http://t:8181").mock(side_effect=reply)
    d = {**config.default_digest(), "sections": [{"type": "recently_added", "media": "movies", "limit": 2}]}
    _subject, html = digest.render_digest(cfg, d)
    names = re.findall(r'src="cid:(art-[0-9a-f]+\.jpg)"', html)
    assert len(names) == 2 and not re.search("secret|http://[tp]:", html)
    digest.render_digest(cfg, d)
    assert len(fetched) == 2        # only what the email shows, and only once
    sent = []

    class SMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def sendmail(self, _f, _t, msg): sent.append(msg)
    monkeypatch.setattr(mailer.smtplib, "SMTP", SMTP)
    assert mailer.send(cfg, "digest", "a@x.com", "s", html, queue=False)
    parts = [p for p in email.message_from_string(sent[0]).walk() if p.get_content_type() == "image/jpeg"]
    assert {p["Content-ID"] for p in parts} == {f"<{n}>" for n in names}
    data = parts[0].get_payload(decode=True)
    assert Image.open(io.BytesIO(data)).size == (240, 360) and len(data) < 30000


@respx.mock
def test_cloudinary_still_hosts_them(cfg):
    cfg["cloudinary"].update(cloud_name="c", api_key="k", api_secret="s")
    up = respx.post("https://api.cloudinary.com/v1_1/c/image/upload")
    up.respond(200, json={"secure_url": "https://res.cloudinary.com/c/x.jpg"})
    assert artwork.src(cfg, "a", picture) == "https://res.cloudinary.com/c/x.jpg"
    up.respond(500)
    assert artwork.src(cfg, "b", picture).startswith("cid:art-")


def test_a_login_page_is_not_a_picture(cfg):
    assert artwork.src(cfg, "x", lambda: b"<html>Sign in</html>") == ""


@respx.mock
def test_every_app_with_covers(cfg):
    img = {"content": picture((300, 450))}
    respx.get("http://g/api/v1/app/books/recently-added").respond(200, json=[{"id": 5, "title": "G", "addedOn": iso(1)}])
    respx.post("http://g/api/v1/auth/login").respond(200, json={"accessToken": "jwt"})
    respx.get("http://g/api/v1/media/book/5/cover", headers={"Authorization": "Bearer jwt"}).respond(200, **img)
    respx.get("http://k/api/v1/series/new").respond(200, json={"content": [{"id": "s1", "name": "K", "created": iso(1)}]})
    respx.get("http://k/api/v1/series/s1/thumbnail", headers={"X-API-Key": "k"}).respond(200, **img)
    respx.get("http://c/lib/ajax/search").respond(200, json={"book_ids": [1]})
    respx.get("http://c/lib/ajax/books").respond(200, json={"1": {"title": "C", "timestamp": iso(1), "cover": "/lib/get/cover/1/L"}})
    respx.get("http://c/lib/get/cover/1/L").respond(200, **img)
    respx.get("http://w/cw/opds/new").respond(200, text='<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>W</title><updated>' + iso(1)
                                              + '</updated><link href="/cw/opds/cover/9" rel="http://opds-spec.org/image"/></entry></feed>')
    respx.get("http://w/cw/opds/cover/9").respond(200, **img)
    respx.get("http://n/rest/getAlbumList2").respond(200, json={"subsonic-response": {"status": "ok", "albumList2": {"album": [
        {"name": "N", "created": iso(1), "coverArt": "al-1"}]}}})
    respx.get("http://n/rest/getCoverArt").respond(200, **img)
    respx.get("http://m/api/roms").respond(200, json={"items": [
        {"id": 1, "name": "Homebrew", "created_at": iso(1), "url_cover": "", "path_cover_large": "/assets/romm/resources/roms/1/big.png?ts=1"}]})
    respx.get("http://m/assets/romm/resources/roms/1/big.png").respond(200, **img)
    for c in (extras.Grimmory("http://g", "u", "p"), extras.Komga("http://k", "k"), extras.Calibre("http://c/lib", "", ""),
              extras.CalibreWeb("http://w/cw", "u", "p"), extras.Navidrome("http://n", "u", "p"), extras.RomM("http://m", "t")):
        (row,) = c.recently_added(7)
        assert artwork.cover(cfg, row).startswith("cid:art-"), c.label


@respx.mock
def test_books_digest_without_a_media_server(cfg):
    cfg["media_server"]["type"] = "none"
    cfg["audiobookshelf"].update(url="http://abs", api_token="abs-secret")
    respx.get("http://abs/api/libraries").respond(200, json={"libraries": [{"id": "l1", "name": "Books", "mediaType": "book"}]})
    respx.get("http://abs/api/libraries/l1/items").respond(200, json={"results": [
        {"id": "b1", "addedAt": int(NOW * 1000), "media": {"metadata": {"title": "Book", "authorName": "Ann"}}}]})
    cover = respx.get("http://abs/api/items/b1/cover", headers={"Authorization": "Bearer abs-secret"}).respond(200, content=picture())
    d = {**config.default_digest(), "sections": [{"type": "books", "limit": 5}, {"type": "recently_added"}]}
    _s, html = digest.render_digest(cfg, d)
    assert cover.called and "cid:art-" in html and "abs-secret" not in html and "http://abs" not in html


@respx.mock
def test_request_posters(cfg):
    public = "https://image.tmdb.org/t/p/w500/a.jpg"
    assert posters.cdn(cfg, public) == public and posters.cdn(cfg, "") == ""
    cfg["overseerr"]["url"] = "http://seerr:5055"
    respx.get("http://seerr:5055/art/1.jpg").respond(200, content=picture())
    assert posters.cdn(cfg, "/art/1.jpg").startswith("cid:art-")
