<p align="center"><img src="icon.png" width="96" alt="MediaMailer icon"></p>

# MediaMailer

Email newsletters and notifications for your Plex, Jellyfin or Emby server and the apps around it, sent through your own SMTP account and managed from a web UI.

> MediaMailer is an independent project and is not affiliated with or endorsed by Plex Inc.

> **About this project.** MediaMailer is "vibe coded" — AI-guided from start to finish. I don't take credit for the code; I just got tired of running six separate containers to do all of this, so I had an AI build it into one. Use it, fork it, improve it — issues and PRs welcome.

## Screenshots

<p align="center"><img src="docs/screenshots/overview.png" width="860" alt="Overview: next scheduled email, outbox, delivery log and what needs attention"></p>

| | |
|---|---|
| ![Server page: now playing, requests waiting, downloads](docs/screenshots/server.png) | ![Email editor with live preview](docs/screenshots/emails.png) |
| **Server**: live streams, Seerr requests to approve, upcoming releases, downloads, storage | **Emails**: edit every email with a live desktop/phone preview |
| ![Digest schedule editor](docs/screenshots/digests.png) | ![Users merged from Tautulli and Seerr](docs/screenshots/users.png) |
| **Digests**: scheduled newsletters built from sections | **Users**: merged from Tautulli and Seerr, with per-user opt-outs |
| ![Setup: pick the services you use](docs/screenshots/setup.png) | ![Setup: pick a theme](docs/screenshots/setup-look.png) |
| **Setup**: pick your media server, request app and other services; nothing is assumed | **Themes**: OLED silver, or the colors of an app you already run |
| ![Help: walkthrough and FAQ](docs/screenshots/help.png) | ![What's new: every version and its notes](docs/screenshots/changelog.png) |
| **Help**: a walkthrough that tracks progress, and an FAQ | **What's new**: every version and what changed |
| ![Settings, one section at a time](docs/screenshots/branding.png) | <img src="docs/screenshots/login-mobile.png" width="260" alt="Sign-in page on a phone"> |
| **Branding**: upload your own logo for emails and the app | Works on a phone |

Screenshots use made-up demo data.

## What it sends

- **Recently-added digests**: a scheduled newsletter of new movies, shows and books, with posters. Past issues are kept in a browsable archive.
- **Request updates**: every Overseerr/Jellyseerr/Seerr/SeerrNG request event: pending, updated, auto-requested, approved, auto-approved, available, declined and failed.
- **Issue updates**: reported, commented on, resolved and reopened, to the reporter and admins.
- **Game and software requests** (SeerrNG): pending, approved, available, declined and failed.
- **New-episode alerts**: for shows a user follows.
- **"Forgotten" reminders**: titles in your library a user started or might like but never finished.
- **New books**: from Audiobookshelf, Kavita or a Readarr-compatible book manager.
- **Welcome, inactivity and goodbye emails** for your users.
- **Wrapped**: a yearly watch summary per user.
- **Admin alerts**: service outages, health checks and (on Unraid) array/disk problems.

It also has a **Server page**: live Plex streams (with a stop button), the request queue (approve/decline), upcoming releases, download queues, library sizes and array space.

Every email type can be switched on or off, previewed and scheduled from the UI. Users get a preferences link to choose what they receive.

## Integrations

Plex · Jellyfin · Emby · Silo · Tautulli · Jellystat · Playback Reporting · RomM · ROMarr(NG) · Questarr(NG) · Grimmory · Calibre · Calibre-Web · Komga · Lidarr · Navidrome · Maintainerr · Ombi · Authentik · Uptime Kuma · Overseerr / Jellyseerr / Seerr · Sonarr / Radarr · Audiobookshelf · Kavita · BookshelfNG and other Readarr-compatible book managers · Bindery · Shelfarr · Organizr · Wizarr · Apprise push (ntfy, Pushover, Discord, Telegram…) · Home Assistant (MQTT and REST API) · Cloudinary (optional: posters are attached to emails without it) · Unraid

Only SMTP and a media server are required. On Plex, Tautulli is strongly recommended because watch history comes from it. On Jellyfin, Emby or Silo, digests, new-episode alerts and the Server page work directly, and watch history (stats, Wrapped recaps, inactivity, personal digests, "forgotten" reminders) comes from a Tautulli-like source:

| Media server | Watch history from | What to set up |
|---|---|---|
| Plex | Tautulli | Tautulli URL and API key |
| Jellyfin | Playback Reporting plugin (default) or Jellystat | Install Playback Reporting from the plugin catalog, or give Jellystat's URL and an API key |
| Emby | Playback Reporting (built into Emby) or Jellystat | Nothing extra, or Jellystat set up with `IS_EMBY_API=true` |
| Silo | Silo's own playback history | Silo's main URL (port 8090) and an `sa_` API key with the `admin:monitor:read` scope |

Silo is read through its Jellyfin-compatible listener (port 8096) for recently added, now playing and libraries, and through its own API for history and users. Silo accounts carry an email address, so users don't need Seerr or manual entries for email.

**Apps around the server** (Settings → Connections, each optional):

| App | What it adds |
|---|---|
| RomM | "New games" digest section. Needs a client API token with `roms.read`. |
| Grimmory, Komga | New books and comics in the "New books" section. Grimmory signs in as a (read-only) Grimmory user; Komga uses an API key. |
| Lidarr, Navidrome | "New music" digest section. Albums both apps know are listed once. |
| Maintainerr | "Leaving soon" digest section: titles Maintainerr will delete within the next N days. Maintainerr has no API key, so keep it on your LAN. |
| Ombi | Request emails, like Seerr: in Ombi → Settings → Notifications → Webhook, use `http://<mediamailer-host>:8484/webhook/ombi` (set the same Application Token in both if Ombi is outside your network). Also fills in user emails. |
| Authentik | Fills in email addresses for media-server users with the same user name, optionally only members of one group. |
| Uptime Kuma | Every monitor on a status page becomes a health check: outage alerts, and a "now / last 24h" table in the weekly report. |

**Wizarr:** in Wizarr → Settings → Notifications, add an Apprise agent with the URL `json://<mediamailer-host>:8484/webhook/wizarr` (add `?-secret=<secret>` if you set one in MediaMailer) and tick "User joined". New users get the welcome email once they appear in Plex/Tautulli, usually within minutes.

## Install

### Unraid

Search for **MediaMailer** in the Apps tab (Community Applications). Or add it by hand:

1. In the Docker tab, click **Add Container** and set **Template** to the URL below, or save it into `/boot/config/plugins/dockerMan/templates-user/`:
   ```
   https://raw.githubusercontent.com/tmh20447/mediamailer/main/templates/mediamailer.xml
   ```
2. Check the port, appdata path and timezone, then click **Apply**.
3. Open the WebUI.

### Docker Compose

```yaml
services:
  mediamailer:
    image: ghcr.io/tmh20447/mediamailer:latest
    container_name: mediamailer
    restart: unless-stopped
    ports:
      - "8484:8484"
    environment:
      - TZ=America/New_York
    volumes:
      - ./config:/config
```

### docker run

```bash
docker run -d --name mediamailer --restart unless-stopped \
  -p 8484:8484 -e TZ=America/New_York \
  -v /path/to/mediamailer:/config \
  ghcr.io/tmh20447/mediamailer:latest
```

## First run

1. Open `http://<server-ip>:8484` and create the admin account. You can turn on two-factor authentication (TOTP) and save backup codes from the account page.
2. Setup asks which services you use (media server, watch history, request app, others, mail account) and only shows the fields for those. Each has a **Test connection** button, and you can skip any step.
3. Pick a theme and which emails to send, then send yourself a sample.

The **Help** page in the app has a walkthrough that tracks what's done and an FAQ, both written for the services you connected. **What's new** lists every version and its changes.

### Themes

OLED silver is the default. There are also themes in the colors of Seerr, SeerrNG, RomM, Tautulli, Plex, Silo, Emby and Jellyfin, plus OLED amber. The app and the emails can use different ones; emails also have light themes and custom colors. MediaMailer isn't affiliated with those projects.

All settings, the admin account, the database and the newsletter archive live in `/config`. Nothing is configured through environment variables except the options below.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `TZ` | `UTC` | Timezone for schedules |
| `CONFIG_DIR` | `/config` | Where settings and data are stored |
| `UNRAID_STATE_DIR` | `/unraid` | Unraid state mount for array/disk alerts (mount `/var/local/emhttp` read-only) |
| `MM_PROXY_SECRET` | *(empty)* | Turns on single sign-on. See below |
| `MM_TRUSTED_PROXIES` | `172.17.0.1/32` | Proxy IPs/CIDRs allowed to sign the admin in by header |
| `MM_SSO_ADMIN` | *(empty)* | The admin's SSO username. Overrides the Account page |
| `MM_SSO_HEADER` | *(empty)* | Header with the SSO username. Overrides the Account page |

| Path | Purpose |
|---|---|
| `/config` | All persistent data. Back this up |
| `/unraid` (optional, read-only) | Unraid only: `/var/local/emhttp`, for array and disk health alerts |

### Public newsletter archive

Set **Archive domain** in Settings to a public hostname (for example `newsletters.example.com`) that points at the container through your reverse proxy or a Cloudflare tunnel. Requests on that hostname can **only** reach the public newsletter archive; the admin UI is never served there.

### Single sign-on (optional)

If the admin UI sits behind Authentik, Authelia, oauth2-proxy or similar, MediaMailer can accept that login instead of its own:

1. Set `MM_PROXY_SECRET` to a long random value.
2. Have your reverse proxy add the header `X-MediaMailer-Proxy: <that value>` along with the username header (`X-authentik-username` unless you change it).
3. Set `MM_TRUSTED_PROXIES` to the IP your proxy connects from.
4. On the Account page, enter the admin's username as it is in your SSO. It starts out as your MediaMailer username.

**Only that one person can sign in this way**, as the owner. Anyone else your SSO lets through is refused. The secret must match and the request must come from a trusted proxy IP. The Help page has a step-by-step guide and shows whether each part works.

### Request webhooks

In Overseerr/Jellyseerr/Seerr, add a webhook notification pointing at `http://<server-ip>:8484/webhook/overseerr` and put the **Webhook secret** from MediaMailer's settings in the Authorization header. Without a secret, MediaMailer only accepts webhooks from private (LAN/Docker) addresses.

Tick every notification type in Seerr's webhook settings, then choose which emails to send in MediaMailer (Settings → Request emails, or the Emails page).

Seerr doesn't send everything to webhooks, so two groups also need the Seerr URL and API key in MediaMailer: auto-requested titles, and SeerrNG's game/software requests (checked every 5 minutes). Two SeerrNG emails can only come from SeerrNG itself, because it doesn't share them: password resets, and "a title you follow is now available".

## Security notes

- Keep port 8484 on your LAN. Expose only the archive hostname publicly, if you want one.
- Passwords and API keys are stored in `/config/config.json`. Protect and back up that folder like any other app's appdata.

## Versions and updates

Releases are listed on the [Releases page](https://github.com/tmh20447/mediamailer/releases) and in [CHANGELOG.md](CHANGELOG.md). Image tags:

| Tag | What it is |
|---|---|
| `latest` | Newest release (recommended) |
| `1.2.3`, `1.2` | A specific release |
| `edge` | Latest commit on `main`, may be unstable |

The running version is shown next to the logo in the web UI and at `/health`.

### Metrics

`/metrics` exposes Prometheus-format counters (aggregate only — no recipient
addresses or message content), so you can scrape MediaMailer from Home Assistant
or Grafana. Like `/health`, it's unauthenticated for LAN scraping — keep the port
on your LAN. It reports emails sent/errored by kind, outbox depth, bounce-list
size, known users, follows, pending reminders, and monitored-service up/down.

## Coming from PlexMailer

MediaMailer is the same app, renamed. Point the container at your existing appdata folder and everything carries over. The old `PM_PROXY_SECRET` / `PM_TRUSTED_PROXIES` variables and the `X-PlexMailer-Proxy` header still work.

## Building from source

```bash
git clone https://github.com/tmh20447/mediamailer.git
cd mediamailer
docker build -t mediamailer .
```

Images for `linux/amd64` and `linux/arm64` are built by GitHub Actions and published to `ghcr.io/tmh20447/mediamailer`. Pushing a `vX.Y.Z` tag builds the release image and creates the GitHub release.

## License

MIT. See [LICENSE](LICENSE).
