# Changelog

All notable changes are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [1.10.2] - 2027-01-02

### Fixed
- **Security:** changing your password now signs out every other device that was signed in with the old one. The device you changed it on stays signed in.
- **Security:** sign-in cookies are marked Secure when you open MediaMailer over https, including through a trusted reverse proxy.
- Digest emails show their intro as the inbox preview line, and every email has a title.
- On a phone, tapped rows and menu items no longer stay highlighted, and full-height layouts fit the visible screen.
- The Connections editor no longer breaks when a media server option has no watch-history choices.

### Upgrading
Update the container. You stay signed in.

## [1.10.1] - 2027-01-02

### Fixed
- **Security:** with a Cloudflare tunnel in front of your reverse proxy, visitors from the internet looked like they were on your network, because the last forwarded address was the tunnel's. MediaMailer now uses Cloudflare's `CF-Connecting-IP`, and skips your own proxies in `X-Forwarded-For`.

## [1.10.0] - 2027-01-02

### Added
- **Prometheus metrics** at `/metrics`: emails sent by type and status, the outbox, bounces, users, follows and service health. Aggregate numbers only, no addresses or subjects.
- Every email now has a plain-text part and a one-click unsubscribe header, so inboxes trust it more and Gmail and Apple Mail show their own unsubscribe button.
- A GitHub link in the app.

### Fixed
- **Security:** someone with your password but not your 2FA code could get in by reusing the sign-in cookie from the code step. That cookie now only works on the code page.
- **Security:** only the owner can download or restore a backup. A backup holds every account's password hash, and a restore could make another admin the owner.
- **Security:** behind a reverse proxy, webhooks without a secret no longer accept requests from the internet, and one person's wrong passwords no longer lock everyone out. MediaMailer reads the real address from your proxy (the one set in `MM_TRUSTED_PROXIES`). Webhooks from your own network still work without a secret.
- **Security:** a request webhook's picture is only downloaded from a public https address, so a webhook can't pull pictures off your network into an email.
- Titles and user names with an apostrophe broke the Decline, Send goodbye, Send now, Remove and Resubscribe buttons.
- Custom digest sections no longer change text like `&amp;` or `&nbsp;` when you save them.
- On a phone: the Log out and Account links are back, the digest editor fits the screen, tapping a field no longer zooms the page, and messages stay on screen.
- Digest emails stack their two-column blocks on a phone.
- Screen readers now name every form field and the icon-only buttons, and hear messages as they appear. The "default" link and placeholder chips in the email editor work from the keyboard.
- Webhooks answer "invalid JSON" instead of an error page for malformed requests.

## [1.9.1] - 2026-12-20

### Added
- Every service now says what turning it on lets MediaMailer do, in setup and in Settings. The Help page lists them all and marks the ones you've connected.

### Changed
- Clearer wording for request apps: Seerr, SeerrNG, Overseerr and Jellyseerr all work, together or alone, and the one you pick only changes the name shown.

## [1.9.0] - 2026-12-20

### Added
- **Import people** from any connected service with its own accounts: Seerr apps, Ombi, Wizarr, Authentik, Organizr, Audiobookshelf, Kavita, Grimmory, Komga and RomM. You pick who to add, likely matches are suggested, and nobody gets a welcome email.
- **Merge accounts** when one person has different user names or email addresses. Their plays and requests count together, and their email goes to the address you choose. You can separate them again.
- Tables with many rows are split into pages and can be filtered.
- How-to guide for importing and merging people.

### Changed
- **No more endless scrolling.** Settings is split into ten sections, and Connections shows the ones you use first, with the rest by category. Stats, Server, Digests, Logs, Help and What's new are split into tabs, and the setup step for other apps shows one category at a time. Links still open the right place, and saving brings you back to where you were.
- The Users page has icons instead of opt-out checkboxes, and changes save on their own.

### Fixed
- Changing an opt-out no longer pins a person's current email address. It keeps following the service it came from.

## [1.8.0] - 2026-12-20

### Security
- **Single sign-on now lets in one person only**: the admin you name on the Account page. Before, anyone Authentik let through was signed in as the owner. **If your Authentik username isn't the same as your MediaMailer username**, you'll get the sign-in page after updating. Sign in with your password and enter your Authentik username under Account → Single sign-on, or add `MM_SSO_ADMIN` with that username to the container.
- Extra admin and viewer accounts sign in with a password, no longer through single sign-on.

