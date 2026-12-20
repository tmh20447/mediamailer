#!/bin/bash
# End-to-end test bench for MediaMailer: real test servers in a private Docker network.
# Usage: tests/e2e/up.sh [image]   (default ghcr.io/tmh20447/mediamailer:edge)
# Optional: LIVE_CONFIG=/mnt/user/appdata/<your mediamailer appdata> to also test against
# your real Tautulli/Seerr/Sonarr/Radarr (read-only). All mail goes to Mailpit, never out.
set -euo pipefail
IMAGE="${1:-ghcr.io/tmh20447/mediamailer:edge}"
HERE="$(cd "$(dirname "$0")" && pwd)"
W=/tmp/mm-e2e
NET=mm-e2e
"$HERE/down.sh" >/dev/null 2>&1 || true
mkdir -p $W/plex $W/jf $W/mosquitto $W/media/movies "$W/media/tv/Zebrafinch Mailtest/Season 01"
printf 'listener 1883\nallow_anonymous true\n' > $W/mosquitto/mosquitto.conf
docker network create $NET >/dev/null
docker pull -q "$IMAGE" >/dev/null

echo "== test servers"
# Mailpit: SMTP catcher; rejects bounce@ addresses with a real 550 so bounces can be tested
docker run -d --name mm-e2e-mailpit --network $NET axllent/mailpit \
  --smtp-auth-accept-any --smtp-auth-allow-insecure \
  --smtp-allowed-recipients '^([^b]|b[^o]|bo[^u])' >/dev/null
docker run -d --name mm-e2e-ntfy --network $NET binwiederhier/ntfy serve >/dev/null
docker run -d --name mm-e2e-mqtt --network $NET -v $W/mosquitto/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro eclipse-mosquitto:2 >/dev/null
docker run -d --name mm-e2e-greenmail --network $NET -e GREENMAIL_OPTS='-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.auth.disabled' greenmail/standalone >/dev/null
docker run -d --name mm-e2e-jellyfin --network $NET -v $W/media:/media jellyfin/jellyfin >/dev/null

echo "== test media for Jellyfin"
FF=/usr/lib/jellyfin-ffmpeg/ffmpeg
docker exec mm-e2e-jellyfin $FF -loglevel error -f lavfi -i color=c=navy:s=640x360:d=8 -f lavfi -i anullsrc=r=48000:cl=stereo -c:v libx264 -c:a aac -t 8 "/media/movies/Big Test (2020).mkv"
docker exec mm-e2e-jellyfin $FF -loglevel error -f lavfi -i color=c=green:s=640x360:d=8 -f lavfi -i anullsrc=r=48000:cl=stereo -c:v libx264 -c:a aac -t 8 "/media/tv/Zebrafinch Mailtest/Season 01/Zebrafinch Mailtest - S01E01 - Pilot.mkv"

RUN="docker run --rm --network $NET -v $W:/e2e -v $HERE:/harness:ro -w /opt/mediamailer"
LIVE_MOUNT=""
if [ -n "${LIVE_CONFIG:-}" ]; then LIVE_MOUNT="-v $LIVE_CONFIG:/live:ro"; fi
echo "== set up Jellyfin and MediaMailer test configs"
$RUN $LIVE_MOUNT --name mm-e2e-runner "$IMAGE" python /harness/check.py prepare

echo "== MediaMailer test instances"
docker run -d --name mm-e2e-plex --network $NET -e TZ=America/New_York -v $W/plex:/config "$IMAGE" >/dev/null
docker run -d --name mm-e2e-jf --network $NET -e TZ=America/New_York -v $W/jf:/config "$IMAGE" >/dev/null
sleep 6
echo "== running checks"
$RUN $LIVE_MOUNT --name mm-e2e-runner "$IMAGE" python /harness/check.py test
