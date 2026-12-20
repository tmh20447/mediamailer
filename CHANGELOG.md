# Changelog

All notable changes are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [1.2.0] - 2026-12-20

### Added
- Setup wizard: five steps (mail server, Plex, Tautulli, Seerr, send a sample) with a Test button on each. New installs land on it after creating the admin account; it's also under Settings → Setup guide.
- Push notifications through Apprise (Discord, Telegram, ntfy, Pushover, Gotify, Slack and 90+ more).
  - Each user can get email, push or both (Users page).
  - Admin alerts, outage notices and the weekly report can also go to admin push URLs (Settings → Push notifications).
  - Push URLs are encrypted at rest like other secrets.
- Seerr "public address" setting for links in emails.

 - 2026-12-20

### Changed
- New look: OLED black with an amber accent taken from the logo.
- Sidebar navigation grouped into Mail, Audience and System, collapsing to a top bar on phones.
- New Overview page: the next scheduled send as a postmark-style hero with Preview and Send now, an outbox of upcoming sends, a delivery log, and a "Needs you" column (failed emails, waiting requests, flagged users, webhook setup).
- Every page has a proper heading; buttons, tables, pills, toggles and inputs restyled.

### Fixed
- Progress-bar styles no longer leak into the Emails page preview header.

 - 2026-12-20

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
