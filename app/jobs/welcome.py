"""Welcome emails for newly-shared Plex users (Tautulli user-list diff)."""
from .. import auth, db, emailmeta, mailer, media, userdir


def run(cfg: dict) -> dict:
    down = media.down_servers(cfg)
    if down:    # its people would look new once it's back
        return {"skipped": "server down", "down": down}
    users = userdir.get_users(cfg)
    if not users:
        return {"skipped": "no users found"}
    known = db.known_usernames()
    first_run = not known
    # Everyone on a server that was just added has been there all along.
    ids = sorted(i for i, _n, _c in media.server_views(cfg) if i)
    seen = (db.poster_get("welcome:servers") or "").split(",")
    if any(i not in seen for i in ids):
        first_run = True
    db.poster_set("welcome:servers", ",".join(ids))
    wc = cfg["welcome"]
    server_name = cfg.get("server_name", "Media Server")
    welcomed = []

    for u in users:
        uname = u["username"]
        if known & set(userdir.all_names(u)):   # same person, maybe under another server's user name
            for n in userdir.all_names(u):
                db.add_known_user(n, welcomed=False)
            continue
        if first_run or not wc["enabled"]:
            # Seed the baseline silently — never blast everyone on first enable
            db.add_known_user(uname, welcomed=False)
            continue
        sent = False
        if u["email"]:
            sent = send_welcome(cfg, uname, u["friendly_name"], u["email"])
            if sent:
                welcomed.append(uname)
        else:
            db.applog("warn", f"New user {uname} has no email — welcome not sent")
        db.add_known_user(uname, welcomed=sent)

    if first_run:
        db.applog("info", f"Welcome: noted {len(users)} existing users without emailing them")
    elif welcomed:
        db.applog("info", f"Welcome sent to: {', '.join(welcomed)}")
    return {"welcomed": welcomed, "seeded": first_run}


def send_welcome(cfg: dict, uname: str, friendly_name: str, email: str) -> bool:
    server_name = cfg.get("server_name", "Media Server")
    html = mailer.render(
        "welcome.html", server_name=server_name,
        theme=emailmeta.theme_for(cfg, "welcome"),
        friendly_name=friendly_name,
        title=emailmeta.text(cfg, "welcome", "title", friendly_name=friendly_name),
        message=emailmeta.text(cfg, "welcome", "message", friendly_name=friendly_name),
        prefs_url=auth.prefs_url(cfg, uname),
        footer_note=f"You're receiving this because you were just given access to {server_name}.")
    return mailer.send(cfg, "welcome", email,
                       emailmeta.text(cfg, "welcome", "subject", friendly_name=friendly_name), html)
