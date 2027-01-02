"""MediaMailer — unified email notifications for your Plex stack."""
import hmac
import ipaddress
import json
import re
import os
import secrets
import smtplib
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi.concurrency import run_in_threadpool
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               PlainTextResponse, RedirectResponse, Response)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__, auth, changelog, config, db, emailmeta, helpdocs, instances, mailer, people, scheduler, themes, unlocks, userdir, wizard
from .media import has_server as msrc_has_server
from .names import install as install_names, names
from .integrations import unraid
from .integrations.arr import Arr
from .integrations.audiobookshelf import Audiobookshelf
from .integrations.bindery import Bindery
from .integrations.bookshelf import Bookshelf
from .integrations.kavita import Kavita
from .integrations.organizr import Organizr
from .integrations.overseerr import Overseerr
from .integrations.shelfarr import Shelfarr
from .integrations.plexping import plex_server_name, plex_up
from .integrations.tautulli import Tautulli
from .jobs import (arr_jobs, books as books_job, digest,
                   follows as follows_job, forgotten as forgotten_job, health,
                   inactivity, reports, requests_notify, stats as stats_job,
                   status_monitor, welcome, wrapped)

@asynccontextmanager
async def _lifespan(_app):
    db.applog("info", f"MediaMailer {__version__} started")
    scheduler.start()
    yield


app = FastAPI(title="MediaMailer", version=__version__, lifespan=_lifespan)
app.add_middleware(auth.AuthMiddleware)
BASE = os.path.dirname(__file__)
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE, "templates", "ui"))
install_names(templates)
def _tsshort(t):
    if not t:
        return "—"
    d = datetime.fromtimestamp(t)
    today = datetime.now().date()
    if d.date() == today:
        return "Today " + d.strftime("%H:%M")
    if (today - d.date()).days == 1:
        return "Yesterday " + d.strftime("%H:%M")
    return d.strftime("%b %d %H:%M")


templates.env.filters["tsshort"] = _tsshort
templates.env.filters["ts"] = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t else "—"
app.include_router(auth.router)
from . import emails_ui  # noqa: E402  (per-email editor; registered before the legacy /emails page)
app.include_router(emails_ui.router)
from . import server_ui  # noqa: E402  (live Server page)
app.include_router(server_ui.router)
from . import api_v1  # noqa: E402  (token-authenticated REST API)
app.include_router(api_v1.router)


def ctx(request: Request, page: str, **extra):
    from .integrations.registry import SPECS as extra_apps
    return {"request": request, "page": page, "cfg": config.load(), "version": __version__,
            "extra_apps": extra_apps,
            "current_user": auth.current_user(request),
            # Popup after an update. Not on top of setup, or of the page that lists it all.
            "news": [] if page in ("welcome", "changelog") else changelog.unseen(auth.current_user(request)),
            "current_role": auth.role_of(auth.current_user(request)), **extra}


# ---------- Pages ----------

def _when(dt):
    """Postmark-style parts for a job's next run."""
    if not dt:
        return None
    now = datetime.now(dt.tzinfo)
    secs = (dt - now).total_seconds()
    if secs < 3600:
        rel = f"in {max(1, int(secs // 60))} min"
    elif secs < 86400 * 2:
        rel = f"in {int(secs // 3600)} hours"
    else:
        rel = f"in {int(secs // 86400)} days"
    return {"dow": dt.strftime("%a"), "mon": dt.strftime("%b"), "day": dt.day,
            "time": dt.strftime("%H:%M"), "rel": rel, "short": dt.strftime("%a %d · %H:%M")}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    cfg = config.load()
    smtp_ok = bool(cfg["smtp"]["host"] and cfg["smtp"]["from_email"])
    jobs = scheduler.jobs_summary()
    sends = [dict(j, when=_when(j["dt"])) for j in jobs if j["sends"] and j["dt"]]
    sends.sort(key=lambda j: j["dt"])
    checks = [j for j in jobs if not j["sends"]]
    emails = db.recent_emails(12)
    week_ago = datetime.now().timestamp() - 7 * 86400
    failed = [e for e in db.recent_emails(300) if e["status"] in ("error", "bounced") and e["ts"] >= week_ago]
    st = cfg["media_server"]["type"]
    conns = [("SMTP", smtp_ok)]
    if st != "none":
        conns.append((wizard.SERVER_LABELS.get(st, "Plex"), msrc_has_server(cfg)))
    conns += [("Tautulli", bool(cfg["tautulli"].get("api_key")))] if st == "plex" else []
    conns += [(name, bool(ok)) for name, ok in [
        ("Ombi", cfg["ombi"].get("api_key")) if cfg["ombi"].get("url") and not cfg["overseerr"].get("url") else (names(cfg)["seerr"], cfg["overseerr"].get("api_key")),
        ("Sonarr", cfg["arr"].get("sonarr_api_key")), ("Radarr", cfg["arr"].get("radarr_api_key")),
    ]]
    conns += [(i["name"], True) for i in cfg["instances"]]
    return templates.TemplateResponse(request, "dashboard.html", ctx(
        request, "dashboard",
        smtp_ok=smtp_ok, jobs=jobs, sends=sends, checks=checks,
        emails=emails, failed=failed, conns=conns,
        flagged=[r for r in db.all_inactivity() if r["flagged_for_removal"]],
        webhook_ts=db.kv_ts("webhook:overseerr"),
        email_catalog=emailmeta.CATALOG,
        bounced=db.bounces_all(), held=len(db.outbox_all()),
        quiet=mailer.in_quiet_hours(cfg),
    ))


@app.get("/welcome", response_class=HTMLResponse)
def welcome_page(request: Request):
    return templates.TemplateResponse(request, "welcome.html", ctx(
        request, "welcome", wizard=wizard.state(config.load())))


