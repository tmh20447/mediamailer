"""Per-email editor: pick one email (service down, request available, ...),
edit its text and look, preview it live, send yourself a test, save.

Everything is stored in /config/config.json on the server (the container's
appdata), so it survives restarts, updates and other browsers.
"""
import copy
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from . import __version__, auth, config, db, emailmeta, emailpreview, mailer, scheduler
from .names import install as install_names

router = APIRouter()
templates = Jinja2Templates(
    directory=os.path.join(os.path.dirname(__file__), "templates", "ui"))
install_names(templates)


def _apply(cfg: dict, eid: str, body: dict) -> dict:
    """Return a copy of cfg with the posted (unsaved) values for one email."""
    out = copy.deepcopy(cfg)
    e = emailmeta.catalog_entry(eid)
    fields = body.get("fields") or {}
    for k in e["keys"]:
        if k in fields:
            emailmeta.set_value(out, e["kind"], k, str(fields.get(k) or ""))
    if "style" in body:
        emailmeta.set_style(out, eid, body.get("style") or {})
    if "enabled" in body and body["enabled"] is not None:
        emailmeta.set_enabled(out, eid, bool(body["enabled"]))
    return out


@router.get("/emails", response_class=HTMLResponse)
def emails_page(request: Request, e: str = ""):
    cfg = config.load()
    entry = emailmeta.catalog_entry(e) or emailmeta.CATALOG[0]
    eid = entry["id"]
    groups: dict[str, list] = {}
    for it in emailmeta.CATALOG:
        groups.setdefault(it["group"], []).append({
            "id": it["id"], "label": it["label"],
            "enabled": emailmeta.is_enabled(cfg, it["id"]),
            "custom": emailmeta.is_entry_customized(cfg, it["id"]),
        })
    fields = [{
        "key": f["key"], "label": f["label"], "widget": f["widget"],
        "value": emailmeta.effective(cfg, entry["kind"], f["key"]),
        "default": emailmeta.default_for(f),
    } for f in emailmeta.entry_fields(entry)]
    return templates.TemplateResponse(request, "emails.html", {
        "request": request, "version": __version__, "current_user": auth.current_user(request), "page": "emails", "cfg": cfg,
        "groups": groups, "entry": entry, "eid": eid, "fields": fields,
        "enabled": emailmeta.is_enabled(cfg, eid),
        "style": emailmeta.style_for(cfg, eid),
        "theme": cfg.get("email_theme", {}),
        "placeholders": emailmeta.entry_placeholders(entry),
        "images": mailer.list_images(),
        "admin_emails": cfg.get("admin", {}).get("admin_emails") or [],
    })


# Preview-only theme overrides: "how would this look on a light/dark theme?"
PREVIEW_MODES = {"light": {"bg": "#f3f4f6", "card_bg": "#ffffff"},
                 "dark": {"bg": "#000000", "card_bg": "#0a0a0a"}}


@router.post("/emails/preview/{eid}", response_class=HTMLResponse)
async def emails_preview(eid: str, request: Request):
    if not emailmeta.catalog_entry(eid):
        return HTMLResponse("<pre>Unknown email</pre>", status_code=404)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    try:
        tmp = _apply(config.load(), eid, body)
        mode = body.get("preview_mode")
        if mode in PREVIEW_MODES:
            tmp["email_theme"] = {**tmp.get("email_theme", {}), **PREVIEW_MODES[mode]}
        subject, html = emailpreview.render_sample(tmp, eid)
    except Exception as ex:  # noqa: BLE001
        return HTMLResponse(f"<pre style='color:#f87171'>Preview failed: {ex}</pre>")
    html = html.replace('src="cid:', 'src="/media/')
    return HTMLResponse(html, headers={"X-Email-Subject": subject.encode("utf-8").hex()})


@router.post("/emails/save/{eid}")
async def emails_save_one(eid: str, request: Request):
    if not emailmeta.catalog_entry(eid):
        return JSONResponse({"ok": False, "message": "Unknown email."}, status_code=404)
    body = await request.json()
    cfg = _apply(config.load(), eid, body)
    config.save(cfg)
    if "enabled" in body:
        scheduler.reschedule()
    label = emailmeta.catalog_entry(eid)["label"]
    db.applog("info", f"Email '{label}' customized")
    return JSONResponse({"ok": True, "message": f"Saved “{label}” on the server."})


@router.post("/emails/reset/{eid}")
def emails_reset(eid: str):
    e = emailmeta.catalog_entry(eid)
    if not e:
        return JSONResponse({"ok": False, "message": "Unknown email."}, status_code=404)
    cfg = config.load()
    for k in e["keys"]:
        emailmeta.set_value(cfg, e["kind"], k, "")
    emailmeta.set_style(cfg, eid, {})
    config.save(cfg)
    return JSONResponse({"ok": True, "message": f"“{e['label']}” reset to defaults.", "reload": True})


@router.post("/emails/test/{eid}")
async def emails_test(eid: str, request: Request):
    if not emailmeta.catalog_entry(eid):
        return JSONResponse({"ok": False, "message": "Unknown email."}, status_code=404)
    body = await request.json()
    cfg = config.load()
    to = str(body.get("to") or "").strip() or (cfg["admin"]["admin_emails"] or [cfg["smtp"]["from_email"]])[0]
    if not to:
        return JSONResponse({"ok": False, "message": "Enter an address to send the test to."})
    try:
        subject, html = emailpreview.render_sample(_apply(cfg, eid, body), eid)
    except Exception as ex:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Could not build the email: {ex}"})
    ok = mailer.send(cfg, "test", to, "[TEST] " + subject, html)
    return JSONResponse({"ok": ok, "message": f"Test sent to {to}." if ok
                         else "Send failed — check SMTP settings and Logs."})


@router.get("/emails/view/{eid}", response_class=HTMLResponse)
def emails_view(eid: str):
    """Full-page preview of one email with sample data, as saved."""
    if not emailmeta.catalog_entry(eid):
        return HTMLResponse("<pre>Unknown email</pre>", status_code=404)
    try:
        subject, html = emailpreview.render_sample(config.load(), eid)
    except Exception as ex:  # noqa: BLE001
        return HTMLResponse(f"<pre style='color:#f87171'>Preview failed: {ex}</pre>")
    html = html.replace('src="cid:', 'src="/media/')
    bar = ("<div style=\"position:sticky;top:0;z-index:9;background:#1f2937;border-bottom:1px solid #374151;"
           "color:#e5e7eb;font:13px Inter,system-ui,sans-serif;padding:10px 16px\">"
           "<span style=\"color:#9ca3af\">Subject&nbsp;</span><b>" + subject.replace("<", "&lt;") + "</b></div>")
    i = html.find("<body")
    if i >= 0:
        j = html.find(">", i)
        html = html[: j + 1] + bar + html[j + 1:]
    else:
        html = bar + html
    return HTMLResponse(html)
