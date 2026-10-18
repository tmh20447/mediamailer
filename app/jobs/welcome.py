"""Welcome emails for newly-shared Plex users (Tautulli user-list diff)."""
from .. import auth, db, emailmeta, mailer, userdir


def run(cfg: dict) -> dict:
    users = userdir.get_users(cfg)
    if not users:
        return {"skipped": "no users found"}
    known = db.known_usernames()
    first_run = not known
    wc = cfg["welcome"]
    server_name = cfg.get("server_name", "Plex")
    welcomed = []

    for u in users:
        uname = u["username"]
        if uname in known:
            continue
        if first_run or not wc["enabled"]:
            # Seed the baseline silently — never blast everyone on first enable
            db.add_known_user(uname, welcomed=False)
            continue
        sent = False
        if u["email"]:
            html = mailer.render(
                "welcome.html", server_name=server_name,
                theme=emailmeta.theme_for(cfg, "welcome"),
                friendly_name=u["friendly_name"],
                title=emailmeta.text(cfg, "welcome", "title",
                                     friendly_name=u["friendly_name"]),
                message=emailmeta.text(cfg, "welcome", "message",
                                       friendly_name=u["friendly_name"]),
                prefs_url=auth.prefs_url(cfg, uname),
                footer_note="You're receiving this because you were just given access to this Plex server.")
            sent = mailer.send(cfg, "welcome", u["email"],
                               emailmeta.text(cfg, "welcome", "subject",
                                              friendly_name=u["friendly_name"]),
                               html)
            if sent:
                welcomed.append(uname)
        else:
            db.applog("warn", f"New user {uname} has no email — welcome not sent")
        db.add_known_user(uname, welcomed=sent)

    if first_run:
        db.applog("info", f"Welcome: baseline seeded with {len(users)} existing users")
    elif welcomed:
        db.applog("info", f"Welcome sent to: {', '.join(welcomed)}")
    return {"welcomed": welcomed, "seeded": first_run}
