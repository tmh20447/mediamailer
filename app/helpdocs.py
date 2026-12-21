"""Help page content: a setup walkthrough that tracks progress, and an FAQ.

Both only mention what applies to this install. Text is trusted HTML written
here; anything from settings goes through escape() first.
"""
from markupsafe import escape

from . import media
from .names import names


def guide(cfg: dict) -> list[dict]:
    """[{id, title, html, done}] in the order you'd do them."""
    n = names(cfg)
    server, req = escape(n["server_or"]), escape(n["requests_or"])
    smtp = bool(cfg["smtp"]["host"] and cfg["smtp"]["from_email"])
    history_help = {
        "plex": "On Plex this is <strong>Tautulli</strong>, which also supplies your user list and what's new. "
                "Its API key is in Tautulli → Settings → Web Interface.",
        "silo": "Silo keeps its own history. The API key needs the <code>admin:monitor:read</code> scope.",
        "none": "This needs a media server, so there's nothing to do here.",
    }.get(n["type"], f"On {server}, use the <strong>Playback Reporting</strong> plugin (nothing to enter) "
                     "or <strong>Jellystat</strong> (its URL and an API key).")
    hook = "ombi" if n["requests"] == "Ombi" else "overseerr"
    steps = [
        ("server", "Connect your media server",
         "Open <a href='/welcome#step-1'>setup</a> and pick Plex, Jellyfin, Emby or Silo, then enter its address and key. "
         "Press <strong>Test connection</strong> before you save. Use the server's LAN address, not <code>localhost</code>: "
         "inside a container, <code>localhost</code> means MediaMailer itself.",
         media.has_server(cfg) or n["type"] == "none"),
        ("history", "Add watch history",
         "Watch history powers stats, yearly recaps, inactivity emails and personal digests. " + history_help,
         bool(n["history"]) or n["type"] == "none"),
        ("requests", "Connect your request app",
         "Pick SeerrNG, Seerr, Overseerr, Jellyseerr or Ombi in setup and enter its address and API key. Then, in "
         f"{req}, go to Settings → Notifications → Webhook and set the URL to "
         f"<code>http://&lt;mediamailer-address&gt;:8484/webhook/{hook}</code>. Tick every event there: "
         "you choose which emails go out here, on the <a href='/emails'>Emails</a> page.", bool(n["requests"])),
        ("mail", "Set up the mail account",
         "MediaMailer sends through your own email account. Gmail, iCloud, Yahoo and Fastmail all need an "
         "<strong>app password</strong>, not your normal one. Setup fills in the server and port for you.", smtp),
        ("look", "Pick a look",
         "Choose a theme in <a href='/settings#theme-picker'>Settings</a>. The app and the emails can use different "
         "ones. You can upload your own logo under <a href='/settings#branding'>Branding</a>.", smtp),
        ("emails", "Turn on the emails you want",
         "Everything starts off. On the <a href='/emails'>Emails</a> page, pick an email, switch on "
         "<strong>Send this email</strong>, change the wording if you like, and use <strong>Send test</strong> to see it "
         "in your inbox. Nothing reaches your users from a test.",
         bool(cfg["requests"]["enabled"] or cfg["welcome"]["enabled"] or cfg["follows"]["enabled"]
              or cfg["arr"]["calendar_enabled"] or any(d.get("enabled") for d in cfg["digests"]))),
        ("digest", "Schedule a digest",
         "On <a href='/digests'>Digests</a>, set the day and time, choose the sections and who gets it, then preview it. "
         "You can have several, such as a weekly one for everyone and a daily one for yourself.",
         any(d.get("enabled") for d in cfg["digests"])),
        ("users", "Check your users",
         "The <a href='/users'>Users</a> page shows everyone MediaMailer knows and where their email address came from. "
         "Type an address in to override it, or click an icon to stop a certain email for someone. <a href='/help#people'>Import people and merge accounts</a> there too.",
         False),
    ]
    return [{"id": i, "title": t, "html": h, "done": bool(d)} for i, t, h, d in steps]


