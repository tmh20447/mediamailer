"""Digest job: multiple schedules, designable sections, Tautulli stats import,
Cloudinary-hosted posters, per-user preference links, newsletter archive."""
import hashlib
import os
import time

import httpx

from .. import auth, db, mailer, media, userdir
from ..integrations.cloudinary import Cloudinary
from ..integrations.multi import image_request
from ..integrations.shelfarr import Shelfarr
from . import books
from .. import media as msrc
from ..integrations.tautulli import Tautulli

NEWSLETTER_DIR = os.path.join(os.environ.get("CONFIG_DIR", "/config"), "newsletters")


def poster_resolver(cfg: dict, t: Tautulli):
    """Returns thumb -> public CDN URL via Cloudinary (cached).

    SECURITY: never emits Tautulli proxy URLs — they embed the Tautulli API
    key, which must not appear in emails. No Cloudinary = no posters.
    """
    c = cfg.get("cloudinary", {})
    cl = Cloudinary(c.get("cloud_name", ""), c.get("api_key", ""), c.get("api_secret", ""))

    if not cl.configured:
        db.applog("warn", "Posters skipped: Cloudinary not configured (Settings → Connections). "
                          "Tautulli URLs are never used in emails because they contain the API key.")
        return lambda thumb: ""

    def resolve(thumb: str) -> str:
        if not thumb:
            return ""
        key = hashlib.sha1(thumb.encode()).hexdigest()[:20]
        cached = db.poster_get("cl:" + key)
        if cached:
            return cached
        try:
            url, headers = image_request(t, thumb)
            r = httpx.get(url, headers=headers, timeout=25)
            r.raise_for_status()
            url = cl.upload(r.content, f"mediamailer/{key}")
            if url:
                db.poster_set("cl:" + key, url)
                return url
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Cloudinary poster upload failed: {e}")
        return ""  # omit rather than leak a keyed LAN URL

    return resolve

TYPE_LABELS = {"movie": "Movies", "show": "TV Shows", "season": "TV Shows",
               "episode": "TV Shows", "artist": "Music", "album": "Music", "track": "Music"}
MEDIA_FILTERS = {
    "all": None,
    "movies": {"movie"},
    "tv": {"show", "season", "episode"},
    "music": {"artist", "album", "track"},
}
STAT_TITLES = {
    "top_movies": "Most Watched Movies",
    "top_tv": "Most Watched Shows",
    "top_music": "Most Played Artists",
    "top_users": "Top Users",
    "top_platforms": "Top Platforms",
    "most_concurrent": "Peak Concurrent Streams",
    "other_stats": "Other Stats",
}
NUMBERLESS_STATS = {"top_movies", "top_tv", "top_music", "top_users", "top_platforms"}


def _recently_added_groups(t: Tautulli, d: dict, media: str, limit: int = 10,
                           poster=None) -> list[dict]:
    poster = poster or t.image_url
    lookback = d["lookback_days"] * 86400
    cutoff = time.time() - lookback
    exclude = {s.lower() for s in d.get("libraries_exclude", [])}
    include_posters = d.get("include_posters", True)
    allowed = MEDIA_FILTERS.get(media)

    items = t.recently_added(count=100)
    grouped: dict[str, dict] = {}
    seen_keys = set()

    for it in items:
        try:
            added_at = float(it.get("added_at") or 0)
        except (TypeError, ValueError):
            added_at = 0
        if added_at < cutoff:
            continue
        if (it.get("library_name") or "").lower() in exclude:
            continue
        mtype = it.get("media_type", "movie")
        if allowed is not None and mtype not in allowed:
            continue
        label = TYPE_LABELS.get(mtype, "Other")

        if mtype in ("episode", "season"):
            title = it.get("grandparent_title") or it.get("parent_title") or it.get("title")
            key = ("show", title)
            if key in seen_keys:
                for entry in grouped.get(label, {"entries": []})["entries"]:
                    if entry["title"] == title and entry.get("_count") is not None:
                        entry["_count"] += 1
                        entry["subtitle"] = f"{entry['_count']} new episodes"
                continue
            seen_keys.add(key)
            subtitle = "New episodes"
            if mtype == "episode":
                s, e = it.get("parent_media_index"), it.get("media_index")
                subtitle = f"S{s}E{e} added" if s and e else "New episode"
            entry = {
                "title": title, "year": it.get("year"),
                "subtitle": subtitle, "_count": 1,
                "summary": (it.get("summary") or "")[:220],
                "poster": poster(it.get("grandparent_thumb") or it.get("thumb", "")) if include_posters else None,
            }
        else:
            key = (mtype, it.get("rating_key"))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            entry = {
                "title": it.get("title"), "year": it.get("year"),
                "subtitle": it.get("library_name"),
                "summary": (it.get("summary") or "")[:220],
                "poster": poster(it.get("thumb", "")) if include_posters else None,
            }
        grouped.setdefault(label, {"title": label, "entries": []})["entries"].append(entry)

    order = ["Movies", "TV Shows", "Music", "Other"]
    out = []
    for k in order:
        if k not in grouped:
            continue
        g = grouped[k]
        g["total"] = len(g["entries"])
        if limit and g["total"] > limit:
            g["entries"] = g["entries"][:limit]
            g["more"] = g["total"] - limit
        else:
            g["more"] = 0
        out.append(g)
    return out