@app.post("/api/wizard/{action}")
async def wizard_save(action: str, request: Request):
    """Save one wizard step. Blank secrets keep what's saved."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "message": "Invalid request."}, status_code=400)
    cfg = config.load()
    if action == "step":
        error = wizard.save_step(cfg, str(body.get("step")), body.get("picks") or [])
    elif action == "emails":
        error = wizard.save_emails(cfg, body.get("emails") or {}, str(body.get("admin_email") or ""))
    elif action == "app":
        error, cfg["server_name"] = "", str(body.get("server_name") or "").strip() or cfg["server_name"]
    else:
        return JSONResponse({"ok": False, "message": "Unknown step."}, status_code=404)
    if error:
        return JSONResponse({"ok": False, "message": error}, status_code=400)
    config.save(cfg)
    try:
        scheduler.reschedule()
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse({"ok": True, "message": "Saved.", "wizard": wizard.state(config.load())})


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    cfg = config.load()
    return templates.TemplateResponse(request, "help.html", ctx(
        request, "help", guide=helpdocs.guide(cfg), howtos=helpdocs.howtos(cfg, auth.sso_status(request)), faq=helpdocs.faq(cfg)))


@app.get("/changelog", response_class=HTMLResponse)
def changelog_page(request: Request):
    changelog.mark_seen(auth.current_user(request))
    return templates.TemplateResponse(request, "changelog.html", ctx(
        request, "changelog", releases=changelog.releases()))


@app.post("/api/whats-new/seen")
def whats_new_seen(request: Request):
    changelog.mark_seen(auth.current_user(request))
    return JSONResponse({"ok": True})


@app.get("/settings", response_class=HTMLResponse)
def settings(request: Request, saved: int = 0):
    return templates.TemplateResponse(request, "settings.html", ctx(
        request, "settings", instances=instances.ui(config.load()), app_groups=wizard.app_groups(), unlocks=unlocks.UNLOCKS, one_sender=wizard.one_sender(config.load()), saved=saved, images=mailer.list_images(),
        app_themes=themes.swatches(), email_themes=themes.swatches(emails=True),
        request_emails=[e for e in emailmeta.CATALOG if e["kind"] == "request"]))


@app.get("/digests", response_class=HTMLResponse)
def digests_page(request: Request, saved: int = 0):
    return templates.TemplateResponse(request, "digests.html", ctx(
        request, "digests", saved=saved, images=mailer.list_images()))


# ---------- Newsletter images ----------

ALLOWED_IMG = (".png", ".jpg", ".jpeg", ".gif", ".webp")
MAX_IMG_BYTES = 3 * 1024 * 1024


def _back(form, default="/digests") -> str:
    back = str(form.get("back") or default)
    return back if back.startswith("/") and not back.startswith("//") else default


@app.post("/images/upload")
async def images_upload(request: Request):
    form = await request.form()
    file = form.get("file")
    back = _back(form)
    if not hasattr(file, "read"):
        return RedirectResponse(back, status_code=303)
    name = os.path.basename(file.filename or "").replace(" ", "_")
    if not name or not name.lower().endswith(ALLOWED_IMG):
        return RedirectResponse(back, status_code=303)
    data = await file.read()
    if len(data) > MAX_IMG_BYTES:
        return RedirectResponse(back, status_code=303)
    os.makedirs(mailer.IMAGES_DIR, exist_ok=True)
    with open(os.path.join(mailer.IMAGES_DIR, name), "wb") as f:
        f.write(data)
    use = str(form.get("use_as") or "")
    if use in ("email", "both", "app"):
        cfg = config.load()
        if use in ("email", "both"):
            cfg["email_theme"]["logo_image"] = name
        if use in ("app", "both"):
            cfg["app"]["sidebar_logo"] = name
        config.save(cfg)
    db.applog("info", f"Image uploaded: {name} ({len(data) // 1024} KB)")
    return RedirectResponse(back, status_code=303)


@app.post("/settings/branding")
async def save_branding(request: Request):
    form = await request.form()
    cfg = config.load()
    imgs = set(mailer.list_images())
    email_logo = str(form.get("email_logo", ""))
    side = str(form.get("sidebar_logo", ""))
    cfg["email_theme"]["logo_image"] = email_logo if email_logo in imgs else ""
    cfg["app"]["sidebar_logo"] = side if side in imgs or side in ("", "mediamailer") else ""
    config.save(cfg)
    return RedirectResponse("/settings?saved=1#branding", status_code=303)


@app.post("/images/delete")
async def images_delete(request: Request):
    form = await request.form()
    name = os.path.basename(str(form.get("name", "")))
    path = os.path.join(mailer.IMAGES_DIR, name)
    if name and os.path.isfile(path):
        os.remove(path)
        cfg = config.load()
        if cfg["email_theme"].get("logo_image") == name:
            cfg["email_theme"]["logo_image"] = ""
        if cfg["app"].get("sidebar_logo") == name:
            cfg["app"]["sidebar_logo"] = ""
        config.save(cfg)
    return RedirectResponse(_back(form), status_code=303)


@app.get("/media/{name}")
def media(name: str):
    path = mailer.image_path(name)
    if os.path.isfile(path):
        return FileResponse(path)
    return JSONResponse({"error": "not found"}, status_code=404)


@app.get("/users", response_class=HTMLResponse)
def users_page(request: Request):
    cfg = config.load()
    users = userdir.get_users(cfg)
    inact = {r["username"]: r for r in db.all_inactivity()}
    return templates.TemplateResponse(request, "users.html", ctx(
        request, "users", users=users, inact=inact,
        import_from=people.sources(cfg),
        bounced={b["email"]: b for b in db.bounces_all()},
        human_ago=inactivity.human_ago,
    ))


@app.get("/follows", response_class=HTMLResponse)
def follows_page(request: Request):
    cfg = config.load()
    return templates.TemplateResponse(request, "follows.html", ctx(
        request, "follows",
        follows=db.follows_all(),
        users=[u for u in userdir.get_users(cfg)],
    ))


@app.post("/follows/add")
async def follows_add(request: Request):
    form = await request.form()
    uname = str(form.get("username", "")).strip()
    show = str(form.get("show_title", "")).strip()
    if uname and show:
        db.follow_add(uname, show)
    return RedirectResponse("/follows", status_code=303)


@app.post("/follows/remove")
async def follows_remove(request: Request):
    form = await request.form()
    try:
        db.follow_remove(int(form.get("id", 0)))
    except (TypeError, ValueError):
        pass
    return RedirectResponse("/follows", status_code=303)


@app.get("/archive", response_class=HTMLResponse)
def archive_page(request: Request):
    return templates.TemplateResponse(request, "archive.html", ctx(
        request, "archive", newsletters=db.newsletters_list()))


@app.get("/public/newsletters", response_class=HTMLResponse)
def public_newsletters(request: Request):
    cfg = config.load()
    return templates.TemplateResponse(request, "public_list.html", {
        "request": request,
        "server_name": cfg.get("server_name", "Media Server"),
        "accent": cfg["email_theme"].get("accent", "#c8ccd2"),
        "newsletters": db.newsletters_list(100),
    })


@app.get("/public/newsletters.rss")
def public_newsletters_rss(request: Request):
    """RSS 2.0 feed of the newsletter archive."""
    from email.utils import formatdate
    from xml.sax.saxutils import escape as x
    cfg = config.load()
    dom = cfg["app"].get("archive_domain")
    base = (f"https://{dom}" if dom else (cfg["app"].get("base_url") or str(request.base_url))).rstrip("/")
    name = cfg.get("server_name", "Media Server")
    items = "".join(
        f"<item><title>{x(r['subject'])}</title><link>{base}/public/newsletters/{r['id']}</link>"
        f"<guid isPermaLink=\"true\">{base}/public/newsletters/{r['id']}</guid>"
        f"<pubDate>{formatdate(r['ts'])}</pubDate><category>{x(r['name'])}</category></item>"
        for r in db.newsletters_list(50))
    xml = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
           f"<title>{x(name)} newsletters</title><link>{base}/public/newsletters</link>"
           f"<description>What's new on {x(name)}</description>{items}</channel></rss>")
    return Response(xml, media_type="application/rss+xml")


@app.get("/public/newsletters/{nid}", response_class=HTMLResponse)
def public_newsletter_view(nid: int):
    row = db.newsletter_get(nid)
    if not row:
        return HTMLResponse("<pre>Not found</pre>", status_code=404)
    path = os.path.join(digest.NEWSLETTER_DIR, os.path.basename(row["filename"]))
    if not os.path.isfile(path):
        return HTMLResponse("<pre>Newsletter file missing</pre>", status_code=404)
    with open(path, encoding="utf-8") as f:
        return HTMLResponse(f.read())


# ---------- Self-serve email preferences (signed links, no login) ----------

@app.get("/prefs", response_class=HTMLResponse)
def prefs_page(request: Request, t: str = ""):
    username = auth.prefs_username(t)
    if not username:
        return HTMLResponse("<pre>This preferences link is invalid or expired.</pre>", status_code=403)
    cfg = config.load()
    ov = cfg["user_overrides"].get(username, {})
    return templates.TemplateResponse(request, "prefs.html", {
        "request": request, "username": username, "token": t,
        "server_name": cfg.get("server_name", "Media Server"),
        "digest_optout": ov.get("digest_optout", False),
        "calendar_optout": ov.get("calendar_optout", False),
        "inactivity_optout": ov.get("inactivity_optout", False),
        "saved": False,
    })


@app.post("/prefs", response_class=HTMLResponse)
async def prefs_save(request: Request):
    form = await request.form()
    t = str(form.get("t") or request.query_params.get("t") or "")
    username = auth.prefs_username(t)
    if not username:
        return HTMLResponse("<pre>This preferences link is invalid or expired.</pre>", status_code=403)
    cfg = config.load()
    ov = cfg["user_overrides"].setdefault(username, {})
    # RFC 8058 one-click unsubscribe: the mail client POSTs List-Unsubscribe=One-Click.
    if str(form.get("List-Unsubscribe", "")).lower() == "one-click":
        ov["digest_optout"] = ov["calendar_optout"] = ov["inactivity_optout"] = True
        config.save(cfg)
        db.applog("info", f"{username} unsubscribed via one-click List-Unsubscribe")
        return PlainTextResponse("Unsubscribed. Re-enable anytime from your preferences link.")
    ov["digest_optout"] = form.get("digest_optout") == "on"
    ov["calendar_optout"] = form.get("calendar_optout") == "on"
    ov["inactivity_optout"] = form.get("inactivity_optout") == "on"
    config.save(cfg)
    db.applog("info", f"{username} updated email preferences via self-serve link")
    return templates.TemplateResponse(request, "prefs.html", {
        "request": request, "username": username, "token": t,
        "server_name": cfg.get("server_name", "Media Server"),
        "digest_optout": ov["digest_optout"],
        "calendar_optout": ov["calendar_optout"],
        "inactivity_optout": ov["inactivity_optout"],
        "saved": True,
    })


# ---------- Config backup / restore ----------

@app.get("/backup/export")
def backup_export():
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("config.json", "auth.json"):
            p = os.path.join(config.CONFIG_DIR, name)
            if os.path.isfile(p):
                z.write(p, name)
    buf.seek(0)
    from fastapi.responses import Response
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    return Response(buf.read(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename=mediamailer-backup-{stamp}.zip"})


@app.post("/backup/restore")
async def backup_restore(file: UploadFile):
    import io
    import zipfile
    data = await file.read()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            if "config.json" not in names:
                return JSONResponse({"ok": False, "message": "Not a MediaMailer backup (config.json missing)."})
            for name in ("config.json", "auth.json"):
                if name in names:
                    content = z.read(name)
                    json.loads(content)  # validate
                    with open(os.path.join(config.CONFIG_DIR, name), "wb") as f:
                        f.write(content)
                    os.chmod(os.path.join(config.CONFIG_DIR, name), 0o600)
    except (zipfile.BadZipFile, json.JSONDecodeError) as e:
        return JSONResponse({"ok": False, "message": f"Restore failed: {e}"})
    scheduler.reschedule()
    return JSONResponse({"ok": True, "message": "Backup restored. Note: encrypted secrets only decrypt if the .secret file is the same — on a fresh install, re-enter API keys.", "reload": True})


@app.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request):
    return templates.TemplateResponse(request, "logs.html", ctx(
        request, "logs", emails=db.recent_emails(200), logs=db.recent_logs(200)))


@app.get("/stats", response_class=HTMLResponse)
def stats_page(request: Request, months: int = 0, days: int = 0):
    cfg = config.load()
    st = cfg.get("stats", {})
    months = months or int(st.get("forgotten_months") or 12)
    days = days or int(st.get("leaderboard_days") or 30)
    limit = int(st.get("list_limit") or 25)
    from . import media as msrc
    source = msrc.history_source(cfg)
    unreachable = bool(source.configured) and not source.ping()
    configured = bool(source.configured) and not unreachable
    return templates.TemplateResponse(request, "stats.html", ctx(
        request, "stats", unreachable=unreachable,
        configured=configured, history_label=msrc.history_label(cfg),
        months=months, days=days,
        forgotten=stats_job.forgotten_media(cfg, months=months, limit=limit) if configured else [],
        never=stats_job.never_watched(cfg, min_age_days=int(st.get("never_watched_min_age_days") or 30),
                                      limit=limit) if configured else [],
        reclaim=stats_job.reclaimable(cfg, months=months) if configured else {},
        board=stats_job.leaderboard(cfg, days=days,
                                    limit=int(st.get("leaderboard_limit") or 10)) if configured else {},
        growth=stats_job.growth(cfg, weeks=int(st.get("growth_weeks") or 12)) if configured else [],
        acct=stats_job.request_accountability(
            cfg, days=int(st.get("accountability_days") or 0) or None) if configured else {},
        books=books_job.totals(cfg),
        rem=forgotten_job.summary(cfg),
        breakdown=forgotten_job.per_user(cfg),
        upcoming=forgotten_job.upcoming(cfg, limit=limit),
        sent_reminders=db.reminders_sent(limit=limit),
        optouts=db.reminder_optout_all(),
    ))


@app.post("/action/run-forgotten")
def action_run_forgotten():
    return JSONResponse(forgotten_job.run(config.load(), force=True))


@app.post("/action/sync-forgotten")
def action_sync_forgotten():
    cfg = config.load()
    a = forgotten_job.sync(cfg)
    b = forgotten_job.refresh_watched(cfg)
    if a.get("error"):
        return JSONResponse({"ok": False, "message": a["error"]})
    return JSONResponse({"ok": True, "message":
                         f"Synced {a.get('synced', 0)} requests; "
                         f"{b.get('updated', 0)} newly marked watched."})


@app.post("/action/forgotten-skip/{rid}")
def action_forgotten_skip(rid: int):
    db.reminder_skip(rid, True)
    return JSONResponse({"ok": True, "message": "Skipped — it won't be reminded about."})


@app.post("/action/forgotten-unsubscribe")
async def action_forgotten_unsub(request: Request):
    body = await request.json()
    email = str(body.get("email", "")).strip()
    if not email:
        return JSONResponse({"ok": False, "message": "Enter an email address."})
    if body.get("remove"):
        db.reminder_optout_remove(email)
        return JSONResponse({"ok": True, "message": f"{email} resubscribed."})
    db.reminder_optout_add(email)
    return JSONResponse({"ok": True, "message": f"{email} will not get reminders."})


@app.post("/action/refresh-stats")
def action_refresh_stats():
    stats_job.clear_cache()
    return JSONResponse({"ok": True, "message": "Stats cache cleared — reload the page."})


@app.get("/preview/digest/{did}", response_class=HTMLResponse)
def preview_digest(did: str):
    cfg = config.load()
    for d in cfg.get("digests", []):
        if d["id"] == did:
            try:
                _, html = digest.render_digest(cfg, d)
                return HTMLResponse(html.replace('src="cid:', 'src="/media/'))
            except Exception as e:  # noqa: BLE001
                return HTMLResponse(f"<pre>Could not build digest preview: {e}</pre>", status_code=500)
    return HTMLResponse("<pre>Digest not found</pre>", status_code=404)


@app.get("/preview/inactivity", response_class=HTMLResponse)
def preview_inactivity():
    return preview_email("inactivity")


# ---------- Email text editor + previews ----------

@app.get("/emails", response_class=HTMLResponse)
def emails_page(request: Request, saved: int = 0):
    cfg = config.load()
    return templates.TemplateResponse(request, "emails.html", ctx(
        request, "emails", saved=saved,
        kinds=emailmeta.KINDS,
        values=emailmeta.values_for(cfg),
        statuses=emailmeta.REQUEST_STATUSES,
    ))


@app.post("/emails/save")
async def emails_save(request: Request):
    form = await request.form()
    cfg = config.load()
    for k in emailmeta.KINDS:
        for fd in k["fields"]:
            name = f"{k['kind']}__{fd['key']}"
            if name in form:
                emailmeta.set_value(cfg, k["kind"], fd["key"], str(form[name]))
    config.save(cfg)
    return RedirectResponse("/emails?saved=1", status_code=303)


@app.get("/preview/email/{kind}", response_class=HTMLResponse)
def preview_email(kind: str, status: str = "MEDIA_AVAILABLE", which: str = "down"):
    cfg = config.load()
    theme = cfg.get("email_theme", {})
    sn = cfg.get("server_name", "Media Server")
    name = "Alex"

    def E(k, key, **v):
        return emailmeta.text(cfg, k, key, **v)

    try:
        if kind == "welcome":
            html = mailer.render(
                "welcome.html", server_name=sn, theme=theme, friendly_name=name,
                title=E("welcome", "title", friendly_name=name),
                message=E("welcome", "message", friendly_name=name),
                prefs_url="#",
                footer_note=f"You're receiving this because you were just given access to {sn}.")
        elif kind == "goodbye":
            html = mailer.render(
                "goodbye.html", server_name=sn, theme=theme, friendly_name=name,
                title=E("goodbye", "title", friendly_name=name),
                message=E("goodbye", "message", friendly_name=name),
                footer_note="Access notice.")
        elif kind == "inactivity":
            seen = "34 days ago (Jul 07, 2026)"
            html = mailer.render(
                "inactivity.html", server_name=sn, theme=theme, friendly_name=name,
                title=E("inactivity", "title", friendly_name=name),
                message=E("inactivity", "message", friendly_name=name, last_seen=seen),
                last_seen_human=seen,
                footer_note=f"You're receiving this because you have access to {sn}.")
        elif kind == "request":
            if status not in emailmeta.BADGE:
                status = "MEDIA_AVAILABLE"
            media_title = "Dune: Part Two (2024)"
            headline = E("request", f"{status}_headline", media_title=media_title)
            html = mailer.render(
                "request.html", server_name=sn, theme=theme,
                headline=headline, media_title=media_title,
                status_label=headline, badge_color=emailmeta.BADGE[status],
                message=E("request", f"{status}_message",
                          media_title=media_title, headline=headline),
                poster=None,
                footer_note=f"You're receiving this because you made a request on {sn}.")
        elif kind == "new_episode":
            tvars = dict(friendly_name=name, show="Severance",
                         ep_label="S2E5", ep_title="Trojan's Horse")
            html = mailer.render(
                "new_episode.html", server_name=sn, theme=theme,
                friendly_name=name, show="Severance", ep_label="S2E5",
                ep_title="Trojan's Horse",
                title=E("new_episode", "title", **tvars),
                body=E("new_episode", "body", **tvars),
                summary="Mark and the team grapple with the fallout of a shocking discovery on the severed floor.",
                footer_note="You follow Severance — manage follows with your server admin.")
        elif kind == "calendar":
            html = mailer.render(
                "calendar.html", server_name=sn, theme=theme,
                title=E("calendar", "title"),
                episodes=[
                    {"show": "Severance", "ep": "S2E6", "title": "Attila", "date": "2026-08-11"},
                    {"show": "The Bear", "ep": "S4E3", "title": "Doors", "date": "2026-08-13"},
                    {"show": "Fallout", "ep": "S2E1", "title": "The Rules", "date": "2026-08-15"},
                ],
                movies=[
                    {"title": "Dune: Part Three", "year": 2026, "date": "2026-08-12"},
                    {"title": "The Batman Part II", "year": 2026, "date": "2026-08-14"},
                ],
                prefs_url="#",
                footer_note="Weekly release calendar — what's coming to the server this week.")
        elif kind == "wrapped":
            period = "this month"
            tvars = dict(friendly_name=name, period=period)
            html = mailer.render(
                "wrapped.html", server_name=sn, theme=theme, friendly_name=name,
                title=E("wrapped", "title", **tvars),
                intro=E("wrapped", "intro", **tvars),
                period_label=period,
                stats={"hours": 42.5, "plays": 87,
                       "top_shows": [("Severance", 12), ("The Bear", 9), ("Fallout", 6)],
                       "top_movies": [("Dune: Part Two", 2), ("Oppenheimer", 1)]},
                prefs_url="#",
                footer_note="Your personal recap — only you receive these numbers.")
        elif kind == "outage":
            which = which if which in ("down", "up") else "down"
            svc = cfg["status_monitor"].get("external_name") or sn
            html = mailer.render(
                "outage.html", server_name=sn, theme=theme,
                headline=E("outage", f"{which}_subject", name=svc),
                message=E("outage", f"{which}_message", name=svc),
                recovered=which == "up",
                footer_note="Service status notice — you're receiving this because you have access to this server.")
        elif kind == "report":
            html = mailer.render(
                "report.html", server_name=sn, theme=theme,
                report_title=E("report", "title"),
                generated=datetime.now().strftime("%B %d, %Y"),
                sections=[
                    {"title": "Pending requests (2)",
                     "headers": ["Title", "Requested by", "Date"],
                     "rows": [{"cols": ["Dune: Part Three", "alex", "2026-08-08"]},
                              {"cols": ["Severance S2", "sam", "2026-08-09"]}],
                     "footer": "Totals — approved: 41, available: 38, all-time: 52"},
                    {"title": "Uptime (last 7 days)",
                     "headers": ["Service", "Uptime", "Outages"],
                     "rows": [{"cols": ["public", "99.94%", "1"]},
                              {"cols": ["Media server", "100.00%", "0"]}]},
                ],
                footer_note="Admin report from MediaMailer.")
        elif kind == "admin_alert":
            html = mailer.render(
                "admin_alert.html", server_name=sn, theme=theme,
                headline="Media server appears to be DOWN ⚠️",
                detail="Media server did not respond to a health check.",
                recovered=False,
                checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                footer_note="Admin alert from MediaMailer.")
        else:
            return HTMLResponse("<pre>Unknown email type</pre>", status_code=404)
    except Exception as e:  # noqa: BLE001
        return HTMLResponse(f"<pre>Could not build preview: {e}</pre>", status_code=500)
    return HTMLResponse(html.replace('src="cid:', 'src="/media/'))


# ---------- Settings save ----------

def _split_list(raw: str) -> list[str]:
    return [x.strip() for x in raw.replace("\n", ",").split(",") if x.strip()]


@app.post("/settings/save")
async def save_settings(request: Request):
    form = await request.form()
    cfg = config.load()
    f = lambda k, d="": str(form.get(k, d)).strip()  # noqa: E731
    fint = lambda k, d=0: int(form.get(k) or d)      # noqa: E731
    fb = lambda k: form.get(k) == "on"               # noqa: E731

    cfg["server_name"] = f("server_name", "Media Server") or "Media Server"
    from .i18n import LANGUAGES
    if f("language") in LANGUAGES:
        cfg["language"] = f("language")
    cfg["app"]["base_url"] = f("app_base_url").rstrip("/")
    cfg["app"]["archive_domain"] = (f("app_archive_domain")
                                    .replace("https://", "").replace("http://", "")
                                    .strip("/ ").lower())
    cfg["cloudinary"].update(cloud_name=f("cloudinary_cloud_name"))
    if f("cloudinary_api_key"):
        cfg["cloudinary"]["api_key"] = f("cloudinary_api_key")
    if f("cloudinary_api_secret"):
        cfg["cloudinary"]["api_secret"] = f("cloudinary_api_secret")
    cfg["smtp"].update(host=f("smtp_host"), port=fint("smtp_port", 587),
                       username=f("smtp_username"),
                       use_tls=fb("smtp_use_tls"), use_ssl=fb("smtp_use_ssl"),
                       from_name=f("smtp_from_name"), from_email=f("smtp_from_email"))
    if f("smtp_password"):
        cfg["smtp"]["password"] = f("smtp_password")
    dv = cfg["delivery"]
    dv["quiet_enabled"] = fb("quiet_enabled")
    dv["quiet_start"] = max(0, min(23, fint("quiet_start", 22)))
    dv["quiet_end"] = max(0, min(23, fint("quiet_end", 8)))
    dv["batch_minutes"] = max(0, fint("batch_minutes", 0))
    dv["skip_bounced"] = fb("skip_bounced")
    bc = cfg["bounces"]
    bc.update(imap_enabled=fb("imap_enabled"), imap_host=f("imap_host"),
              imap_port=fint("imap_port", 993), imap_user=f("imap_user"),
              imap_folder=f("imap_folder") or "INBOX", imap_verify_tls=not fb("imap_insecure"))
    if f("imap_password"):
        bc["imap_password"] = f("imap_password")
    wo = cfg["webhooks_out"]
    wo["urls"] = str(form.get("webhooks_out_urls", "")).strip()
    if f("webhooks_out_secret"):
        wo["secret"] = f("webhooks_out_secret")
    mq = cfg["mqtt"]
    mq.update(enabled=fb("mqtt_enabled"), host=f("mqtt_host"), port=fint("mqtt_port", 1883),
              username=f("mqtt_username"), topic=f("mqtt_topic") or "mediamailer",
              discovery=fb("mqtt_discovery"))
    if f("mqtt_password"):
        mq["password"] = f("mqtt_password")
    cfg["wizarr"]["send_welcome"] = fb("wizarr_send_welcome")
    if f("wizarr_secret"):
        cfg["wizarr"]["secret"] = f("wizarr_secret")
    cfg["push"]["enabled"] = fb("push_enabled")
    if f("push_admin_urls"):
        cfg["push"]["admin_urls"] = str(form.get("push_admin_urls", "")).strip()
    if fb("push_admin_clear"):
        cfg["push"]["admin_urls"] = ""

    cfg["plex"].update(url=f("plex_url"))
    if f("plex_token"):
        cfg["plex"]["token"] = f("plex_token")
    cfg["tautulli"].update(url=f("tautulli_url"))
    if f("tautulli_api_key"):
        cfg["tautulli"]["api_key"] = f("tautulli_api_key")
    if f("app_theme") in themes.THEMES:
        cfg["app"]["theme"] = f("app_theme")
    if "overseerr_flavor" in form:
        cfg["overseerr"]["flavor"] = f("overseerr_flavor")
    mtype = f("media_server_type") or "plex"
    cfg["media_server"].update(type=mtype if mtype in ("plex", "jellyfin", "emby", "silo", "none") else "plex",
                               url=f("media_server_url").rstrip("/"))
    if f("media_server_api_key"):
        cfg["media_server"]["api_key"] = f("media_server_api_key")
    wh = cfg.setdefault("watch_history", {"provider": "auto", "url": "", "api_key": ""})
    wprov = f("watch_history_provider") or wh.get("provider") or "auto"
    wh.update(provider=wprov if wprov in ("auto", "playback_reporting", "jellystat", "silo", "none") else "auto",
              url=f("watch_history_url").rstrip("/"))
    if f("watch_history_api_key"):
        wh["api_key"] = f("watch_history_api_key")
    cfg["overseerr"].update(url=f("overseerr_url"), public_url=f("overseerr_public_url").rstrip("/"))
    if f("overseerr_api_key"):
        cfg["overseerr"]["api_key"] = f("overseerr_api_key")
    cfg["shelfarr"].update(url=f("shelfarr_url"))
    if f("shelfarr_api_token"):
        cfg["shelfarr"]["api_token"] = f("shelfarr_api_token")
    from .integrations import registry as extras_registry
    extras_registry.save_form(cfg, f)
    if cfg.get("maintainerr"):
        try:
            cfg["maintainerr"]["days"] = max(1, min(90, int(cfg["maintainerr"].get("days") or 14)))
        except (TypeError, ValueError):
            cfg["maintainerr"]["days"] = 14
    cfg["organizr"].update(url=f("organizr_url"))
    if f("organizr_api_key"):
        cfg["organizr"]["api_key"] = f("organizr_api_key")
    cfg["audiobookshelf"].update(url=f("audiobookshelf_url"))
    if f("audiobookshelf_api_token"):
        cfg["audiobookshelf"]["api_token"] = f("audiobookshelf_api_token")
    cfg["kavita"].update(url=f("kavita_url"))
    if f("kavita_api_key"):
        cfg["kavita"]["api_key"] = f("kavita_api_key")
    cfg["bindery"].update(url=f("bindery_url"), username=f("bindery_username"))
    if f("bindery_api_key"):
        cfg["bindery"]["api_key"] = f("bindery_api_key")
    if f("bindery_password"):
        cfg["bindery"]["password"] = f("bindery_password")
    cfg.setdefault("bookshelf", {}).update(url=f("bookshelf_url").rstrip("/"))
    if f("bookshelf_api_key"):
        cfg["bookshelf"]["api_key"] = f("bookshelf_api_key")
    if fb("requests_forward_clear"):
        cfg["requests"]["forward_url"] = ""
    elif f("requests_forward_url"):
        cfg["requests"]["forward_url"] = f("requests_forward_url")

    cfg["books"].update(
        in_digest=fb("books_in_digest"),
        digest_limit=fint("books_digest_limit", 10),
        in_wrapped=fb("books_in_wrapped"),
        in_report=fb("books_in_report"),
        follow_alerts=fb("books_follow_alerts"),
        follow_check_minutes=fint("books_follow_check_minutes", 180),
    )
    cfg["forgotten"].update(
        enabled=fb("forgotten_enabled"),
        min_age_days=fint("forgotten_min_age_days", 30),
        stagger_days=fint("forgotten_stagger_days", 7),
        max_per_run=fint("forgotten_max_per_run", 10),
        check_hour=fint("forgotten_check_hour", 10),
        subject=f("forgotten_subject") or "Still want to watch {title}?",
        title=f("forgotten_title") or "Still want to watch this?",
        message=f("forgotten_message"),
        in_report=fb("forgotten_in_report"),
    )
    cfg["stats"].update(
        forgotten_months=fint("stats_forgotten_months", 12),
        never_watched_min_age_days=fint("stats_never_watched_min_age_days", 30),
        leaderboard_days=fint("stats_leaderboard_days", 30),
        leaderboard_limit=fint("stats_leaderboard_limit", 10),
        growth_weeks=fint("stats_growth_weeks", 12),
        accountability_days=fint("stats_accountability_days", 0),
        in_report=fb("stats_in_report"),
        list_limit=fint("stats_list_limit", 25),
    )
    stats_job.clear_cache()

    cfg["email_theme"].update(
        accent=f("theme_accent") or "#c8ccd2",
        bg=f("theme_bg") or "#000000",
        card_bg=f("theme_card_bg") or "#0a0a0a",
        header_title=f("theme_header_title"),
        header_align=f("theme_header_align", "left") or "left",
        footer_text=f("theme_footer_text"),
    )

    cfg["requests"].update(
        enabled=fb("requests_enabled"),
        notify_on=form.getlist("requests_notify_on") or cfg["requests"]["notify_on"],
        bcc_admin=fb("requests_bcc_admin"),
        admin_copies=fb("requests_admin_copies"),
    )
    cfg["inactivity"].update(
        enabled=fb("inactivity_enabled"),
        warn_after_days=fint("inactivity_warn_days", 30),
        check_hour=fint("inactivity_check_hour", 9),
        resend_every_days=fint("inactivity_resend_days", 7),
        remove_after_days=fint("inactivity_remove_days", 0),
        subject=f("inactivity_subject") or cfg["inactivity"]["subject"],
        message=f("inactivity_message") or cfg["inactivity"]["message"],
        exempt_users=_split_list(f("inactivity_exempt")),
    )
    cfg["admin"].update(
        enabled=fb("admin_enabled"),
        admin_emails=_split_list(f("admin_emails")),
        check_interval_min=fint("admin_interval", 5),
        check_plex=fb("admin_check_plex"),
        check_tautulli=fb("admin_check_tautulli"),
        check_overseerr=fb("admin_check_overseerr"),
        alert_on_recovery=fb("admin_recovery"),
        stream_count_alert=fint("admin_stream_alert", 0),
        check_remote_access=fb("admin_check_remote"),
    )
    cfg["welcome"].update(
        enabled=fb("welcome_enabled"),
        subject=f("welcome_subject") or cfg["welcome"]["subject"],
        message=f("welcome_message") or cfg["welcome"]["message"],
    )
    cfg["wrapped"].update(
        enabled=fb("wrapped_enabled"),
        period=f("wrapped_period", "monthly"),
        hour=fint("wrapped_hour", 10),
        subject=f("wrapped_subject") or cfg["wrapped"]["subject"],
    )
    cfg["admin_report"].update(
        enabled=fb("report_enabled"),
        day_of_week=f("report_day", "mon"),
        hour=fint("report_hour", 9),
        include_requests=fb("report_requests"),
        include_book_requests=fb("report_book_requests"),
        include_uptime=fb("report_uptime"),
        include_transcodes=fb("report_transcodes"),
    )
    cfg["status_monitor"].update(
        enabled=fb("status_enabled"),
        external_url=f("status_url"),
        external_name=f("status_name") or cfg["status_monitor"]["external_name"],
        fails_before_notice=fint("status_fails", 2),
        check_interval_min=fint("status_interval", 2),
        notify_users=fb("status_notify_users"),
        cooldown_hours=fint("status_cooldown", 6),
        down_subject=f("status_down_subject") or cfg["status_monitor"]["down_subject"],
        down_message=f("status_down_message") or cfg["status_monitor"]["down_message"],
        up_subject=f("status_up_subject") or cfg["status_monitor"]["up_subject"],
        up_message=f("status_up_message") or cfg["status_monitor"]["up_message"],
    )
    cfg["arr"].update(
        sonarr_url=f("sonarr_url"),
        radarr_url=f("radarr_url"),
        calendar_enabled=fb("calendar_enabled"),
        calendar_day=f("calendar_day", "sun"),
        calendar_hour=fint("calendar_hour", 18),
        calendar_recipients_mode=f("calendar_recipients_mode", "all_users"),
        calendar_custom=_split_list(f("calendar_custom")),
        failed_alerts=fb("failed_alerts"),
    )
    if f("sonarr_api_key"):
        cfg["arr"]["sonarr_api_key"] = f("sonarr_api_key")
    if f("radarr_api_key"):
        cfg["arr"]["radarr_api_key"] = f("radarr_api_key")
    cfg["follows"].update(
        enabled=fb("follows_enabled"),
        check_interval_min=fint("follows_interval", 30),
        watchlist_autofollow=fb("watchlist_autofollow"),
        watchlist_user=f("watchlist_user"),
        auto_follow_requests=fb("auto_follow_requests"),
    )
    cfg["unraid_mon"].update(
        parity_enabled=fb("parity_enabled"),
        disk_enabled=fb("disk_enabled"),
        disk_threshold_pct=fint("disk_threshold", 10),
    )
    cfg["goodbye"].update(
        subject=f("goodbye_subject") or cfg["goodbye"]["subject"],
        message=f("goodbye_message") or cfg["goodbye"]["message"],
    )

    config.save(cfg)
    scheduler.reschedule()
    return RedirectResponse("/settings?saved=1", status_code=303)


# ---------- Digests CRUD ----------

@app.post("/digests/save")
async def save_digest(request: Request):
    form = await request.form()
    cfg = config.load()
    did = str(form.get("id", "")).strip() or f"d{secrets.token_hex(3)}"
    d = None
    for existing in cfg["digests"]:
        if existing["id"] == did:
            d = existing
            break
    if d is None:
        d = config.default_digest(did)
        cfg["digests"].append(d)

    f = lambda k, dv="": str(form.get(k, dv)).strip()  # noqa: E731
    fint = lambda k, dv=0: int(form.get(k) or dv)      # noqa: E731
    try:
        sections = json.loads(str(form.get("sections_json") or "[]"))
        assert isinstance(sections, list)
    except (json.JSONDecodeError, AssertionError):
        sections = d.get("sections", [])

    d.update(
        name=f("name") or "Digest",
        enabled=form.get("enabled") == "on",
        schedule=f("schedule", "weekly"),
        day_of_week=f("day_of_week", "fri"),
        hour=fint("hour", 18), minute=fint("minute", 0),
        lookback_days=fint("lookback_days", 7),
        subject=f("subject") or d["subject"],
        intro=f("intro") or d["intro"],
        include_posters=form.get("include_posters") == "on",
        personalize=form.get("personalize") == "on",
        recipients_mode=f("recipients_mode", "all_users"),
        custom_recipients=_split_list(f("custom_recipients")),
        libraries_exclude=_split_list(f("libraries_exclude")),
        sections=sections,
    )
    config.save(cfg)
    scheduler.reschedule()
    return RedirectResponse("/digests?saved=1", status_code=303)


@app.post("/digests/delete")
async def delete_digest(request: Request):
    form = await request.form()
    did = str(form.get("id", ""))
    cfg = config.load()
    cfg["digests"] = [d for d in cfg["digests"] if d["id"] != did]
    config.save(cfg)
    scheduler.reschedule()
    return RedirectResponse("/digests", status_code=303)


# ---------- Actions (friendly JSON for toasts) ----------

@app.post("/action/test-email")
async def action_test_email(request: Request):
    form = await request.form()
    cfg = config.load()
    to = str(form.get("to", "")).strip() or cfg["smtp"]["from_email"]
    if not to:
        return JSONResponse({"ok": False, "message": "No recipient — set a From email in Settings first."})
    html = mailer.render("admin_alert.html", server_name=cfg.get("server_name", "Media Server"),
                         theme=cfg.get("email_theme", {}),
                         headline="Test email ✅", detail="If you can read this, SMTP is working.",
                         recovered=True, checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                         footer_note="Test message from MediaMailer.")
    ok = mailer.send(cfg, "test", to, "MediaMailer test email", html)
    return JSONResponse({"ok": ok, "message": f"Test email sent to {to}." if ok
                         else "Send failed — check SMTP settings and the Logs page."})


@app.post("/action/run-digest/{did}")
def action_run_digest(did: str):
    cfg = config.load()
    for d in cfg.get("digests", []):
        if d["id"] == did:
            return JSONResponse(digest.run_one(cfg, d, force=True))
    return JSONResponse({"ok": False, "message": "Digest not found."})


@app.post("/action/run-inactivity")
def action_run_inactivity():
    cfg = config.load()
    if not cfg["inactivity"]["enabled"]:
        return JSONResponse({"ok": False, "message": "Inactivity emails are disabled — enable them in Settings first."})
    r = inactivity.run(cfg)
    warned, flagged = r.get("warned", []), r.get("flagged", [])
    if not warned and not flagged:
        return JSONResponse({"ok": True, "message": "Checked all users — nobody has crossed the inactivity threshold."})
    parts = []
    if warned:
        parts.append(f"warned {', '.join(warned)}")
    if flagged:
        parts.append(f"flagged {', '.join(flagged)}")
    return JSONResponse({"ok": True, "message": "Inactivity check: " + "; ".join(parts) + "."})


@app.post("/action/run-health")
def action_run_health():
    cfg = config.load()
    if not cfg["admin"]["enabled"]:
        return JSONResponse({"ok": False, "message": "Admin alerts are disabled — enable them in Settings and add an admin email."})
    if not cfg["admin"]["admin_emails"]:
        return JSONResponse({"ok": False, "message": "No admin email set — add one in Settings → Admin alerts."})
    r = health.run(cfg)
    if r.get("skipped"):
        return JSONResponse({"ok": False, "message": "Health check skipped — check Settings → Admin alerts."})
    parts = [f"{k}: {v}" for k, v in r.items()]
    return JSONResponse({"ok": True, "message": "Health check ran — " + ", ".join(parts) + "."})


@app.post("/action/test-digest/{did}")
def action_test_digest(did: str):
    cfg = config.load()
    for d in cfg.get("digests", []):
        if d["id"] == did:
            return JSONResponse(digest.run_one(cfg, d, force=True, test_to_admins=True))
    return JSONResponse({"ok": False, "message": "Digest not found."})


@app.post("/action/run-report")
def action_run_report():
    r = reports.run(config.load(), force=True)
    if r.get("error"):
        return JSONResponse({"ok": False, "message": r["error"]})
    return JSONResponse({"ok": True, "message": f"Report with {r.get('sections', 0)} sections sent to {r.get('sent', 0)} admin(s)."})


@app.post("/action/run-wrapped")
def action_run_wrapped():
    r = wrapped.run(config.load(), force=True)
    if r.get("error"):
        return JSONResponse({"ok": False, "message": r["error"]})
    return JSONResponse({"ok": True, "message": f"Recap sent to {r.get('sent', 0)} users."})


@app.post("/action/run-welcome")
def action_run_welcome():
    r = welcome.run(config.load())
    if r.get("seeded"):
        return JSONResponse({"ok": True, "message": "Baseline seeded — existing users won't be emailed; only future new users will."})
    w = r.get("welcomed", [])
    return JSONResponse({"ok": True, "message": f"Welcomed: {', '.join(w) if w else 'no new users found.'}"})


@app.post("/action/send-calendar")
def action_send_calendar():
    return JSONResponse(arr_jobs.calendar_run(config.load(), force=True))


@app.post("/action/run-status")
def action_run_status():
    cfg = config.load()
    if not cfg["status_monitor"]["enabled"]:
        return JSONResponse({"ok": False, "message": "Status monitor is disabled — enable it in Settings first."})
    r = status_monitor.run(cfg)
    if r.get("error"):
        return JSONResponse({"ok": False, "message": r["error"]})
    st = r.get("status", "?")
    return JSONResponse({"ok": st == "up", "message": f"Checked now: service is {st.upper()}."
                         + (f" ({r.get('fails')} consecutive fails)" if st == "down" else "")})


@app.post("/action/send-goodbye")
async def action_send_goodbye(request: Request):
    form = await request.form()
    uname = str(form.get("username", "")).strip()
    cfg = config.load()
    user = next((u for u in userdir.get_users(cfg) if u["username"] == uname), None)
    if not user or not user["email"]:
        return JSONResponse({"ok": False, "message": f"No email on file for {uname}."})
    server_name = cfg.get("server_name", "Media Server")
    html = mailer.render("goodbye.html", server_name=server_name,
                         theme=emailmeta.theme_for(cfg, "goodbye"),
                         friendly_name=user["friendly_name"],
                         title=emailmeta.text(cfg, "goodbye", "title",
                                              friendly_name=user["friendly_name"]),
                         message=emailmeta.text(cfg, "goodbye", "message",
                                                friendly_name=user["friendly_name"]),
                         footer_note="Access notice.")
    ok = mailer.send(cfg, "goodbye", user["email"],
                     emailmeta.text(cfg, "goodbye", "subject",
                                    friendly_name=user["friendly_name"]), html)
    if ok:
        db.set_flagged(uname, False)
        db.clear_inactivity(uname)
    return JSONResponse({"ok": ok, "message": f"Goodbye email sent to {uname} and flag cleared." if ok
                         else "Send failed — check SMTP and Logs."})


@app.post("/action/detect-server-name")
def action_detect_name():
    cfg = config.load()
    from . import media as msrc
    try:
        name = (msrc.jellyfin(cfg).server_name() if msrc.is_jelly(cfg)
                else plex_server_name(cfg["plex"]["url"], cfg["plex"]["token"]))
    except Exception:  # noqa: BLE001
        name = ""
    if name:
        cfg["server_name"] = name
        config.save(cfg)
        return JSONResponse({"ok": True, "message": f"Server name set to '{name}'.", "reload": True})
    return JSONResponse({"ok": False, "message": f"Could not reach {names(cfg)['server_or']}. Check its URL and key."})


# ---------- Connection tests ----------

@app.post("/settings/api-token")
async def create_api_token(request: Request):
    body = await request.json()
    cfg = config.load()
    token = api_v1.new_token(cfg, str(body.get("name") or "Home Assistant"))
    config.save(cfg)
    return JSONResponse({"ok": True, "token": token,
                         "message": "Token created. Copy it now: it won't be shown again."})


@app.post("/settings/api-token/revoke")
async def revoke_api_token(request: Request):
    form = await request.form()
    cfg = config.load()
    tid = str(form.get("id", ""))
    cfg["api"]["tokens"] = [t for t in cfg["api"]["tokens"] if t.get("id") != tid]
    config.save(cfg)
    return RedirectResponse("/settings#integrations", status_code=303)


@app.post("/api/test-webhook-out")
def test_webhook_out():
    from . import events
    n = events.emit(config.load(), "test", {"message": "Hello from MediaMailer"}, wait=True)
    return JSONResponse({"ok": bool(n), "message": f"Sent a test event to {n} URL(s)." if n
                         else "No webhook URLs saved yet."})


@app.post("/api/test-mqtt")
def test_mqtt():
    from . import mqtt
    ok, msg = mqtt.publish(config.load())
    return JSONResponse({"ok": ok, "message": msg})


@app.post("/api/test-push")
async def api_test_push(request: Request):
    from . import push
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}
    urls = str(body.get("urls") or "").strip() or config.load()["push"]["admin_urls"]
    ok, msg = push.send(urls, "MediaMailer test", "Push notifications are working.")
    return JSONResponse({"ok": ok, "message": msg})


@app.post("/api/instances/{action}")
async def instances_edit(action: str, request: Request):
    """Additional connections of a service: save, delete or test one."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "message": "Invalid request."}, status_code=400)
    cfg = config.load()
    if action == "test":
        old = instances.find(cfg, str(body.get("id") or ""))
        entry, scratch, error = instances.build(body, old)
        if error:
            return JSONResponse({"ok": False, "message": error})
        messages = []
        for service, extra in instances.tests(entry):
            d = json.loads((await run_in_threadpool(_test_service, service, scratch, extra)).body)
            messages.append(d["message"])
            if not d["ok"]:
                return JSONResponse({"ok": False, "message": " ".join(messages)})
        return JSONResponse({"ok": True, "message": " ".join(messages) or "Nothing to test."})
    if action == "save":
        error = instances.save(cfg, body)
        if error:
            return JSONResponse({"ok": False, "message": error}, status_code=400)
    elif action == "delete":
        if not instances.remove(cfg, str(body.get("id") or "")):
            return JSONResponse({"ok": False, "message": "That connection no longer exists."}, status_code=404)
    else:
        return JSONResponse({"ok": False, "message": "Unknown action."}, status_code=404)
    config.save(cfg)
    try:
        scheduler.reschedule()
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse({"ok": True, "message": "Saved." if action == "save" else "Removed.",
                         "wizard": wizard.state(config.load())})