def _check(ok: bool, yes: str, no: str) -> str:
    return f"<li>{'✓' if ok else '✗'} {yes if ok else no}</li>"


def _services(cfg: dict) -> str:
    """Every service and what it adds, the connected ones marked."""
    from . import instances, wizard
    picked, extra = wizard._picked(cfg), cfg.get("instances") or []

    def on(step: str) -> set:      # per step: Silo can be the server, the watch history, or both
        found = picked.get(step) or []
        return {*(found if isinstance(found, list) else [found]),
                *(i["option"] for i in extra if instances.STEP[i["kind"]] == step),
                *(i.get("history") or "" for i in extra if step == "history")}
    out = ["<p>Everything is optional. Each service you connect adds something, and you can turn it off again.</p>"]
    for step in wizard.STEPS:
        opts = step.get("options") or list({o["id"]: o for g in (step.get("by_server") or {}).values() for o in g}.values())
        for group in dict.fromkeys(o.get("group") or step["title"] for o in opts if o.get("unlocks")):
            out.append(f"<h3>{escape(group)}</h3>")
            for o in opts:
                if o.get("unlocks") and (o.get("group") or step["title"]) == group:
                    mark = " <span class='pill up'>connected</span>" if o["id"] in on(step["id"]) else ""
                    out.append(f"<details class='by-user'><summary><strong>{escape(o['label'])}</strong>{mark}</summary><ul>" + "".join(f"<li>{escape(t)}</li>" for t in o["unlocks"]) + "</ul></details>")
    return "".join(out)