### Added
- The rest of SeerrNG's notification types, each with its own editable email, translations and on/off switch. New types are off until you tick them:
  - **Requests**: request updated, and auto-requested (such as from a watchlist).
  - **Issues**: reported, commented on, resolved and reopened. They go to admins, plus the person who reported the issue for everything after the report. The author of a comment isn't emailed about it.
  - **Games & software** (SeerrNG): pending, approved, available, declined and failed. SeerrNG doesn't send these to webhooks, so MediaMailer checks its API every 5 minutes.
- "Also email admins about issues and about pending or failed game requests" setting, on by default.
- `{user}` placeholder in request, issue and game emails.
- 4K requests show their quality in the email.
- **Themes** for the app and for emails: OLED silver, OLED amber, and the colors of Seerr, SeerrNG, RomM, Tautulli, Plex, Silo, Emby and Jellyfin. Pick one during setup or in Settings.
- **Help** page: a setup walkthrough that tracks what's done, and a searchable FAQ. Both are written for the services you've connected.
- **What's new** page: every version and its notes. After an update, a popup shows each person the notes for every version they missed, once.
- `{media_app}` and `{request_app}` placeholders in the welcome and inactivity emails.
- "None" as a media server, for sending only request, book, music or game emails.

- **More than one of each service**: a second Plex, Jellyfin, Emby or Silo server, a 4K Sonarr, several request apps, and so on. Add them during setup or in Settings.
  - Digests, stats, reports, health alerts and the Server page combine them. The same person on two servers counts once.
  - Each extra request app gets its own webhook URL.
  - Adding a server doesn't send welcome emails to the people already on it. Inactivity, welcome and reminder checks wait while a server isn't answering.
- **ROMarr**, **Questarr**, **Calibre** and **Calibre-Web** connections, for new games and books in digests. The NG forks work too, and the book manager is now labeled BookshelfNG.
- **Wizarr** can be connected through its API, so welcome emails use the address people joined with and go out right away.
- A reminder to send emails from one place: when a request app is connected, setup and Settings suggest turning off that app's own emails, with steps on the Help page.
- Single sign-on works with Authelia, oauth2-proxy and others, not only Authentik.
- How-to guides on the Help page: two-factor sign-in, single sign-on (with a live check of each part), Wizarr, sending from one place only, and using more than one of a service.

- **Pictures without an extra account**: posters and covers are downloaded from your own apps, shrunk and attached to the email. Cloudinary is now optional.
- Covers for books (Audiobookshelf, Kavita, Grimmory, Komga, Calibre, Calibre-Web, BookshelfNG) and Navidrome albums in digests.

### Changed
- New first-run setup. Each step asks which service you use and only shows that service's fields; Plex and Tautulli are no longer assumed:
  - **Media server**: Plex, Jellyfin, Emby, Silo or none.
  - **Watch history**: the choices that work with your server (Tautulli, Playback Reporting, Jellystat, Silo) or none.
  - **Requests**: SeerrNG, Seerr, Overseerr, Jellyseerr, Ombi or none, with the webhook address to use.
  - **Other apps**: 21 optional apps for movies and shows, books, music, games, users and monitoring.
  - **Mail**: presets for Gmail, iCloud, Yahoo, Fastmail and Brevo, or any SMTP server.
  - **Look**: pick a theme.
  - **Emails**: choose what to send before you finish.
- The default look is now OLED black with a silver accent. The app switches when you update; to go back, pick OLED amber in Settings. Email colors you already have stay as they are.
- Wording follows what you've set up. Emails and pages name your own media server, request app and watch history source, and the default welcome and inactivity emails leave out sentences about services you don't use. Texts you've customized are untouched.
- Skipped steps are marked as skipped instead of done.
- "Watch on Plex" buttons in request emails name your own media server.
- The Overview page's connection list only shows services that fit your setup.

### Fixed
- Digests work without a media server, for people who only want books, music or games.
- Stopping a stream from the Server page works on Jellyfin and Emby.
- The Stats page no longer crashes when Tautulli or another history source can't be reached.
- Button text in request emails is readable on light accent colors.
- Admin alerts no longer report Plex as down when your media server isn't Plex.
- Emails for music, book and comic requests now link to Seerr's requests page instead of having no link.