@app.post("/api/test/{service}")
async def api_test(service: str, request: Request):
    """Tests the values currently in the form (falls back to saved config)."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}
    return await run_in_threadpool(_test_service, service, config.load(), body)


def _test_service(service: str, cfg: dict, body: dict) -> JSONResponse:
    def val(key: str, saved: str) -> str:
        v = str(body.get(key, "")).strip()
        return v if v and not v.startswith("•") else saved

    try:
        if service == "plex":
            url = val("url", cfg["plex"]["url"])
            token = val("token", cfg["plex"]["token"])
            if plex_up(url, token):
                name = plex_server_name(url, token)
                return JSONResponse({"ok": True, "message": f"Connected to Plex{' — ' + name if name else ''}."})
            return JSONResponse({"ok": False, "message": "Plex did not respond — check URL/token."})

        from .integrations import registry as extras_registry
        if service in extras_registry.BY_KEY:
            spec = extras_registry.BY_KEY[service]
            block = dict(cfg.get(service) or {})
            for name, _l, _s, _p in spec["fields"]:
                block[name] = val(name, str(block.get(name, "") or ""))
            c = spec["make"](block)
            if not c.configured:
                return JSONResponse({"ok": False, "message": f"{spec['label']}: fill in the fields first."})
            if not c.ping():
                return JSONResponse({"ok": False, "message": f"{spec['label']} did not respond. Check the URL and credentials."})
            try:
                msg = extras_registry.summary(service, c)
            except Exception as e:  # noqa: BLE001
                msg = f"Connected to {spec['label']}, but reading data failed: {str(e)[:120]}"
            return JSONResponse({"ok": True, "message": msg})

        if service == "watch_history":
            from . import media as msrc
            tmp = json.loads(json.dumps(cfg))
            wh = tmp.setdefault("watch_history", {})
            wh.update(provider=str(body.get("provider") or wh.get("provider") or "auto"),
                      url=val("url", wh.get("url", "")), api_key=val("api_key", wh.get("api_key", "")))
            if body.get("server_type"):
                tmp["media_server"]["type"] = str(body["server_type"])
            name = msrc.history_provider_name(tmp)
            if name == "none":
                return JSONResponse({"ok": False, "message": "No watch history source: pick one for this media server."})
            hs = msrc.history_source(tmp)
            label = msrc.history_label(tmp)
            if not hs.configured:
                return JSONResponse({"ok": False, "message": f"{label}: enter the URL and API key first."})
            if not hs.ping():
                hint = (" Is the Playback Reporting plugin installed on the media server?"
                        if name == "playback_reporting" else " Check the URL and API key.")
                return JSONResponse({"ok": False, "message": f"{label} did not respond.{hint}"})
            n = len(hs.plays(time.time() - 30 * 86400))
            return JSONResponse({"ok": True, "message": f"Connected to {label}: {n} plays in the last 30 days."})

        if service in ("jellyfin", "emby", "silo"):
            from .integrations.jellyfin import Jellyfin
            ms = cfg["media_server"]
            jf = Jellyfin(val("url", ms["url"]), val("api_key", ms["api_key"]), flavor=service)
            if not jf.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if jf.ping():
                n = len(jf.users())
                name = jf.server_name()
                return JSONResponse({"ok": True, "message": f"Connected to {jf.label}{' — ' + name if name else ''}: {n} users."})
            return JSONResponse({"ok": False, "message": f"{jf.label} did not respond. Check the URL and API key."})

        if service == "tautulli":
            t = Tautulli(val("url", cfg["tautulli"]["url"]), val("api_key", cfg["tautulli"]["api_key"]))
            if not t.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if t.ping():
                n = len(t.users())
                return JSONResponse({"ok": True, "message": f"Connected to Tautulli — {n} users found."})
            return JSONResponse({"ok": False, "message": "Tautulli did not respond — check URL/API key."})

        if service == "overseerr":
            o = Overseerr(val("url", cfg["overseerr"]["url"]), val("api_key", cfg["overseerr"]["api_key"]))
            if not o.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if o.ping():
                n = len(o.users())
                return JSONResponse({"ok": True, "message": f"Connected to {names(cfg)['seerr']} — {n} users found."})
            return JSONResponse({"ok": False, "message": f"{names(cfg)['seerr']} did not respond — check URL/API key."})

        if service == "shelfarr":
            sh = Shelfarr(val("url", cfg["shelfarr"]["url"]),
                          val("api_token", cfg["shelfarr"]["api_token"]))
            if not sh.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API token first."})
            if sh.ping():
                n = len(sh.open_requests(limit=100))
                return JSONResponse({"ok": True, "message": f"Connected to Shelfarr \u2014 {n} open book requests."})
            return JSONResponse({"ok": False, "message": "Shelfarr did not respond \u2014 check URL/API token."})

        if service == "audiobookshelf":
            a = Audiobookshelf(val("url", cfg["audiobookshelf"]["url"]),
                               val("api_token", cfg["audiobookshelf"]["api_token"]))
            if not a.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API token first."})
            if a.ping():
                libs = a.libraries()
                return JSONResponse({"ok": True, "message":
                                     f"Connected to Audiobookshelf — {len(libs)} libraries."})
            return JSONResponse({"ok": False, "message":
                                 "Audiobookshelf did not respond — check URL/API token."})

        if service == "kavita":
            k = Kavita(val("url", cfg["kavita"]["url"]),
                       val("api_key", cfg["kavita"]["api_key"]))
            if not k.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if k.ping():
                libs = k.libraries()
                return JSONResponse({"ok": True, "message":
                                     f"Connected to Kavita — {len(libs)} libraries."})
            return JSONResponse({"ok": False, "message":
                                 "Kavita did not respond — check URL/API key."})

        if service == "bindery":
            b = Bindery(val("url", cfg["bindery"]["url"]),
                        val("api_key", cfg["bindery"]["api_key"]),
                        val("username", cfg["bindery"]["username"]),
                        val("password", cfg["bindery"]["password"]))
            if not b.configured:
                return JSONResponse({"ok": False, "message":
                                     "Enter a URL and either an API key or a username/password."})
            if b.ping():
                c = b.counts()
                return JSONResponse({"ok": True, "message":
                                     f"Connected to Bindery — {c.get('books', 0)} books, "
                                     f"{c.get('authors', 0)} authors."})
            return JSONResponse({"ok": False, "message":
                                 "Bindery did not respond — check URL and credentials."})

        if service == "bookshelf":
            bs = Bookshelf(val("url", cfg["bookshelf"]["url"]), val("api_key", cfg["bookshelf"]["api_key"]))
            if not bs.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if bs.ping():
                c = bs.counts()
                return JSONResponse({"ok": True, "message":
                                     f"Connected to {bs.version() or 'Bookshelf'} — {c.get('books', 0)} books, "
                                     f"{c.get('authors', 0)} authors, {c.get('have', 0)} on disk."})
            return JSONResponse({"ok": False, "message": "Bookshelf did not respond — check URL/API key."})

        if service == "organizr":
            z = Organizr(val("url", cfg["organizr"]["url"]), val("api_key", cfg["organizr"]["api_key"]))
            if not z.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            users = z.users()
            if users:
                return JSONResponse({"ok": True, "message": f"Connected to Organizr — {len(users)} users found."})
            if z.ping():
                return JSONResponse({"ok": True, "message": "Connected to Organizr (no users returned)."})
            return JSONResponse({"ok": False, "message": "Organizr did not respond — check URL/API token."})

        if service == "smtp":
            host = val("host", cfg["smtp"]["host"])
            port = int(body.get("port") or cfg["smtp"]["port"] or 587)
            username = val("username", cfg["smtp"]["username"])
            password = str(body.get("password", "")).strip() or cfg["smtp"]["password"]
            use_ssl = bool(body.get("use_ssl", cfg["smtp"]["use_ssl"]))
            use_tls = bool(body.get("use_tls", cfg["smtp"]["use_tls"]))
            if not host:
                return JSONResponse({"ok": False, "message": "Enter an SMTP host first."})
            try:
                server = (smtplib.SMTP_SSL(host, port, timeout=15) if use_ssl
                          else smtplib.SMTP(host, port, timeout=15))
                with server:
                    if use_tls and not use_ssl:
                        server.starttls()
                    if username:
                        server.login(username, password)
                return JSONResponse({"ok": True, "message": f"SMTP connection to {host}:{port} succeeded"
                                     + (" (login OK)." if username else " (no auth).")})
            except smtplib.SMTPAuthenticationError:
                return JSONResponse({"ok": False, "message": "SMTP connected but login failed — check username/password (Gmail needs an app password)."})
            except Exception as e:  # noqa: BLE001
                return JSONResponse({"ok": False, "message": f"SMTP connection failed: {e}"})

        if service == "cloudinary":
            from .integrations.cloudinary import Cloudinary
            cl = Cloudinary(val("cloud_name", cfg["cloudinary"]["cloud_name"]),
                            val("api_key", cfg["cloudinary"]["api_key"]),
                            str(body.get("api_secret", "")).strip() or cfg["cloudinary"]["api_secret"])
            if not cl.configured:
                return JSONResponse({"ok": False, "message": "Enter cloud name, API key, and API secret first."})
            if cl.ping():
                return JSONResponse({"ok": True, "message": f"Connected to Cloudinary ({cl.cloud_name}) — posters will be CDN-hosted."})
            return JSONResponse({"ok": False, "message": "Cloudinary rejected the credentials — copy them from Tautulli → Settings → Notifications → Image Hosting."})

        if service in ("sonarr", "radarr"):
            a = Arr(val("url", cfg["arr"][f"{service}_url"]),
                    val("api_key", cfg["arr"][f"{service}_api_key"]))
            if not a.configured:
                return JSONResponse({"ok": False, "message": "Enter a URL and API key first."})
            if a.ping():
                n = len(a.calendar(7))
                return JSONResponse({"ok": True, "message": f"Connected to {service.capitalize()} — {n} items on the 7-day calendar."})
            return JSONResponse({"ok": False, "message": f"{service.capitalize()} did not respond — check URL/API key."})

        if service == "status":
            url = val("url", cfg["status_monitor"]["external_url"])
            if not url:
                return JSONResponse({"ok": False, "message": "Enter your external URL first."})
            up = status_monitor._external_up(url)
            return JSONResponse({"ok": up, "message": f"{url} is {'reachable' if up else 'NOT reachable'} from the server."})

        if service == "unraid":
            if unraid.available():
                n = len(unraid.disks())
                p = unraid.parity_status() or {}
                return JSONResponse({"ok": True, "message": f"Unraid state mounted — {n} data disks visible, parity {'running' if p.get('running') else 'idle'}."})
            return JSONResponse({"ok": False, "message": "Not mounted — add a read-only path mapping /var/local/emhttp → /unraid to the container."})

        return JSONResponse({"ok": False, "message": f"Unknown service '{service}'."}, status_code=404)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Test failed: {e}"})


# ---------- Users ----------

@app.post("/users/save")
async def save_user(request: Request):
    form = await request.form()
    username = str(form.get("username", "")).strip()
    if username:
        cfg = config.load()
        ov = cfg["user_overrides"].setdefault(username, {})
        if "email" in form:
            ov["email"] = str(form["email"]).strip()
        ov["digest_optout"] = form.get("digest_optout") == "on"
        ov["inactivity_optout"] = form.get("inactivity_optout") == "on"
        ov["calendar_optout"] = form.get("calendar_optout") == "on"
        ov["notify_via"] = str(form.get("notify_via") or "email")
        if "push_url" in form and str(form.get("push_url", "")).strip() != "••••••":
            ov["push_url"] = str(form.get("push_url", "")).strip()
        config.save(cfg)
    return JSONResponse({"ok": bool(username), "message": "Saved." if username else "No user given."})


@app.post("/api/users/{action}")
async def users_edit(action: str, request: Request):
    """Import people from a service, join accounts, split them again, or forget an imported one."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "message": "Invalid request."}, status_code=400)
    cfg = config.load()
    name, source = str(body.get("username") or ""), str(body.get("source") or "")
    if action in ("preview", "import"):
        service = next((x for x in people.sources(cfg) if x["id"] == source), None)
        if not service:
            return JSONResponse({"ok": False, "message": "That service isn't connected."}, status_code=404)
        try:
            if action == "preview":
                return JSONResponse({"ok": True, "label": service["label"], "users": await run_in_threadpool(people.preview, cfg, source)})
            n = await run_in_threadpool(people.do_import, cfg, source, [p for p in body.get("picks") or [] if isinstance(p, dict)])
        except Exception as e:  # noqa: BLE001
            code = getattr(getattr(e, "response", None), "status_code", 0)
            why = "its key isn't allowed to list users (it may need an admin's)" if code in (401, 403) else "it didn't answer"
            return JSONResponse({"ok": False, "message": f"Couldn't get users from {service['label']}: {why}."}, status_code=502)
        message = f"Imported {n} {'person' if n == 1 else 'people'} from {service['label']}."
    elif action == "merge":
        names = [str(x) for x in body.get("usernames") or []]
        main, email = str(body.get("main") or ""), str(body.get("email") or "").strip()
        known = {u["username"] for u in await run_in_threadpool(userdir.get_users, cfg)}
        if len(set(names)) < 2 or main not in names or not known.issuperset(names):
            return JSONResponse({"ok": False, "message": "Pick at least two people, and which name to keep."}, status_code=400)
        people.merge(cfg, main, names, email)
        message = f"Merged into {main}."
    elif action == "separate":
        people.separate(cfg, name)
        message = f"{name} is separate again."
    elif action == "remove":
        if not people.remove(cfg, name):
            return JSONResponse({"ok": False, "message": "Only imported people can be removed."}, status_code=400)
        message = f"Removed {name}."
    else:
        return JSONResponse({"ok": False, "message": "Unknown action."}, status_code=404)
    config.save(cfg)
    stats_job.clear_cache()
    return JSONResponse({"ok": True, "message": message, "reload": True})