def howtos(cfg: dict, sso: dict) -> list[dict]:
    """Longer guides. sso is auth.sso_status() for the request showing the page."""
    ip = escape(sso["ip"] or "unknown")
    status = "<ul class='plain'>" + "".join([
        _check(sso["secret"], "A proxy secret is set.", "No proxy secret is set yet (step 3)."),
        _check(sso["header"], "Your proxy sends the right secret.", "The secret didn't arrive with this page (step 4)."),
        _check(sso["trusted"], f"This page came from <code>{ip}</code>, which is trusted.",
               f"This page came from <code>{ip}</code>, which isn't a trusted proxy (step 3)."),
        _check(bool(sso["user"]), f"Your SSO says you are <strong>{escape(sso['user'])}</strong>.",
               f"No user name arrived in <code>{escape(sso['name_header'])}</code> (step 4)."),
        _check(bool(sso["user"]) and sso["user"] == sso["admin"], "That's the admin set for this site.",
               f"The admin set for this site is <strong>{escape(sso['admin'])}</strong> (step 2)."),
    ]) + "</ul>"
    nginx = escape("""location / {
    proxy_pass http://<mediamailer-ip>:8484;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;

    auth_request /outpost.goauthentik.io/auth/nginx;
    error_page 401 = @goauthentik_proxy_signin;
    auth_request_set $auth_cookie $upstream_http_set_cookie;
    add_header Set-Cookie $auth_cookie;

    auth_request_set $ak_user $upstream_http_x_authentik_username;
    proxy_set_header X-authentik-username $ak_user;
    proxy_set_header X-MediaMailer-Proxy "<your proxy secret>";
}

location /outpost.goauthentik.io {
    proxy_pass http://<authentik-ip>:9000/outpost.goauthentik.io;
    proxy_set_header Host $host;
    proxy_set_header X-Original-URL $scheme://$http_host$request_uri;
    add_header Set-Cookie $auth_cookie;
    auth_request_set $auth_cookie $upstream_http_set_cookie;
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
}

location @goauthentik_proxy_signin {
    internal;
    add_header Set-Cookie $auth_cookie;
    return 302 /outpost.goauthentik.io/start?rd=$scheme://$http_host$request_uri;
}""")
    return [{"id": i, "title": t, "html": h} for i, t, h in [
        ("2fa", "Turn on two-factor sign-in (2FA)",
         "<ol><li>Sign in as the owner, the account made when you first opened MediaMailer. Only that account can use 2FA.</li>"
         "<li>Open your <a href='/security'>account page</a> and press <strong>Enable 2FA</strong>.</li>"
         "<li>Scan the QR code with an authenticator app, such as Google Authenticator, 2FAS or Bitwarden.</li>"
         "<li>Type the 6-digit code it shows and confirm.</li>"
         "<li>Save the backup codes. They're shown once, and each one works a single time if you lose your phone.</li></ol>"
         "<p>If you sign in through Authentik or another SSO (below), turn on 2FA there instead: that sign-in skips MediaMailer's own code.</p>"),
        ("sso", "Sign in with Authentik or another SSO",
         "<p>Your SSO checks who you are, and your reverse proxy passes the answer to MediaMailer. It lets in one person: the admin you choose.</p>"
         "<ol><li><strong>Authentik:</strong> create a Proxy provider in <em>Forward auth (single application)</em> mode. "
         "Set the external host to MediaMailer's public address. Create an application that uses it. "
         "Add the application to your outpost. For the best protection, also limit it to your admin group there.</li>"
         "<li><strong>Choose the admin:</strong> on your <a href='/security#sso'>account page</a>, under Single sign-on, enter your username exactly as it is in Authentik. "
         "Nobody else can sign in this way, even if Authentik lets them through.</li>"
         "<li><strong>MediaMailer container:</strong> add <code>MM_PROXY_SECRET</code> with a long random value, and <code>MM_TRUSTED_PROXIES</code> with "
         "the address your proxy connects from. The status below shows that address when you open this page through the proxy. Restart the container.</li>"
         "<li><strong>Nginx Proxy Manager:</strong> open the proxy host and paste this under <em>Advanced</em>, with your own values:"
         f"<pre><code>{nginx}</code></pre></li>"
         "<li>Open MediaMailer through its public address and check the status here.</li></ol>"
         f"<p><strong>Status of this visit</strong>{' (signed in with it)' if sso['active'] else ''}</p>{status}"
         "<p><strong>Another SSO</strong> (Authelia, oauth2-proxy and others) works the same way. On the account page, change the header to the one it sends, such as "
         "<code>Remote-User</code> for Authelia, and have your proxy send that header and <code>X-MediaMailer-Proxy</code>.</p>"
         "<p><strong>Locked out?</strong> Add <code>MM_SSO_ADMIN</code> with your SSO username to the container and restart it. It overrides the account page.</p>"
         "<p>Other people who help run the site sign in with a password, using accounts you add on that page.</p>"
         "<p>Emails can also use Authentik for addresses only. That's a separate connection: Settings → Connections → Authentik.</p>"),
        ("wizarr", "Connect Wizarr",
         "<p>Two parts. Use both for the quickest welcome emails.</p>"
         "<ol><li><strong>Connect it:</strong> in Wizarr, create a key under Settings → API Keys. Put it and Wizarr's address in Settings → Connections → Wizarr here. "
         "MediaMailer then uses the email address each person joined with.</li>"
         "<li><strong>Tell MediaMailer when someone joins:</strong> in Wizarr, add a notification agent of type <em>Apprise</em> with the URL "
         "<code>json://&lt;mediamailer-address&gt;:8484/webhook/wizarr</code>. If you set a Wizarr secret in Settings, add <code>?-secret=&lt;your secret&gt;</code> to the end.</li>"
         "<li>Switch on the <a href='/emails'>welcome email</a>.</li></ol>"
         "<p>Without the API connection, the address has to come from your media server or request app, so the welcome can take up to half an hour.</p>"),
        ("services", "What each service lets MediaMailer do", _services(cfg)),
        ("one-sender", "Send emails from one place only",
         "<p>SeerrNG, Seerr, Overseerr, Jellyseerr and Ombi can all email people on their own. If MediaMailer sends those emails too, "
         "people get everything twice, in two different styles. Pick one system and turn the others off.</p>"
         "<p><strong>To send from MediaMailer:</strong></p>"
         "<ol><li>Turn on the emails you want on the <a href='/emails'>Emails</a> page.</li>"
         "<li><strong>SeerrNG, Seerr, Overseerr or Jellyseerr:</strong> go to Settings → Notifications → Email, untick <em>Enable Agent</em> and save.</li>"
         "<li><strong>Ombi:</strong> go to Settings → Notifications → Email and turn it off. Turn off its newsletter too if you send digests here.</li>"
         "<li><strong>Tautulli:</strong> if you use its newsletters, turn those off as well.</li>"
         "<li>Leave the <strong>webhook</strong> to MediaMailer on. That's how it hears about requests.</li></ol>"
         "<p>With email off, a Seerr app can't send its own password-reset emails. That only matters for people who sign in to it with a "
         "Seerr password instead of their media server account.</p>"
         "<p><strong>To keep a request app's own emails instead:</strong> leave request, issue and game emails off here, and use MediaMailer for the rest.</p>"),
        ("people", "Import people and merge accounts",
         "<p>Everyone on your media server is on the <a href='/users'>Users</a> page already. Other services can add people it doesn't know, "
         "such as someone who only reads books.</p>"
         "<ol><li>On <a href='/users'>Users</a>, press <strong>Import from</strong> the service. It has to be connected, and its key usually has to belong to an admin.</li>"
         "<li>Tick who to bring in. If MediaMailer recognizes someone, it suggests <em>Same as</em> that person instead of adding them twice.</li></ol>"
         "<p><strong>To merge two accounts</strong> that are one person, tick both and press <strong>Merge selected</strong>. Pick the main name and the address "
         "that should get email. Their plays and requests then count together, and request emails go to that address even if they used another one. "
         "Press <em>separate</em> next to the name to undo it.</p>"
         "<p>Imported people never get a welcome email, but they do get anything you send to everyone, such as digests. The icons on the right turn each email off for one person.</p>"),
        ("several", "Use more than one of a service",
         "<p>Every service can be added more than once: a second Plex server, a 4K Sonarr, or SeerrNG and Ombi together.</p>"
         "<ol><li>Set up the main one in <a href='/settings'>Settings → Connections</a>.</li>"
         "<li>Under <a href='/settings#more-connections'>More of the same service</a>, press <strong>Add another</strong>.</li>"
         "<li>For another request app, copy the webhook URL shown next to it. Each one has its own.</li></ol>"
         "<p>Digests, stats and the Server page combine them. Someone with the same user name or email address on two servers counts as one person. "
         "People already on a server you add aren't sent a welcome email. If one server is down, inactivity and reminder emails wait until it's back.</p>"),
    ]]


