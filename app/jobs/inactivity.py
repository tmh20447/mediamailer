"""Daily inactivity check via Tautulli last_seen."""
import time
from datetime import datetime

from .. import db, emailmeta, mailer, media, userdir


def human_ago(epoch) -> str:
    if not epoch:
        return "never"
    days = int((time.time() - float(epoch)) // 86400)
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago ({datetime.fromtimestamp(float(epoch)).strftime('%b %d, %Y')})"


def run(cfg: dict) -> dict:
    ic = cfg["inactivity"]
    if not ic["enabled"]:
        return {"skipped": True}

    down = media.down_servers(cfg)
    if down:    # someone who only watches there would look idle
        db.applog("warn", f"Inactivity check skipped: {', '.join(down)} not answering")
        return {"skipped": "server down", "down": down}

    warn_secs = ic["warn_after_days"] * 86400
    resend_secs = ic["resend_every_days"] * 86400
    remove_days = ic.get("remove_after_days", 0)
    exempt = {u.lower() for u in ic.get("exempt_users", [])}
    now = time.time()
    server_name = cfg.get("server_name", "Media Server")
    warned, flagged = [], []

    for u in userdir.get_users(cfg):
        uname = u["username"]
        if exempt & {n.lower() for n in userdir.all_names(u)} or u.get("inactivity_optout") or not u.get("is_active", True):
            continue
        last_seen = u.get("last_seen")
        if last_seen in (None, "", 0):
            continue  # never streamed — Tautulli has no baseline; skip
        idle = now - float(last_seen)

        if idle < warn_secs:
            if db.get_inactivity(uname):
                db.clear_inactivity(uname)  # user came back — reset
            continue

        state = db.get_inactivity(uname)

        if remove_days and idle >= remove_days * 86400:
            if not (state and state["flagged_for_removal"]):
                db.set_flagged(uname, True)
                flagged.append(uname)

        last_warned = state["last_warned_ts"] if state else None
        if last_warned and now - last_warned < resend_secs:
            continue
        if not u["email"]:
            db.applog("warn", f"Inactivity: {uname} idle but has no email")
            continue

        seen_human = human_ago(last_seen)
        subject = emailmeta.text(cfg, "inactivity", "subject",
                                 friendly_name=u["friendly_name"])
        html = mailer.render(
            "inactivity.html",
            server_name=server_name,
            theme=emailmeta.theme_for(cfg, "inactivity"),
            friendly_name=u["friendly_name"],
            title=emailmeta.text(cfg, "inactivity", "title",
                                 friendly_name=u["friendly_name"]),
            message=emailmeta.text(cfg, "inactivity", "message",
                                   friendly_name=u["friendly_name"],
                                   last_seen=seen_human),
            last_seen_human=seen_human,
            footer_note=f"You're receiving this because you have access to {server_name}.",
        )
        if mailer.send(cfg, "inactivity", u["email"], subject, html):
            db.set_warned(uname)
            warned.append(uname)

    if warned or flagged:
        db.applog("info", f"Inactivity: warned {warned or 'none'}; flagged {flagged or 'none'}")
    return {"warned": warned, "flagged": flagged}