def _other_stats(cfg: dict, t: Tautulli, d: dict) -> list[dict]:
    """Requests this week (Overseerr) + items added this week (Tautulli)."""
    import datetime

    from ..instances import request_client
    rows = []
    lookback_days = d.get("lookback_days", 7)
    cutoff_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=lookback_days)

    o = request_client(cfg)
    if o.configured:
        try:
            data = o._get("/request", take=100, sort="added")
            n = 0
            for r in data.get("results", []):
                created = (r.get("createdAt") or "")[:19]
                try:
                    dt = datetime.datetime.fromisoformat(created).replace(
                        tzinfo=datetime.timezone.utc)
                    if dt >= cutoff_dt:
                        n += 1
                except ValueError:
                    pass
            rows.append({"name": "Requests this week", "plays": n})
        except Exception:
            pass

    try:
        cutoff = time.time() - lookback_days * 86400
        added = sum(1 for it in t.recently_added(count=100)
                    if float(it.get("added_at") or 0) >= cutoff)
        rows.append({"name": "Items added this week", "plays": added})
    except Exception:
        pass

    # Library totals: every movie/show library (Movies, TV Shows, Anime, ...)
    try:
        for lib in t.libraries():
            if lib.get("section_type") in ("movie", "show"):
                name = lib.get("section_name", "?")
                try:
                    count = int(lib.get("count") or 0)
                except (TypeError, ValueError):
                    count = 0
                rows.append({"name": f"Total {name}", "plays": f"{count:,}"})
    except Exception:
        pass
    return rows


def _stats_blocks(cfg: dict, t: Tautulli, d: dict, wanted: list[str]) -> list[dict]:
    try:
        stats = t._cmd("get_home_stats", time_range=d["lookback_days"],
                       stats_count=5) or []
    except Exception:
        stats = []
    by_id = {s.get("stat_id"): s for s in stats if isinstance(s, dict)}
    blocks = []
    for sid in wanted:
        if sid == "other_stats":
            rows = _other_stats(cfg, t, d)
            if rows:
                blocks.append({"title": STAT_TITLES[sid], "rows": rows, "ranked": False})
            continue
        s = by_id.get(sid)
        if not s:
            continue
        rows = []
        for r in (s.get("rows") or [])[:5]:
            if sid == "top_users":
                name = r.get("friendly_name") or r.get("user") or "—"
            elif sid == "top_platforms":
                name = r.get("platform") or "—"
            else:
                name = r.get("title") or r.get("friendly_name") or "—"
            plays = "" if sid in NUMBERLESS_STATS else (r.get("total_plays") or r.get("count") or 0)
            rows.append({"name": name, "plays": plays})
        if rows:
            blocks.append({"title": STAT_TITLES.get(sid, sid), "rows": rows,
                           "ranked": sid != "most_concurrent"})
    return blocks


def _library_totals(t: Tautulli) -> list[dict]:
    out = []
    try:
        for lib in t.libraries():
            stype = lib.get("section_type")
            name = lib.get("section_name", "?")
            if stype == "movie":
                detail = f"{int(lib.get('count') or 0):,} movies"
            elif stype == "show":
                detail = (f"{int(lib.get('count') or 0):,} shows · "
                          f"{int(lib.get('child_count') or 0):,} episodes")
            elif stype == "artist":
                detail = (f"{int(lib.get('count') or 0):,} artists · "
                          f"{int(lib.get('child_count') or 0):,} tracks")
            else:
                detail = f"{int(lib.get('count') or 0):,} items"
            out.append({"name": name, "detail": detail})
    except Exception:
        pass
    return out


