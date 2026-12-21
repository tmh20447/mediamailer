"""Book library glue: one normalised view over Audiobookshelf, Kavita and the
author/book manager (Bookshelf, or legacy Bindery) so the digest, the wrapped
recap and the admin report don't each have to know which app a title came from.

Every source is optional. A source that isn't configured, or that errors,
contributes nothing rather than breaking the caller.
"""
import httpx

from ..integrations import bindery as bindery_mod
from ..integrations import bookshelf as bookshelf_mod
from ..integrations import kavita as kavita_mod
from ..integrations.audiobookshelf import (Audiobookshelf, added_epoch,
                                           item_author, item_cover_url,
                                           item_duration_hours, item_narrator,
                                           item_title)
from ..integrations.bindery import Bindery
from ..integrations.bookshelf import Bookshelf
from ..integrations.kavita import Kavita


def clients(cfg) -> dict:
    """Configured clients only, keyed by source name."""
    out = {}
    abs_cfg = cfg.get("audiobookshelf", {})
    a = Audiobookshelf(abs_cfg.get("url", ""), abs_cfg.get("api_token", ""))
    if a.configured:
        out["audiobookshelf"] = a

    k_cfg = cfg.get("kavita", {})
    k = Kavita(k_cfg.get("url", ""), k_cfg.get("api_key", ""))
    if k.configured:
        out["kavita"] = k

    s_cfg = cfg.get("bookshelf", {})
    s = Bookshelf(s_cfg.get("url", ""), s_cfg.get("api_key", ""))
    if s.configured:
        out["bookshelf"] = s
    else:
        b_cfg = cfg.get("bindery", {})
        b = Bindery(b_cfg.get("url", ""), b_cfg.get("api_key", ""),
                    b_cfg.get("username", ""), b_cfg.get("password", ""))
        if b.configured:
            out["bindery"] = b
    return out


def _manager(cs: dict):
    """(client, helper module, display name) for the author/book manager."""
    if "bookshelf" in cs:
        return cs["bookshelf"], bookshelf_mod, "Bookshelf"
    if "bindery" in cs:
        return cs["bindery"], bindery_mod, "Bindery"
    return None, None, ""


SOURCES = ("audiobookshelf", "kavita", "bookshelf", "bindery", "grimmory", "komga", "calibre", "calibre_web")


def _views(cfg):
    from ..instances import views
    return views(cfg, "app", SOURCES)


def any_configured(cfg) -> bool:
    from ..integrations import registry
    return any(clients(c) for _i, _n, c in _views(cfg)) or any(registry.client(cfg, k).configured for k in registry.BOOKS)


# ------------------------------------------------------------------- digest

def recently_added(cfg, days: int = 7, limit: int = 10) -> list[dict]:
    """Books added across every configured source, newest first."""
    rows = [{**r, "source": name} if name else r
            for _i, name, c in _views(cfg) for r in _recently_added(c, days, limit)]
    rows.sort(key=lambda r: r.get("added") or 0, reverse=True)
    return rows[:limit]


def _art(url: str, **request) -> dict:
    """Row fields for a cover that needs a sign-in. See artwork.cover()."""
    def fetch() -> bytes:
        r = httpx.get(url, timeout=20, follow_redirects=True, **request)
        r.raise_for_status()
        return r.content
    return {"cover_key": url, "cover_fetch": fetch} if url else {}


def _recently_added(cfg, days: int, limit: int) -> list[dict]:
    """One set of sources.

    Rows: {title, author, extra, cover_url, source, added}, plus cover_key and
    cover_fetch when only the app itself can hand over the cover.
    """
    rows = []
    cs = clients(cfg)

    a = cs.get("audiobookshelf")
    if a:
        try:
            base = cfg["audiobookshelf"]["url"]
            for item in a.recently_added(days=days, limit=limit):
                hours = item_duration_hours(item)
                narrator = item_narrator(item)
                extra = " · ".join(x for x in (
                    f"{hours}h" if hours else "",
                    f"read by {narrator}" if narrator else "",
                ) if x)
                rows.append({
                    "title": item_title(item), "author": item_author(item),
                    "extra": extra, "cover_url": "",
                    "source": "Audiobookshelf", "added": added_epoch(item),
                    **_art(item_cover_url(base, item), headers={"Authorization": f"Bearer {a.api_token}"}),
                })
        except Exception:
            pass

    k = cs.get("kavita")
    if k:
        try:
            base = cfg["kavita"]["url"]
            for s in k.recently_added(days=days, limit=limit):
                rows.append({
                    "title": kavita_mod.series_title(s), "author": "",
                    "extra": kavita_mod.series_library(s),
                    "cover_url": "",
                    **_art(kavita_mod.series_cover_url(base, s), params={"seriesId": s.get("id"), "apiKey": k.api_key}),
                    "source": "Kavita", "added": kavita_mod.added_epoch(s),
                })
        except Exception:
            pass

    # These already return rows in this shape.
    from ..integrations import registry
    for key in registry.BOOKS:
        c = registry.client(cfg, key)
        if c.configured:
            try:
                rows.extend(c.recently_added(days=days, limit=limit))
            except Exception:
                pass

    m, mod, name = _manager(cs)
    if m:
        try:
            authors = {a_.get("id"): a_ for a_ in m.authors()}
            for row in m.recently_added(days=days, limit=limit):
                rows.append({
                    "title": mod.book_title(row),
                    "author": mod.book_author(row, authors),
                    "extra": mod.book_narrator(row),
                    "cover_url": mod.book_cover_url(row),
                    "source": name, "added": row.get("_added", 0),
                })
        except Exception:
            pass

    rows.sort(key=lambda r: r.get("added") or 0, reverse=True)
    return rows[:limit]


