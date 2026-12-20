# Changelog

All notable changes are listed here. Versions follow [Semantic Versioning](https://semver.org/).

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