def _book_groups(cfg: dict, d: dict, limit: int = 10) -> list[dict]:
    """Books fulfilled through Shelfarr inside the digest lookback window."""
    from ..instances import views
    cutoff = time.time() - int(d.get("lookback_days", 7) or 7) * 86400
    rows = []
    for _i, _n, c in views(cfg, "app", ["shelfarr"]):
        s = Shelfarr(c["shelfarr"].get("url", ""), c["shelfarr"].get("api_token", ""))
        if s.configured:
            try:
                rows += s.completed_since(cutoff, limit=200)
            except Exception:
                pass
    if not rows:
        return []
    entries = []
    for r in rows:
        b = r.get("book") or {}
        bits = [x for x in (b.get("author"),
                            b.get("book_type_label") or b.get("book_type")) if x]
        entries.append({
            "title": b.get("title") or "Unknown title",
            "year": None,
            "subtitle": " \u2022 ".join(bits) or "New book",
            "summary": "",
            "poster": None,
        })
    return _group("Requested & delivered", entries, limit)


def _group(title: str, entries: list[dict], limit: int) -> list[dict]:
    """Wrap entries in the digest's group envelope, trimming to `limit`."""
    if not entries:
        return []
    total = len(entries)
    more = 0
    if limit and total > limit:
        entries = entries[:limit]
        more = total - limit
    return [{"title": title, "entries": entries, "total": total, "more": more}]


def _library_book_groups(cfg: dict, d: dict, limit: int = 10) -> list[dict]:
    """New arrivals across Audiobookshelf, Kavita and Bindery.

    Covers everything that landed in the window, whether or not anyone
    requested it — Shelfarr only knows about books someone asked for.
    """
    if not cfg.get("books", {}).get("in_digest", True):
        return []
    days = int(d.get("lookback_days", 7) or 7)
    rows = books.recently_added(cfg, days=days,
                                limit=max(limit * 3, 30) if limit else 30)
    if not rows:
        return []
    entries = []
    for r in rows:
        bits = [x for x in (r.get("author"), r.get("extra"), r.get("source")) if x]
        entries.append({
            "title": r.get("title") or "Unknown title",
            "year": None,
            "subtitle": " • ".join(bits) or "New book",
            "summary": "",
            # No poster: book covers live on LAN-only URLs (and Audiobookshelf's
            # need a token), so they would break in a remote inbox. Same reason
            # the Tautulli poster proxy is never used here.
            "poster": None,
        })
    return _group("Added to the library", entries, limit)


def _extra_groups(cfg: dict, d: dict, kind: str, limit: int = 10) -> list[dict]:
    """Digest groups for RomM (games), Lidarr/Navidrome (music) and Maintainerr
    (leaving soon). Each source is optional and an error leaves it out."""
    from ..integrations import registry
    days = int(d.get("lookback_days", 7) or 7)
    include_posters = d.get("include_posters", True)
    want = max(limit * 3, 30) if limit else 30
    if kind == "games":
        rows, seen = [], set()
        for key in registry.GAMES:
            c = registry.client(cfg, key)
            if not c.configured:
                continue
            try:
                new = c.recently_added(days=days, limit=want)
            except Exception:  # noqa: BLE001
                continue
            # The game managers fill the same library RomM shows: list a game once.
            rows += [r for r in new if r["title"].lower() not in seen]
            seen |= {r["title"].lower() for r in new}
        rows.sort(key=lambda r: r["added"] or 0, reverse=True)
        entries = [{"title": r["title"], "year": r["year"] or None,
                    "subtitle": r["platform"] or "New game", "summary": r["summary"],
                    "poster": r["cover"] if include_posters else None} for r in rows]
        return _group("Added to the game library", entries, limit) if entries else []
    if kind == "music":
        rows = []
        for key in ("lidarr", "navidrome"):
            c = registry.client(cfg, key)
            if c.configured:
                try:
                    rows.extend(c.recently_added(days=days, limit=want))
                except Exception:  # noqa: BLE001
                    pass
        seen, entries = set(), []
        for r in sorted(rows, key=lambda r: r["added"], reverse=True):
            k = (r["title"].lower(), r["artist"].lower())
            if k in seen:
                continue  # both apps know the same album
            seen.add(k)
            entries.append({"title": r["title"], "year": r["year"] or None,
                            "subtitle": r["artist"] or "New album", "summary": "",
                            "poster": r["cover"] if include_posters and r["cover"] else None})
        return _group("New albums", entries, limit) if entries else []
    if kind == "leaving_soon":
        c = registry.client(cfg, "maintainerr")
        if not c.configured:
            return []
        try:
            within = int((cfg.get("maintainerr") or {}).get("days") or 14)
            rows = c.leaving_soon(within_days=within, limit=want)
        except Exception:  # noqa: BLE001
            return []
        entries = []
        for r in rows:
            when = time.strftime("%b %-d", time.localtime(r["delete_at"]))
            entries.append({"title": r["title"], "year": r["year"] or None,
                            "subtitle": f"Leaving {when} · watch it before then",
                            "summary": "", "poster": None})
        return _group("Leaving the library soon", entries, limit) if entries else []
    return []


