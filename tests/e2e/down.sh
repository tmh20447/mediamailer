#!/bin/bash
# Remove every test container, the network and the scratch folder.
for c in mm-e2e-runner mm-e2e-plex mm-e2e-jf mm-e2e-mailpit mm-e2e-ntfy mm-e2e-mqtt mm-e2e-greenmail mm-e2e-jellyfin; do
  docker rm -f "$c" >/dev/null 2>&1 || true
done
docker network rm mm-e2e >/dev/null 2>&1 || true
rm -rf /tmp/mm-e2e
echo "test bench removed"
