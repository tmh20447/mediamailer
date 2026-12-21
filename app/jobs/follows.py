"""Followed-show notifications: email a user when a new episode of a show they
follow lands on the server (polls Tautulli recently-added). Optionally syncs
the server owner's Plex watchlist into follows."""
import time

import httpx

from .. import db, emailmeta, mailer, userdir
from ..integrations.tautulli import Tautulli
from . import books


def sync_watchlist(cfg: dict) -> int:
    """Auto-follow shows on the server owner's Plex watchlist (plex.tv only
    exposes the owner's watchlist — friends' watchlists need their tokens)."""
    fc = cfg["follows"]
    token = cfg["plex"]["token"]
    target = (fc.get("watchlist_user") or "").strip()
    if not (fc.get("watchlist_autofollow") and token and target):
        return 0
    try:
        r = httpx.get(
            "https://discover.provider.plex.tv/library/sections/watchlist/all",
            headers={"X-Plex-Token": token, "Accept": "application/json"},
            params={"type": 2},  # shows
            timeout=20)
        r.raise_for_status()
        items = r.json().get("MediaContainer", {}).get("Metadata", []) or []
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Watchlist sync failed: {e}")
        return 0
    existing = {(f["username"].lower(), f["show_title"].lower())
                for f in db.follows_all()}
    added = 0
    for it in items:
        title = (it.get("title") or "").strip()
        if title and (target.lower(), title.lower()) not in existing:
            db.follow_add(target, title)
            added += 1
    if added:
        db.applog("info", f"Watchlist sync: auto-followed {added} shows for {target}")
    return added


def run(cfg: dict) -> dict:
    if not cfg["follows"]["enabled"]:
        return {"skipped": True}
    sync_watchlist(cfg)
    follows = db.follows_all()
    if not follows:
        return {"skipped": "no follows"}
    from .. import media
    t = media.source(cfg)
    if not t.configured:
        return {"error": "No media source configured"}
    try:
        recent = t.recently_added(count=60)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}

    by_show: dict[str, list[dict]] = {}
    for f in follows:
        by_show.setdefault(f["show_title"].strip().lower(), []).append(dict(f))

    emails_by_user = userdir.by_name(cfg)
    server_name = cfg.get("server_name", "Media Server")
    sent = 0

    for it in recent:
        if it.get("media_type") not in ("episode", "season"):
            continue
        if float(it.get("added_at") or 0) < float(it.get("_since") or 0):
            continue    # was already on this server when it was connected: not new
        show = (it.get("grandparent_title") or it.get("parent_title") or "").strip()
        watchers = by_show.get(show.lower())
        if not watchers:
            continue
        s_num = it.get("parent_media_index")
        e_num = it.get("media_index")
        ep_label = f"S{s_num}E{e_num}" if s_num and e_num else "New content"
        key_base = f"{show}:{ep_label}:{it.get('rating_key')}"

        for f in watchers:
            uname = f["username"]
            key = f"{uname}:{key_base}"
            if db.was_notified("follow", key):
                continue
            u = emails_by_user.get(uname)
            if not u or not u["email"]:
                db.mark_notified("follow", key)
                continue
            tvars = dict(friendly_name=u["friendly_name"], show=show,
                         ep_label=ep_label, ep_title=it.get("title") or "")
            html = mailer.render(
                "new_episode.html", server_name=server_name,
                theme=emailmeta.theme_for(cfg, "new_episode"),
                friendly_name=u["friendly_name"], show=show,
                ep_label=ep_label, ep_title=it.get("title") or "",
                title=emailmeta.text(cfg, "new_episode", "title", **tvars),
                body=emailmeta.text(cfg, "new_episode", "body", **tvars),
                summary=(it.get("summary") or "")[:250],
                footer_note=f"You follow {show} — manage follows with your server admin.")
            if mailer.send(cfg, "follow", u["email"],
                           emailmeta.text(cfg, "new_episode", "subject", **tvars),
                           html):
                sent += 1
            db.mark_notified("follow", key)

    if sent:
        db.applog("info", f"Follow notifications sent: {sent}")
    return {"sent": sent}


# ---------------------------------------------------------------- author follows

AUTHOR_PREFIX = "author:"


def author_follows() -> list[dict]:
    """Follows rows that track an author rather than a show.

    Author follows reuse the existing `follows` table with an "author:" prefix
    on show_title, so no schema migration is needed on a live database.
    """
    return [dict(f) for f in db.follows_all()
            if (f["show_title"] or "").lower().startswith(AUTHOR_PREFIX)]


def run_authors(cfg: dict) -> dict:
    """Email users when an author they follow gets a new book in Bindery."""
    if not cfg.get("books", {}).get("follow_alerts", False):
        return {"skipped": True}
    rows = author_follows()
    if not rows:
        return {"skipped": "no author follows"}

    lookback = time.time() - 30 * 86400
    emails_by_user = userdir.by_name(cfg)
    server_name = cfg.get("server_name", "Media Server")
    sent = 0

    by_author: dict[str, list[dict]] = {}
    for f in rows:
        name = f["show_title"][len(AUTHOR_PREFIX):].strip()
        if name:
            by_author.setdefault(name, []).append(f)

    for author, watchers in by_author.items():
        try:
            new_books = books.new_books_for_author(cfg, author, lookback)
        except Exception:
            continue
        for b in new_books:
            key_base = f"{author}:{b['title']}"
            for f in watchers:
                uname = f["username"]
                key = f"{uname}:book:{key_base}"
                if db.was_notified("follow", key):
                    continue
                u = emails_by_user.get(uname)
                if not u or not u["email"]:
                    db.mark_notified("follow", key)
                    continue
                tvars = dict(friendly_name=u["friendly_name"], author=author,
                             book=b["title"])
                html = mailer.render(
                    "new_book.html", server_name=server_name,
                    theme=emailmeta.theme_for(cfg, "new_book"),
                    friendly_name=u["friendly_name"],
                    book_title=b["title"], author=author,
                    title=emailmeta.text(cfg, "new_book", "title", **tvars),
                    body=emailmeta.text(cfg, "new_book", "body", **tvars),
                    footer_note=f"You follow {author} — manage follows with your server admin.")
                if mailer.send(cfg, "follow", u["email"],
                               emailmeta.text(cfg, "new_book", "subject", **tvars), html):
                    sent += 1
                db.mark_notified("follow", key)

    if sent:
        db.applog("info", f"Author follow notifications sent: {sent}")
    return {"sent": sent}