@app.post("/users/clear-bounce")
async def clear_bounce(request: Request):
    form = await request.form()
    db.bounce_clear(str(form.get("email", "")))
    return RedirectResponse(str(form.get("back") or "/users"), status_code=303)


@app.post("/action/flush-outbox")
def flush_outbox_now():
    n = mailer.flush_outbox(config.load(), force=True)
    return JSONResponse({"ok": True, "message": f"Sent {n} held email{'s' if n != 1 else ''}."})


@app.post("/users/unflag")
async def unflag_user(request: Request):
    form = await request.form()
    db.set_flagged(str(form.get("username", "")), False)
    return RedirectResponse("/users", status_code=303)


# ---------- Overseerr webhook ----------

def _is_private(request: Request) -> bool:
    """From the local network. A request forwarded by a reverse proxy could
    come from anywhere, so it only counts if the proxy says the client is
    private too (the last X-Forwarded-For hop, which the proxy added)."""
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    if (request.headers.get("x-forwarded-for") or request.headers.get("forwarded")) \
            and not auth.via_proxy(request):
        return False   # forwarded by something we don't trust: origin unknown
    if auth.via_proxy(request) and (request.headers.get("x-forwarded-for") or request.headers.get("cf-connecting-ip")):
        try:
            ip = ipaddress.ip_address(auth.client_ip(request))
        except ValueError:
            return False
    return ip.is_private or ip.is_loopback


