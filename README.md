<p align="center"><img src="icon.png" width="96" alt="PlexMailer icon"></p>

# PlexMailer

Email newsletters and notifications for your Plex server and the apps around it, sent through your own SMTP account and managed from a web UI.

> PlexMailer is an independent project and is not affiliated with or endorsed by Plex Inc.

## What it sends

- **Recently-added digests**: a scheduled newsletter of new movies, shows and books, with posters. Past issues are kept in a browsable archive.
- **Request updates**: tells users when something they requested in Overseerr/Jellyseerr is available.
- **New-episode alerts**: for shows a user follows.
- **"Forgotten" reminders**: titles in your library a user started or might like but never finished.
- **New books**: from Audiobookshelf, Kavita or a Readarr-compatible book manager.
- **Welcome, inactivity and goodbye emails** for your users.
- **Wrapped**: a yearly watch summary per user.
- **Admin alerts**: service outages, health checks and (on Unraid) array/disk problems.

Every email type can be switched on or off, previewed and scheduled from the UI. Users get a preferences link to choose what they receive.

## Integrations

Plex · Tautulli · Overseerr / Jellyseerr · Sonarr / Radarr · Audiobookshelf · Kavita · Readarr-compatible book managers (e.g. Bookshelf) · Bindery · Shelfarr · Organizr · Cloudinary (optional image hosting) · Unraid

Only Plex and SMTP are required. Tautulli is strongly recommended because watch history comes from it.

## Install

### Unraid

1. In the Docker tab, click **Add Container** and set **Template** to the URL below, or save it into `/boot/config/plugins/dockerMan/templates-user/`:
   ```
   https://raw.githubusercontent.com/tmh20447/plexmailer/main/plexmailer-unraid-template.xml
   ```
2. Check the port, appdata path and timezone, then click **Apply**.
3. Open the WebUI.

### Docker Compose

```yaml
services:
  plexmailer:
    image: ghcr.io/tmh20447/plexmailer:latest
    container_name: plexmailer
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
docker run -d --name plexmailer --restart unless-stopped \
  -p 8484:8484 -e TZ=America/New_York \
  -v /path/to/plexmailer:/config \
  ghcr.io/tmh20447/plexmailer:latest
```

## First run

1. Open `http://<server-ip>:8484` and create the admin account. You can turn on two-factor authentication (TOTP) and save backup codes from the account page.
2. In **Settings**, fill in SMTP and your Plex URL and token, then each integration you use. Most sections have a **Test** button.
3. Pick which emails to send and when, preview them, and send yourself a test.

All settings, the admin account, the database and the newsletter archive live in `/config`. Nothing is configured through environment variables except the options below.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `TZ` | `UTC` | Timezone for schedules |
| `CONFIG_DIR` | `/config` | Where settings and data are stored |
| `UNRAID_STATE_DIR` | `/unraid` | Unraid state mount for array/disk alerts (mount `/var/local/emhttp` read-only) |
| `PM_PROXY_SECRET` | *(empty)* | Turns on single sign-on via Authentik. See below |
| `PM_TRUSTED_PROXIES` | `172.17.0.1/32` | Proxy IPs/CIDRs allowed to sign users in by header |

| Path | Purpose |
|---|---|
| `/config` | All persistent data. Back this up |
| `/unraid` (optional, read-only) | Unraid only: `/var/local/emhttp`, for array and disk health alerts |

### Public newsletter archive

Set **Archive domain** in Settings to a public hostname (for example `newsletters.example.com`) that points at the container through your reverse proxy or a Cloudflare tunnel. Requests on that hostname can **only** reach the public newsletter archive; the admin UI is never served there.

### Single sign-on with Authentik (optional)

If the admin UI sits behind Authentik's forward auth, PlexMailer can accept Authentik's login instead of its own:

1. Set `PM_PROXY_SECRET` to a long random value.
2. Have your reverse proxy add the header `X-PlexMailer-Proxy: <that value>` along with Authentik's `X-authentik-username`.
3. Set `PM_TRUSTED_PROXIES` to the IP your proxy connects from.

A header login is only accepted when the secret matches **and** the request comes from a trusted proxy IP. The Authentik username must match the PlexMailer admin username.

## Security notes

- Keep port 8484 on your LAN. Expose only the archive hostname publicly, if you want one.
- Passwords and API keys are stored in `/config/config.json`. Protect and back up that folder like any other app's appdata.

## Building from source

```bash
git clone https://github.com/tmh20447/plexmailer.git
cd plexmailer
docker build -t plexmailer .
```

Images for `linux/amd64` and `linux/arm64` are built by GitHub Actions on every push to `main` and published to `ghcr.io/tmh20447/plexmailer`.

## License

MIT