# ------------------------------------------------------------------- wrapped

def user_recap(cfg, username: str, email: str, since_epoch: float) -> dict:
    """Reading/listening totals for one user, merged across sources."""
    out, *more = [_user_recap(c, username, email, since_epoch) for _i, _n, c in _views(cfg)]
    for r in more:
        for k in ("hours", "books", "pages", "chapters"):
            out[k] = round(out[k] + r[k], 1)
        for k in ("top_author", "top_series"):
            out[k] = out[k] or r[k]
        out["titles"] = [*out["titles"], *r["titles"]]
        out["has_data"] = out["has_data"] or r["has_data"]
    return out


def _user_recap(cfg, username: str, email: str, since_epoch: float) -> dict:
    out = {"hours": 0.0, "books": 0, "pages": 0, "chapters": 0,
           "top_author": "", "top_series": "", "titles": [], "has_data": False}
    cs = clients(cfg)
    uname = (username or "").lower()
    umail = (email or "").lower()

    def match(users):
        for u in users:
            if ((u.get("username") or "").lower() == uname
                    or (umail and (u.get("email") or "").lower() == umail)):
                return u
        return None

    a = cs.get("audiobookshelf")
    if a:
        try:
            m = match(a.users())
            if m:
                r = a.user_recap(m.get("id"), since_epoch)
                out.update(hours=r.get("hours", 0.0), books=r.get("books", 0),
                           top_author=r.get("top_author", ""), titles=r.get("titles", []))
                out["has_data"] = bool(r.get("hours") or r.get("books"))
        except Exception:
            pass

    k = cs.get("kavita")
    if k:
        try:
            m = match(k.users())
            if m:
                r = k.user_recap(m.get("id"), since_epoch)
                out.update(pages=r.get("pages", 0), chapters=r.get("chapters", 0),
                           top_series=r.get("top_series", ""))
                out["has_data"] = out["has_data"] or bool(r.get("pages"))
        except Exception:
            pass
    return out


# -------------------------------------------------------------- admin report

def totals(cfg) -> dict:
    """Library totals per source for the weekly admin report."""
    sources = [{**s, "name": name or s["name"]} for _i, name, c in _views(cfg) for s in _totals(c)["sources"]]
    return {"sources": sources, "has_data": bool(sources)}


def _totals(cfg) -> dict:
    out = {"sources": [], "has_data": False}
    cs = clients(cfg)

    a = cs.get("audiobookshelf")
    if a:
        try:
            counts = a.counts()
            out["sources"].append({
                "name": "Audiobookshelf", "total": counts.pop("_total", 0),
                "detail": ", ".join(f"{k}: {v}" for k, v in counts.items())})
        except Exception:
            pass

    k = cs.get("kavita")
    if k:
        try:
            counts = k.counts()
            out["sources"].append({
                "name": "Kavita", "total": counts.pop("_total", 0),
                "detail": ", ".join(f"{k2}: {v}" for k2, v in counts.items())})
        except Exception:
            pass

    m, _mod, name = _manager(cs)
    if m:
        try:
            c = m.counts()
            out["sources"].append({
                "name": name, "total": c.get("books", 0),
                "detail": (f"{c.get('authors', 0)} authors · {c.get('have', 0)} on disk · "
                           f"{c.get('missing', 0)} missing · {c.get('queue', 0)} in queue")})
        except Exception:
            pass

    out["has_data"] = bool(out["sources"])
    return out


# ------------------------------------------------------------ follow alerts

def new_books_for_author(cfg, author_name: str, since_epoch: float) -> list[dict]:
    found = {b["title"].lower(): b for _i, _n, c in reversed(_views(cfg))
             for b in _new_books_for_author(c, author_name, since_epoch)}
    return list(found.values())


def _new_books_for_author(cfg, author_name: str, since_epoch: float) -> list[dict]:
    """Books by author_name that landed after since_epoch (Bookshelf/Bindery)."""
    m, mod, _name = _manager(clients(cfg))
    if not m:
        return []
    try:
        wanted = (author_name or "").strip().lower()
        author = next((a for a in m.authors()
                       if (a.get("authorName") or "").strip().lower() == wanted), None)
        if not author:
            return []
        return [{"title": mod.book_title(r),
                 "author": author.get("authorName") or author_name,
                 "cover_url": mod.book_cover_url(r)}
                for r in m.author_books_since(author.get("id"), since_epoch)]
    except Exception:
        return []


def known_authors(cfg) -> list[str]:
    return sorted({a for _i, _n, c in _views(cfg) for a in _known_authors(c)})


def _known_authors(cfg) -> list[str]:
    m, _mod, _name = _manager(clients(cfg))
    if not m:
        return []
    try:
        return sorted({a.get("authorName") for a in m.authors() if a.get("authorName")})
    except Exception:
        return []