def build_sections(cfg: dict, d: dict) -> list[dict]:
    src = media.source(cfg)
    if not src.configured:
        raise RuntimeError("No media source configured: set up Tautulli (Plex) or Jellyfin/Emby in Settings")
    t = msrc.history_source(cfg)

    poster = poster_resolver(cfg, src)
    sections = []
    for s in d.get("sections", []):
        stype = s.get("type")
        title = s.get("title") or ""
        if stype == "recently_added":
            try:
                limit = max(0, int(s.get("limit", 10)))
            except (TypeError, ValueError):
                limit = 10
            groups = _recently_added_groups(src, d, s.get("media", "all"), limit=limit,
                                            poster=poster)
            sections.append({"type": "recently_added", "title": title or "Recently Added",
                             "groups": groups})
        elif stype == "server_stats" and t.configured:
            wanted = s.get("stats") or ["top_movies", "top_tv", "top_users"]
            blocks = _stats_blocks(cfg, t, d, wanted)
            if blocks:
                sections.append({"type": "server_stats", "title": title or "Server Stats",
                                 "blocks": blocks})
        elif stype == "books":
            try:
                blimit = max(0, int(s.get("limit", 10)))
            except (TypeError, ValueError):
                blimit = 10
            groups = _book_groups(cfg, d, limit=blimit)
            groups = groups + _library_book_groups(cfg, d, limit=blimit)
            if groups:
                sections.append({"type": "recently_added",
                                 "title": title or "New Books",
                                 "groups": groups})
        elif stype in ("games", "music", "leaving_soon"):
            try:
                xlimit = max(0, int(s.get("limit", 10)))
            except (TypeError, ValueError):
                xlimit = 10
            groups = _extra_groups(cfg, d, stype, xlimit)
            if groups:
                default = {"games": "New Games", "music": "New Music",
                           "leaving_soon": "Leaving Soon"}[stype]
                sections.append({"type": "recently_added", "title": title or default,
                                 "groups": groups})
        elif stype == "library_totals" and t.configured:
            rows = _library_totals(t)
            if rows:
                sections.append({"type": "library_totals", "title": title or "Library Totals",
                                 "rows": rows})
        elif stype == "custom":
            sections.append({"type": "custom", "title": title,
                             "html": s.get("html", ""),
                             "image": s.get("image", "")})
    return sections


def render_html(cfg: dict, d: dict, sections: list[dict],
                prefs_url: str | None = None) -> str:
    return mailer.render(
        "digest.html",
        server_name=cfg.get("server_name", "Media Server"),
        theme=cfg.get("email_theme", {}),
        intro=d["intro"],
        sections=sections,
        include_posters=d.get("include_posters", True),
        prefs_url=prefs_url,
    )


def render_digest(cfg: dict, d: dict) -> tuple[str, str]:
    sections = build_sections(cfg, d)
    subject = d["subject"].replace("{server_name}", cfg.get("server_name", "Media Server"))
    return subject, render_html(cfg, d, sections)


def recipients_for(cfg: dict, d: dict) -> list[tuple[str, str | None]]:
    """[(email, username-or-None)]"""
    if d.get("recipients_mode") == "custom":
        return [(e.strip(), None) for e in d.get("custom_recipients", []) if e.strip()]
    return [(u["email"], u["username"]) for u in userdir.get_users(cfg)
            if u["email"] and not u["digest_optout"] and u.get("is_active", True)]


def _archive(cfg: dict, d: dict, subject: str, web_html: str):
    try:
        os.makedirs(NEWSLETTER_DIR, exist_ok=True)
        fname = f"{d['id']}-{int(time.time())}.html"
        with open(os.path.join(NEWSLETTER_DIR, fname), "w", encoding="utf-8") as f:
            f.write(web_html)
        db.newsletter_add(d["id"], d.get("name", d["id"]), subject, fname)
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Newsletter archive save failed: {e}")