## [1.7.0] - 2026-12-20

### Added
- New integrations, each optional (Settings → Connections):
  - **RomM**: "New games" digest section.
  - **Grimmory** and **Komga**: new books and comics in the "New books" section.
  - **Lidarr** and **Navidrome**: "New music" digest section.
  - **Maintainerr**: "Leaving soon" digest section with each title's removal date.
  - **Ombi**: request emails through `/webhook/ombi`, and user email addresses.
  - **Authentik**: user email addresses, optionally limited to one group.
  - **Uptime Kuma**: monitors from a status page become health checks (outage alerts, weekly uptime) plus a "now / last 24h" table in the weekly report.
- Watch history for Jellyfin, Emby and Silo, so stats, Wrapped recaps, inactivity emails, personal digests and "forgotten" reminders work without Plex. Settings → Media server → Watch history:
  - **Playback Reporting**: the free Jellyfin plugin, built into Emby. Read through the media server's own URL and key; nothing else to set.
  - **Jellystat** (Jellyfin, or Emby with `IS_EMBY_API=true`): its URL and an API key.
  - **Silo**: Silo's built-in playback history, with an `sa_` key that has the `admin:monitor:read` scope.
- **Silo** as a media server. Recently added, now playing and libraries come through Silo's Jellyfin-compatible listener; users, their email addresses and history come from Silo's own API.
- "Test watch history" button, and a health check for Jellystat/Silo history when Monitor Tautulli is on.
- Unit tests for the history providers (`tests/test_watch_history.py`), and a run against real Jellyfin 12.4, Emby, Jellystat 1.1.12 and Silo test servers.

### Changed
- Jellyfin/Emby users now get a last-seen time from the server, so inactivity emails work there too.
- Request accountability and "forgotten" reminders match Seerr requests by Jellyfin/Emby item id as well as Plex rating key, and count an episode play toward its show.
- Seerr users are matched by Jellyfin username as well as Plex username.

## [1.6.2] - 2026-12-20

### Changed
- Image now runs on Python 3.14 (was 3.12).
- CI uses actions/checkout v7 and the latest Docker actions.

## [1.6.1] - 2026-12-20

### Added
- Branding section in Settings: upload your own logo and choose it for emails, for the app's sidebar, or both. The app shows the MediaMailer icon until you pick one.
- Screenshots in the README and the Unraid template.
- `bounces` job for the REST API (`/api/v1/run/bounces`).
- Server page: Libraries and Users panels now work with Jellyfin and Emby, not just Tautulli.
- End-to-end test bench (`tests/e2e/up.sh`): spins up Mailpit, ntfy, Mosquitto, GreenMail and Jellyfin in Docker and checks every integration against them.

### Changed
- Wizarr: works with what Wizarr actually sends. Add an Apprise agent in Wizarr with `json://<mediamailer>:8484/webhook/wizarr`; Wizarr only sends the username, so MediaMailer finds the new user in Plex/Tautulli over the next half hour and sends the welcome email then. Discord- and ntfy-style posts work too.
- IMAP bounce checking reads unread mail without marking it read, and only marks actual bounce reports. This also fixes servers whose FROM search is case-sensitive, where bounces were missed.
- IMAP bounce checking now verifies the server's TLS certificate. Tick "self-signed certificate" for servers that use one.
- The stylesheet URL now carries the version, so browsers pick up a new look right after an update instead of showing a cached one.
- Favicon uses the MediaMailer icon.

## [1.6.0] - 2026-12-20

