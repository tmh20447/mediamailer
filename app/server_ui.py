"""Server page: live Plex activity, Seerr request queue, upcoming releases,
download queues, library sizes and array space -- plus a few admin actions
(approve/decline requests, stop a stream, rescan Plex libraries).

Every panel is fetched separately via /api/server/<panel> so one slow or
offline service never blocks the rest of the page.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates

from . import __version__, auth, config, db, media
from .names import install as install_names
from .instances import arrs, views
from .integrations.multi import image_request, tag, untag
from .integrations import unraid
from .integrations.audiobookshelf import Audiobookshelf
from .integrations.bookshelf import Bookshelf
from .integrations.kavita import Kavita
from .integrations.overseerr import Overseerr
from .integrations.tautulli import Tautulli

router = APIRouter()
BASE = os.path.dirname(__file__)
templates = Jinja2Templates(directory=os.path.join(BASE, "templates", "ui"))
install_names(templates)


def _human(n) -> str:
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024 or unit == "PB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _taut(cfg):
    return Tautulli(cfg["tautulli"]["url"], cfg["tautulli"]["api_key"])


def _seerr(cfg):
    return Overseerr(cfg["overseerr"]["url"], cfg["overseerr"]["api_key"])


def _seerr_call(cfg, method: str, path: str, **kw):
    o = _seerr(cfg)
    r = httpx.request(method, f"{o.base}/api/v1{path}", headers={"X-Api-Key": o.api_key},
                      timeout=20, **kw)
    r.raise_for_status()
    return r.json() if r.content else {}


# ---------------------------------------------------------------- page

@router.get("/server", response_class=HTMLResponse)
def server_page(request: Request):
    cfg = config.load()
    return templates.TemplateResponse(request, "server.html", {
        "request": request, "version": __version__, "current_user": auth.current_user(request), "page": "server", "cfg": cfg,
        "seerr_url": (cfg.get("overseerr", {}).get("public_url") or cfg.get("overseerr", {}).get("url") or "").rstrip("/"),
    })


# ---------------------------------------------------------------- panels

def p_activity(cfg):
    t = media.source(cfg)
    if not t.configured:
        return {"configured": False}
    a = t.activity() or {}
    sessions = []
    for s in a.get("sessions", []):
        title = s.get("full_title") or s.get("title") or "?"
        if s.get("media_type") == "episode":
            title = f'{s.get("grandparent_title")} - S{int(s.get("parent_media_index") or 0):02d}E{int(s.get("media_index") or 0):02d} - {s.get("title")}'
        sessions.append({
            "key": s.get("session_key"), "id": s.get("session_id"),
            "user": s.get("friendly_name") or s.get("user"),
            "title": title, "type": s.get("media_type"),
            "thumb": s.get("grandparent_thumb") or s.get("thumb"),
            "player": f'{s.get("player") or ""} ({s.get("product") or ""})'.strip() + (f" · {s['_server']}" if s.get("_server") else ""),
            "state": s.get("state"), "progress": int(float(s.get("progress_percent") or 0)),
            "decision": (s.get("transcode_decision") or "").replace("copy", "direct stream"),
            "quality": s.get("quality_profile") or "",
            "res": s.get("stream_video_full_resolution") or s.get("video_full_resolution") or "",
            "location": (s.get("location") or "").upper(),
            "mbps": round(int(s.get("bandwidth") or 0) / 1000, 1),
        })
    return {"configured": True, "sessions": sessions,
            "count": int(a.get("stream_count") or 0),
            "transcodes": int(a.get("stream_count_transcode") or 0),
            "direct": int(a.get("stream_count_direct_play") or 0),
            "direct_stream": int(a.get("stream_count_direct_stream") or 0),
            "mbps": round(int(a.get("total_bandwidth") or 0) / 1000, 1),
            "wan_mbps": round(int(a.get("wan_bandwidth") or 0) / 1000, 1)}


def p_libraries(cfg):
    t = media.source(cfg)
    if not t.configured:
        return {"configured": False}
    libs = []
    for lib in t.library_counts():
        st = lib.get("section_type")
        libs.append({"name": lib.get("section_name"), "type": st,
                     "count": int(lib.get("count") or 0),
                     "parent": int(lib.get("parent_count") or 0),
                     "child": int(lib.get("child_count") or 0)})
    libs.sort(key=lambda x: (x["type"] or "", x["name"] or ""))
    out = {"configured": True, "libs": libs, "books": {}}
    jobs = {}
    with ThreadPoolExecutor(3) as ex:
        for _id, name, c in views(cfg, "app", ["bookshelf", "audiobookshelf", "kavita"]):
            for label, client in (("Bookshelf", Bookshelf(c["bookshelf"].get("url"), c["bookshelf"].get("api_key"))),
                                  ("Audiobookshelf", Audiobookshelf(c["audiobookshelf"].get("url"), c["audiobookshelf"].get("api_token"))),
                                  ("Kavita", Kavita(c["kavita"].get("url"), c["kavita"].get("api_key")))):
                if client.configured:
                    jobs[name or label] = ex.submit(client.counts)
        for name, fut in jobs.items():
            try:
                out["books"][name] = fut.result(timeout=40)
            except Exception as e:  # noqa: BLE001
                out["books"][name] = {"error": str(e)[:120]}
    return out


def p_recent(cfg):
    t = media.source(cfg)
    if not t.configured:
        return {"configured": False}
    items = []
    for r in t.recently_added(18):
        mt = r.get("media_type")
        title = r.get("title")
        if mt == "episode":
            title = f'{r.get("grandparent_title")} - S{int(r.get("parent_media_index") or 0):02d}E{int(r.get("media_index") or 0):02d}'
        elif mt == "season":
            title = f'{r.get("parent_title")} - {r.get("title")}'
        items.append({"title": title, "year": r.get("year") or "", "type": mt,
                      "thumb": r.get("grandparent_thumb") or r.get("parent_thumb") or r.get("thumb"),
                      "added": int(r.get("added_at") or 0), "library": r.get("library_name")})
    return {"configured": True, "items": items}


def _req_title(cfg, req):
    m = req.get("media") or {}
    kind = "movie" if req.get("type") == "movie" else "tv"
    try:
        d = _seerr_call(cfg, "GET", f"/{kind}/{m.get('tmdbId')}")
        return d.get("title") or d.get("name") or "?", (d.get("releaseDate") or d.get("firstAirDate") or "")[:4], d.get("posterPath")
    except Exception:
        return f"TMDB {m.get('tmdbId')}", "", None


def p_requests(cfg):
    """Every connected Seerr. Ids of additional ones look like "<connection>~<id>"."""
    vs = [(i, n, c) for i, n, c in views(cfg, "requests") if _seerr(c).configured]
    if len(vs) < 2:
        return _p_requests(vs[0][2], vs[0][0]) if vs else {"configured": False}
    out = {"configured": True, "counts": {}, "pending": [], "recent": []}
    failed = None
    for iid, name, c in vs:
        try:
            d = _p_requests(c, iid)
        except Exception as e:  # noqa: BLE001
            failed = e
            continue
        for k, v in d["counts"].items():
            if isinstance(v, int):
                out["counts"][k] = out["counts"].get(k, 0) + v
        for k in ("pending", "recent"):
            out[k] += [{**r, "by": f"{r['by']} · {name}" if name else r["by"]} for r in d[k]]
    if failed and not out["counts"]:
        raise failed
    for k in ("pending", "recent"):
        out[k].sort(key=lambda r: r["created"] or "", reverse=True)
    out["recent"] = out["recent"][:8]
    return out


def _p_requests(cfg, iid=""):
    o = _seerr(cfg)
    if not o.configured:
        return {"configured": False}
    counts = _seerr_call(cfg, "GET", "/request/count")
    pend = _seerr_call(cfg, "GET", "/request", params={"take": 20, "filter": "pending", "sort": "added"})
    recent = _seerr_call(cfg, "GET", "/request", params={"take": 8, "filter": "all", "sort": "added"})

    def shape(r):
        title, year, poster = _req_title(cfg, r)
        by = r.get("requestedBy") or {}
        seasons = [s.get("seasonNumber") for s in r.get("seasons") or []]
        return {"id": tag(iid, r.get("id")), "title": title, "year": year, "type": r.get("type"),
                "tmdb": (r.get("media") or {}).get("tmdbId"),
                "poster": f"https://image.tmdb.org/t/p/w154{poster}" if poster else "",
                "by": by.get("displayName") or by.get("plexUsername") or by.get("email"),
                "seasons": ", ".join(f"S{s}" for s in seasons if s is not None),
                "status": {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}.get(r.get("status"), "?"),
                "media_status": {1: "unknown", 2: "pending", 3: "processing", 4: "partial", 5: "available", 6: "blocklisted", 7: "deleted"}.get((r.get("media") or {}).get("status"), ""),
                "created": r.get("createdAt")}
    with ThreadPoolExecutor(8) as ex:
        pending = list(ex.map(shape, pend.get("results", [])))
        latest = list(ex.map(shape, recent.get("results", [])))
    return {"configured": True, "counts": counts, "pending": pending, "recent": latest}


def p_upcoming(cfg):
    out = {"configured": False, "items": []}
    seen: dict = {}
    for _name, app, arr, _id in arrs(cfg):
        out["configured"] = True
        for e in arr.calendar(days=8):
            if app == "sonarr":
                when = e.get("airDateUtc") or e.get("airDate")
                ser = e.get("series") or {}
                title = f'{ser.get("title", "?")} - S{int(e.get("seasonNumber") or 0):02d}E{int(e.get("episodeNumber") or 0):02d}'
                sub = e.get("title") or ""
                kind = "tv"
            else:
                when = e.get("digitalRelease") or e.get("physicalRelease") or e.get("inCinemas")
                title = f'{e.get("title")} ({e.get("year")})'
                sub = "digital" if e.get("digitalRelease") else ("physical" if e.get("physicalRelease") else "cinemas")
                kind = "movie"
            row = seen.setdefault((kind, title.lower()), {"when": when, "title": title, "sub": sub, "kind": kind,
                                                          "has_file": False})
            row["has_file"] = row["has_file"] or bool(e.get("hasFile"))
    out["items"] = list(seen.values())
    out["items"].sort(key=lambda x: x["when"] or "")
    return out


def p_downloads(cfg):
    out = {"configured": False, "arrs": []}
    for name, app, arr, iid in arrs(cfg):
        out["configured"] = True
        row = {"name": name, "id": iid, "queue": 0, "items": [], "problems": [], "missing": None, "disks": []}
        try:
            q = arr._get("/queue", page=1, pageSize=15, includeSeries="true", includeMovie="true",
                         includeUnknownSeriesItems="true", includeUnknownMovieItems="true")
            row["queue"] = int(q.get("totalRecords") or 0)
            for rec in q.get("records", []):
                size = float(rec.get("size") or 0)
                left = float(rec.get("sizeleft") or 0)
                row["items"].append({
                    "title": rec.get("title"), "status": rec.get("trackedDownloadState") or rec.get("status"),
                    "health": rec.get("trackedDownloadStatus") or "",
                    "pct": round(100 * (size - left) / size) if size else 0,
                    "eta": rec.get("timeleft") or "", "client": rec.get("downloadClient") or "",
                })
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)[:150]
        row["problems"] = arr.queue_problems()
        try:
            miss = arr._get("/wanted/missing", page=1, pageSize=1, monitored="true") if app == "sonarr" \
                else arr._get("/wanted/missing", page=1, pageSize=1)
            row["missing"] = int(miss.get("totalRecords") or 0)
        except Exception:
            pass
        out["arrs"].append(row)
    return out


def p_storage(cfg):
    out = {"unraid": unraid.available(), "disks": [], "parity": None}
    if out["unraid"]:
        disks = unraid.disks()
        tot = sum(d["size_bytes"] for d in disks)
        free = sum(d["free_bytes"] for d in disks)
        for d in disks:
            d["used_pct"] = round(100 - d["free_pct"], 1)
            d["size_h"], d["free_h"] = _human(d["size_bytes"]), _human(d["free_bytes"])
        out.update(disks=disks, total_h=_human(tot), free_h=_human(free),
                   used_pct=round(100 * (tot - free) / tot, 1) if tot else 0,
                   parity=unraid.parity_status())
    return out


def p_users(cfg):
    t = media.source(cfg)
    if not t.configured:
        return {"configured": False}
    rows = []
    now = datetime.now(timezone.utc).timestamp()
    for u in t.users_table():
        if (u.get("username") or "") == "Local":
            continue
        last = int(u.get("last_seen") or 0)
        rows.append({"user": u.get("friendly_name") or u.get("username"),
                     "last_seen": last, "plays": int(u.get("plays") or 0),
                     "duration": int(u.get("duration") or 0),
                     "last_played": u.get("last_played") or "",
                     "platform": u.get("platform") or "", "player": u.get("player") or "",
                     "days": int((now - last) // 86400) if last else None})
    rows.sort(key=lambda r: r["last_seen"], reverse=True)
    return {"configured": True, "users": rows}


PANELS = {"activity": p_activity, "libraries": p_libraries, "recent": p_recent,
          "requests": p_requests, "upcoming": p_upcoming, "downloads": p_downloads,
          "storage": p_storage, "users": p_users}


@router.get("/api/server/{panel}")
def api_panel(panel: str):
    fn = PANELS.get(panel)
    if not fn:
        return JSONResponse({"ok": False, "message": "unknown panel"}, status_code=404)
    try:
        return JSONResponse({"ok": True, **fn(config.load())})
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"{type(e).__name__}: {str(e)[:200]}"})


@router.get("/server/img")
def plex_image(thumb: str, w: int = 200, h: int = 300):
    """Poster proxy through Tautulli so the API key never reaches the browser."""
    cfg = config.load()
    iid, rest = untag(thumb)
    c = next((c for i, _n, c in media.server_views(cfg) if i == iid), None)
    client = media.source(c) if c else None
    if not client or not client.configured or not rest.startswith(("jf:", "/library/")):
        return Response(status_code=404)
    url, headers = image_request(client, rest, w, h)
    try:
        r = httpx.get(url, headers=headers, timeout=15)
        return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"),
                        headers={"Cache-Control": "private, max-age=3600"})
    except Exception:
        return Response(status_code=502)


# ---------------------------------------------------------------- actions

@router.post("/action/request/{rid}/{verb}")
def request_action(rid: str, verb: str):
    if verb not in ("approve", "decline"):
        return JSONResponse({"ok": False, "message": "Unknown action."})
    cfg = config.load()
    try:
        iid, num = untag(rid)
        c = next(c for i, _n, c in views(cfg, "requests") if i == iid)
        _seerr_call(c, "POST", f"/request/{int(num)}/{verb}")
        db.applog("info", f"Request {rid} {verb}d from the Server page")
        return JSONResponse({"ok": True, "message": f"Request {verb}d.", "refresh": "requests"})
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"The request app said no: {str(e)[:160]}"})


@router.post("/action/stop-stream")
async def stop_stream(request: Request):
    body = await request.json()
    cfg = config.load()
    msg = (body.get("message") or "This stream was stopped by the server admin.").strip()
    try:
        iid, key = untag(body.get("key"))
        c = next(c for i, _n, c in media.server_views(cfg) if i == iid)
        if media.is_jelly(c):
            media.jellyfin(c).stop(key)
        else:
            _taut(c)._cmd("terminate_session", session_key=key, session_id=body.get("id") or "", message=msg)
        db.applog("info", f"Stopped stream {body.get('key')} ({body.get('user')}) from the Server page")
        return JSONResponse({"ok": True, "message": f"Stopped {body.get('user')}'s stream.", "refresh": "activity"})
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Could not stop it: {str(e)[:160]}"})


@router.post("/action/plex-scan")
def plex_scan():
    cfg = config.load()
    done, failed = [], []
    for _id, name, c in media.server_views(cfg):
        p, base = c["plex"], (c["plex"].get("url") or "").rstrip("/")
        if c["media_server"]["type"] != "plex" or not (base.startswith("http") and len(base) > 8 and p.get("token")):
            continue
        try:
            r = httpx.get(f"{base}/library/sections/all/refresh", headers={"X-Plex-Token": p["token"]}, timeout=20)
            r.raise_for_status()
            done.append(name or "Plex")
        except Exception as e:  # noqa: BLE001
            failed.append(f"{name or 'Plex'}: {str(e)[:120]}")
    if failed:
        return JSONResponse({"ok": False, "message": "Plex scan failed. " + " ".join(failed)})
    if not done:
        return JSONResponse({"ok": False, "message": "Set the Plex URL and token in Settings first."})
    return JSONResponse({"ok": True, "message": f"{' and '.join(done)} {'is' if len(done) == 1 else 'are'} rescanning every library."})


@router.post("/action/arr-search/{which}")
def arr_search_missing(which: str):
    cfg = config.load()
    label, app, arr, _id = next((a for a in arrs(cfg) if a[3] == which), ("", "", None, ""))
    if not arr:
        return JSONResponse({"ok": False, "message": "Not configured."})
    name = "MissingEpisodeSearch" if app == "sonarr" else "MissingMoviesSearch"
    try:
        r = httpx.post(f"{arr.base}/api/v3/command", headers={"X-Api-Key": arr.api_key},
                       json={"name": name}, timeout=20)
        r.raise_for_status()
        return JSONResponse({"ok": True, "message": f"{label} is searching for everything missing."})
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Search failed: {str(e)[:160]}"})