def _find(obj, keys):
    """First value for any of `keys` anywhere in a nested dict/list."""
    if isinstance(obj, dict):
        for k in keys:
            if obj.get(k):
                return obj[k]
        for v in obj.values():
            r = _find(v, keys)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, keys)
            if r:
                return r
    return None


def _wizarr_followups(username: str):
    from datetime import datetime, timedelta
    from .jobs import welcome
    from .scheduler import scheduler

    def check():
        cfg = config.load()
        if username in db.known_usernames():
            return
        t = cfg.get("tautulli", {})
        if t.get("url") and t.get("api_key"):
            try:
                Tautulli(t["url"], t["api_key"])._cmd("refresh_users_list")
            except Exception:  # noqa: BLE001
                pass
        cfg["welcome"]["enabled"] = True   # Wizarr's own "send welcome" switch decides here
        try:
            welcome.run(cfg)
        except Exception as e:  # noqa: BLE001
            db.applog("warn", f"Wizarr welcome check failed: {e}")

    db.applog("info", f"Wizarr: {username} joined; checking for them to send a welcome")
    now = datetime.now()
    for mins in (0.5, 3, 10, 30):
        scheduler.add_job(check, "date", run_date=now + timedelta(minutes=mins),
                          id=f"wizarr-{username}-{mins}", replace_existing=True)