### Added
- Email preview switcher: desktop or phone width; full, no-CSS or text-only rendering (to approximate clients that drop embedded styles, and what push shows); and preview on a light or dark theme.
- Light email themes. Presets "Light", "Light, amber" and "OLED black"; on a light theme, text, borders and panels are recoloured automatically, while dark backdrop boxes stay readable.
- Email language: default email texts in English, Spanish, German or French (Settings → General). Texts you've customized are sent as written.
- Multiple accounts. The owner can add admins (full access except the owner's 2FA) and viewers (read-only; no backup download). Removing an account signs it out immediately; everyone can change their own password. With Authentik, a header username that matches an account gets that account's role.

## [1.5.0] - 2026-12-20

### Added
- REST API for Home Assistant and scripts (`/api/v1/status`, `/api/v1/emails`, `/api/v1/run/<job>`), authenticated with API tokens created in Settings → Integrations. Only a hash of each token is stored.
- MQTT publishing with Home Assistant discovery: next send, held, bounced, failed and sent-today sensors on one "MediaMailer" device.
- Outgoing webhooks: email.sent / failed / bounced / queued, service.down / up and user.joined events, optionally signed with HMAC-SHA256.
- Wizarr webhook (`/webhook/wizarr`): someone accepting an invite gets the welcome email right away and is added to Users with their email.
- RSS feed of the newsletter archive at `/public/newsletters.rss`.

## [1.4.0] - 2026-12-20

### Added
- Jellyfin and Emby support (Settings → Media server). Recently added (digests), new-episode alerts for followed shows, the user list, now playing, poster proxying and health checks come straight from Jellyfin/Emby.
- Connection test for Jellyfin/Emby.

### Notes
- Watch stats, recaps, inactivity warnings and personal digests need watch history, which only Tautulli (Plex) provides today.
- Jellyfin/Emby users' email addresses come from Jellyseerr or the Users page.

## [1.3.0] - 2026-12-20

### Added
- Bounce handling. A permanent SMTP rejection (550/551/553/554) marks the address as bounced, and MediaMailer stops emailing it until you fix or retry it on the Users page. Optionally reads bounce reports (DSNs) from the sending mailbox over IMAP every 30 minutes.
- Quiet hours. Request updates and new-episode emails wait until the window ends.
- Combine updates. Several updates for one person within N minutes go out as a single "N updates" email.
- Requesting a show in Seerr now follows it automatically, so new-episode emails just work (can be turned off).
- Personal digests (per digest). Each user's digest puts what they watch most first and adds "New from shows you watch", based on Tautulli history.
- Overview shows bounced addresses and held emails, with a "Send now" button for held mail.

## [1.2.0] - 2026-12-20

### Added
- Setup wizard: five steps (mail server, Plex, Tautulli, Seerr, send a sample) with a Test button on each. New installs land on it after creating the admin account; it's also under Settings → Setup guide.
- Push notifications through Apprise (Discord, Telegram, ntfy, Pushover, Gotify, Slack and 90+ more).
  - Each user can get email, push or both (Users page).
  - Admin alerts, outage notices and the weekly report can also go to admin push URLs (Settings → Push notifications).
  - Push URLs are encrypted at rest like other secrets.
- Seerr "public address" setting for links in emails.

## [1.1.0] - 2026-12-20

### Changed
- New look: OLED black with an amber accent taken from the logo.
- Sidebar navigation grouped into Mail, Audience and System, collapsing to a top bar on phones.
- New Overview page: the next scheduled send as a postmark-style hero with Preview and Send now, an outbox of upcoming sends, a delivery log, and a "Needs you" column (failed emails, waiting requests, flagged users, webhook setup).
- Every page has a proper heading; buttons, tables, pills, toggles and inputs restyled.

### Fixed
- Progress-bar styles no longer leak into the Emails page preview header.

## [1.0.0] - 2026-12-20

First public release, renamed from PlexMailer to MediaMailer.

### Added
- Server page: live Plex streams (stop a stream), Seerr request queue (approve/decline), upcoming releases, Sonarr/Radarr download queues, library sizes and array space.
- Request emails show the title's poster and backdrop, re-hosted on Cloudinary when configured.
- Email and web UI theme matching Overseerr/Seerr.
- Version shown in the web UI and at `/health`.
- Release workflow: tagging `vX.Y.Z` publishes a versioned image and a GitHub release.

### Changed
- Renamed to MediaMailer. Image is now `ghcr.io/tmh20447/mediamailer`; Unraid template is `templates/mediamailer.xml`.
- `latest` now tracks releases; `edge` tracks the `main` branch.
- New `MM_PROXY_SECRET` / `MM_TRUSTED_PROXIES` variables and `X-MediaMailer-Proxy` header. The old `PM_*` names and `X-PlexMailer-Proxy` header still work.

### Security
- Request webhook secret is checked with a constant-time exact match (it previously accepted any Authorization header that contained the secret).
- With no webhook secret set, webhooks are only accepted from private network addresses.

## [0.1.0] - 2026-10-18

Initial release as PlexMailer.