def faq(cfg: dict) -> list[dict]:
    """[{title, items: [(question, html)]}]"""
    n = names(cfg)
    server, req, seerr = escape(n["server_or"]), escape(n["requests_or"]), escape(n["seerr"])
    sending = [
        ("An email didn't arrive. Where do I look?",
         "<ol><li>Open <a href='/logs'>Logs</a> and find the email. <strong>Error</strong> shows what the mail server said.</li>"
         "<li><strong>Queued</strong> means it's waiting for quiet hours to end or being combined with others (Settings → Delivery).</li>"
         "<li><strong>Skipped</strong> means that address bounced before. Fix it on <a href='/users'>Users</a>, then press <em>Retry address</em>.</li>"
         "<li>If it says sent, check the spam folder.</li></ol>"),
        ("My mail password is rejected.",
         "Most providers want an app password instead of your normal one. For Gmail, turn on 2-Step Verification first, then make one at "
         "<code>myaccount.google.com/apppasswords</code>. Port 587 goes with STARTTLS, and port 465 goes with SSL."),
        ("How do I see an email before my users do?",
         "Every email on the <a href='/emails'>Emails</a> page has a live preview and a <strong>Send test</strong> button that only goes to the address you type."),
        ("Where do the pictures in emails come from?",
         "From the apps you've connected. Movie, show and music posters come from your media server, book covers from your book app, album art from "
         "Lidarr or Navidrome, and game covers from RomM or Questarr. Request emails use the poster from your request app. MediaMailer downloads "
         "each one, shrinks it and attaches it to the email, so people see it without needing access to your server. ROMarr doesn't share covers, "
         "so its games only have one if RomM knows them too."),
        ("Do I need Cloudinary?",
         "No. It's an optional free account that hosts the pictures online, which makes emails smaller. Set it up in Settings → Connections if you want it."),
        ("Can people choose what they get?",
         "Yes. Set MediaMailer's public URL in Settings → General and emails include a <em>Manage email preferences</em> link. "
         "It needs an address your users can open."),
        ("Can it send push notifications too?",
         "Yes, through Apprise (Discord, Telegram, ntfy, Pushover and more). Turn it on in Settings → Push notifications, then set each person to email, push or both on Users."),
    ]
    requests = [
        ("Request emails aren't being sent.",
         f"Check these in order: request emails are switched on in Settings; {req}'s webhook points at MediaMailer; the event is ticked in both apps; "
         "and the person has an email address on <a href='/users'>Users</a>. The webhook's test button should add a line to <a href='/logs'>Logs</a>."),
        ("The webhook says unauthorized.",
         "If you set a webhook secret here, put the same value in the webhook's Authorization header. With no secret set, "
         "MediaMailer only accepts webhooks from your own network."),
        ("Who gets issue emails?",
         "Admins get all of them. The person who reported the issue also hears about comments, when it's resolved and when it's reopened. "
         "Nobody is emailed about their own comment."),
    ]
    if n["requests"] != "Ombi":
        requests += [
            ("Why do game and auto-requested emails need an API key?",
             f"{seerr} doesn't send those events to webhooks, so MediaMailer reads them from its API. Game requests (SeerrNG only) are checked every 5 minutes."),
            ("Which emails can MediaMailer not send?",
             "Password resets, and SeerrNG's “a title you follow is now available”. SeerrNG doesn't share those with other apps, "
             "so they only come from its own email settings."),
        ]
    watch = [
        ("The Users page is empty.",
         "Users come from Tautulli. Check its URL and API key in Settings." if n["type"] == "plex"
         else f"Users come from {server}. Check its URL and API key in Settings." if n["type"] != "none"
         else "Users come from your media server, and none is set. You can still email custom addresses from a digest."),
        ("Stats or recaps are empty.",
         f"They need play history from {escape(n['history_or'])}. It only counts what was watched after that was installed."),
        ("Will turning on the welcome email message everyone I already have?",
         "No. The first check records the people you have now without emailing them. Only people who show up later are welcomed."),
        ("Does MediaMailer remove inactive people?",
         f"No. It can warn them and flag them for you. Removing access is something you do in {server}."),
    ]
    app = [
        ("How do I update?",
         "On Unraid, use <strong>Check for Updates</strong> on the Docker tab. With Docker Compose, run "
         "<code>docker compose pull &amp;&amp; docker compose up -d</code>. <a href='/changelog'>What's new</a> lists every version."),
        ("How do I back it up or move it?",
         "Use Settings → Backup &amp; restore, or copy the <code>/config</code> folder. Passwords and keys are encrypted with a key in the same folder, so keep the folder together."),
        ("Can I open it to the internet?",
         "Keep port 8484 on your own network. To share past newsletters, set an archive domain in Settings → General: that address only serves the "
         "archive and the preference pages, never this site."),
        ("Can other people help run it?",
         "Yes. On your <a href='/security'>account page</a> you can add admins, or viewers who can look but not change anything. Two-factor sign-in is there too: see <a href='#2fa'>how to turn it on</a>."),
        ("How do I use a theme for one email only?",
         "Open that email on the <a href='/emails'>Emails</a> page and use <strong>Look</strong>. Anything you leave alone follows the theme in Settings."),
        ("What can I put in the wording?",
         "Click a placeholder under the text box to insert it. <code>{media_app}</code> and <code>{request_app}</code> become the names of the "
         "services you've connected, and the built-in texts leave out sentences about services you don't use."),
    ]
    return [{"title": t, "items": i} for t, i in
            (("Sending", sending), ("Requests and issues", requests), ("Users and stats", watch), ("Running MediaMailer", app))]