@app.post("/webhook/wizarr")
async def wizarr_webhook(request: Request):
    """Wizarr → Settings → Webhooks. A new user joining gets the welcome email right away."""
    cfg = config.load()
    secret = cfg["wizarr"].get("secret")
    if secret:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip() \
            or request.query_params.get("secret", "")
        if not hmac.compare_digest(given.encode(), secret.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
    elif not _is_private(request):
        return JSONResponse({"error": "set a Wizarr secret to accept webhooks from outside your network"},
                            status_code=401)
    # Wizarr has no generic webhook: it posts to Discord, ntfy or Apprise (json://) agents.
    # Accept any of those shapes, plus a plain JSON object with an email.
    raw = (await request.body()).decode("utf-8", "replace")
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {"message": raw}
    if not isinstance(payload, (dict, list)):
        payload = {"message": str(payload)}
    db.kv_touch("webhook:wizarr")
    event = str(_find(payload, ["event", "action"]) or "").lower()
    if event and not any(w in event for w in ("join", "user", "invit", "creat", "signup", "test")):
        return JSONResponse({"skipped": event})
    texts = [str(_find(payload, [k]) or "") for k in ("message", "description", "body", "title")]
    texts.append(request.headers.get("title", ""))
    text = " ".join(t for t in texts if t).strip()
    email = _find(payload, ["email", "user_email", "mail"])
    username = _find(payload, ["username", "user_name"])
    if not username:
        for t in texts:   # "User <name> has joined your server!"
            m = re.search(r"\bUser\s+((?:(?!\bUser\s).)+?)\s+has joined", t)
            if m:
                username = m.group(1).strip()
                break
    if not email and not username:
        if "test" in (event + " " + text).lower():
            return JSONResponse({"ok": "test received"})
        db.applog("warn", f"Wizarr webhook without a user ({text[:80] or event or 'empty'})")
        return JSONResponse({"error": "no user in payload"})
    if not email:   # Wizarr's message has no address, but its API does
        from .integrations import registry
        wz = registry.client(cfg, "wizarr")
        if wz.configured:
            try:
                people = await run_in_threadpool(wz.users)
                email = next((u.get("email") or "" for u in people
                              if str(u.get("username") or "").lower() == str(username).lower()), "")
            except Exception as e:  # noqa: BLE001
                db.applog("warn", f"Wizarr didn't return its users: {e}")
    if not email:
        if not cfg["wizarr"].get("send_welcome", True):
            return JSONResponse({"ok": True, "welcomed": False})
        # Wizarr only sends the username. The new user shows up in Plex/Tautulli shortly after
        # joining, so run the welcome check now and a few more times over the next half hour.
        _wizarr_followups(str(username))
        return JSONResponse({"ok": True, "queued": str(username)})
    username = username or str(email).split("@")[0]
    username = str(username)
    ov = cfg["user_overrides"].setdefault(username, {})
    if not ov.get("email"):
        ov["email"] = str(email)
        config.save(cfg)
    from . import events
    events.emit(cfg, "user.joined", {"username": username, "email": email, "source": "wizarr"})
    sent = False
    if cfg["wizarr"].get("send_welcome", True) and username not in db.known_usernames():
        from .jobs import welcome
        sent = welcome.send_welcome(cfg, username, username, str(email))
        db.add_known_user(username, welcomed=sent)
    return JSONResponse({"ok": True, "welcomed": sent})


@app.post("/webhook/overseerr")
@app.post("/webhook/overseerr/{inst}")
async def overseerr_webhook(request: Request, inst: str = ""):
    cfg = config.load()
    if inst:    # one of several, with its own secret
        found = instances.find(cfg, inst)
        if not found or found["kind"] != "requests" or (found["option"] == "ombi") != False:
            return JSONResponse({"error": "unknown connection"}, status_code=404)
        cfg = instances.overlay(cfg, found)
    secret = cfg["overseerr"].get("webhook_secret")
    if secret:
        auth_header = request.headers.get("authorization", "").strip()
        if auth_header.lower().startswith("bearer "):
            auth_header = auth_header[7:].strip()
        given = auth_header or request.query_params.get("secret", "")
        if not hmac.compare_digest(given.encode(), secret.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
    elif not _is_private(request):
        # No secret set: only accept webhooks from the local network.
        return JSONResponse({"error": "set a webhook secret to accept webhooks "
                                      "from outside your network"}, status_code=401)
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "invalid payload"}, status_code=400)
    db.kv_touch("webhook:overseerr")
    requests_notify.forward(cfg, payload)
    result = requests_notify.handle_webhook(cfg, payload)
    return JSONResponse(result)