def watch_profiles(cfg: dict, days: int = 120) -> dict:
    """username -> {"kinds": {"Movies": n, "TV Shows": n, ...}, "shows": {title...}}
    from Tautulli history. Empty if Tautulli isn't reachable."""
    t = msrc.history_source(cfg)
    if not t.configured:
        return {}
    after = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    try:
        rows = t.history(length=5000, after=after)
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"Personal digest: history unavailable ({e})")
        return {}
    prof: dict[str, dict] = {}
    for r in rows:
        user = r.get("user") or ""
        if not user:
            continue
        p = prof.setdefault(user.lower(), {"kinds": {}, "shows": set()})
        label = TYPE_LABELS.get(r.get("media_type"), "Other")
        p["kinds"][label] = p["kinds"].get(label, 0) + 1
        if r.get("media_type") == "episode" and r.get("grandparent_title"):
            p["shows"].add(r["grandparent_title"].lower())
    return prof


def _profile(profiles: dict, usernames: list[str]) -> dict | None:
    """One person's viewing, across the user names they have on different servers."""
    found = [profiles[n.lower()] for n in usernames if n.lower() in profiles]
    if len(found) < 2:
        return found[0] if found else None
    kinds: dict = {}
    for p in found:
        for k, v in p["kinds"].items():
            kinds[k] = kinds.get(k, 0) + v
    return {"kinds": kinds, "shows": set().union(*(p["shows"] for p in found))}


def personalize_sections(sections: list[dict], profile: dict | None) -> list[dict]:
    """Per-user copy: kinds they watch most come first, plus a "For you"
    group of new episodes from shows they already watch."""
    if not profile:
        return sections
    kinds = profile.get("kinds") or {}
    shows = profile.get("shows") or set()
    out = []
    for s in sections:
        if s.get("type") != "recently_added":
            out.append(s)
            continue
        groups = sorted(s.get("groups") or [], key=lambda g: -kinds.get(g.get("title"), 0))
        picks = [e for g in groups if g.get("title") == "TV Shows"
                 for e in g.get("entries", []) if (e.get("title") or "").lower() in shows]
        if picks:
            groups = [{"title": "New from shows you watch", "entries": picks,
                       "total": len(picks), "more": 0}] + groups
        out.append(dict(s, groups=groups))
    return out


def run_one(cfg: dict, d: dict, force: bool = False,
            test_to_admins: bool = False) -> dict:
    if not d.get("enabled") and not force:
        return {"ok": False, "message": f"Digest '{d.get('name')}' is disabled."}
    try:
        sections = build_sections(cfg, d)
    except Exception as e:  # noqa: BLE001
        db.applog("error", f"Digest '{d.get('name')}' build failed: {e}")
        return {"ok": False, "message": f"Could not build digest: {e}"}
    subject = d["subject"].replace("{server_name}", cfg.get("server_name", "Media Server"))

    if test_to_admins:
        recips = [(e, None) for e in cfg["admin"]["admin_emails"]]
        if not recips:
            return {"ok": False, "message": "No admin emails configured in Settings."}
    else:
        recips = recipients_for(cfg, d)
    if not recips:
        return {"ok": False, "message": "No recipients found — add user emails on the Users page or set a custom list."}

    profiles = watch_profiles(cfg) if d.get("personalize") and not test_to_admins else {}
    names_of = {u["username"]: userdir.all_names(u) for u in userdir.get_users(cfg)} if profiles else {}
    sent = 0
    for email, uname in recips:
        mine = personalize_sections(sections, _profile(profiles, names_of.get(uname) or [uname or ""])) if profiles else sections
        html = render_html(cfg, d, mine, prefs_url=auth.prefs_url(cfg, uname))
        if mailer.send(cfg, "digest", email, subject, html):
            sent += 1
    ok = sent > 0
    if ok and not test_to_admins:
        _archive(cfg, d, subject, render_html(cfg, d, sections)
                 .replace('src="cid:', 'src="/media/'))
    db.applog("info", f"Digest '{d.get('name')}' sent to {sent}/{len(recips)}"
              + (" (test to admins)" if test_to_admins else ""))
    return {"ok": ok, "message": f"Sent to {sent} of {len(recips)} recipient{'s' if len(recips) != 1 else ''}"
            + (" (admins only)." if test_to_admins else ".") if ok
            else "All sends failed — check SMTP settings and Logs."}


def run_scheduled(cfg: dict, did: str) -> dict:
    for d in cfg.get("digests", []):
        if d.get("id") == did:
            return run_one(cfg, d)
    return {"ok": False, "message": f"Digest '{did}' not found"}