@app.post("/webhook/ombi")
@app.post("/webhook/ombi/{inst}")
async def ombi_webhook(request: Request, inst: str = ""):
    """Ombi -> Settings -> Notifications -> Webhook: http://<mediamailer>:8484/webhook/ombi"""
    cfg = config.load()
    if inst:    # one of several, with its own secret
        found = instances.find(cfg, inst)
        if not found or found["kind"] != "requests" or (found["option"] == "ombi") != True:
            return JSONResponse({"error": "unknown connection"}, status_code=404)
        cfg = instances.overlay(cfg, found)
    secret = (cfg.get("ombi") or {}).get("webhook_secret") or ""
    if secret:
        given = request.headers.get("access-token", "") or request.query_params.get("secret", "")
        if not hmac.compare_digest(given.encode(), secret.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
    elif not _is_private(request):
        return JSONResponse({"error": "set a webhook token to accept webhooks from outside your network"},
                            status_code=401)
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "invalid payload"}, status_code=400)
    db.kv_touch("webhook:ombi")
    return JSONResponse(requests_notify.handle_webhook(cfg, requests_notify.from_ombi(payload)))


@app.get("/health")
def healthcheck():
    return {"status": "ok", "version": __version__}


@app.get("/metrics")
def metrics():
    """Prometheus text-format metrics. Public (like /health) for LAN scraping
    by Home Assistant / Grafana. Exposes aggregate counters only — no
    recipient addresses or message content."""
    def esc(v: str) -> str:
        return v.replace("\\", "\\\\").replace('"', '\\"')

    m = db.metrics()
    out: list[str] = []
    out.append("# HELP mediamailer_info Build info.")
    out.append("# TYPE mediamailer_info gauge")
    out.append(f'mediamailer_info{{version="{esc(__version__)}"}} 1')

    out.append("# HELP mediamailer_emails_total Emails logged by kind and status.")
    out.append("# TYPE mediamailer_emails_total counter")
    for kind, status, n in m["emails"]:
        out.append(
            f'mediamailer_emails_total{{kind="{esc(kind)}",status="{esc(status)}"}} {n}'
        )

    gauges = [
        ("mediamailer_outbox_pending", "Queued emails awaiting send.", m["outbox_pending"]),
        ("mediamailer_bounced_addresses", "Addresses on the bounce suppression list.", m["bounced_addresses"]),
        ("mediamailer_known_users", "Plex users MediaMailer has seen.", m["known_users"]),
        ("mediamailer_follows", "Active show-follow subscriptions.", m["follows"]),
        ("mediamailer_reminders_pending", "Unsent, non-skipped watch reminders.", m["reminders_pending"]),
    ]
    for name, help_, val in gauges:
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} gauge")
        out.append(f"{name} {val}")

    out.append("# HELP mediamailer_service_up Monitored service up (1) or down (0).")
    out.append("# TYPE mediamailer_service_up gauge")
    for service, is_up in m["services"]:
        out.append(f'mediamailer_service_up{{service="{esc(service)}"}} {is_up}')

    return PlainTextResponse(
        "\n".join(out) + "\n",
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
