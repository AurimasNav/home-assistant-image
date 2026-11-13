#!/usr/bin/env bash
# Start the image the way the cluster does (s6 /init, no command override) with no
# network and an empty /config, twice:
#   1st start: the startup copy installs every baked integration;
#   2nd start: it finds them all in place and copies nothing.
# Home Assistant must come up both times and never try to pip install anything.
# Usage: scripts/start_test.sh <image>
set -euo pipefail

image="$1"
name="ha-start-test"
cfg="$(mktemp -d)"
log="${RUNNER_TEMP:-/tmp}/start-test.log"

cleanup() {
  docker logs "$name" > "$log" 2>&1 || true
  docker rm -f "$name" > /dev/null 2>&1 || true
}
trap cleanup EXIT

wait_up() {
  for _ in $(seq 1 60); do
    if docker exec "$name" python3 -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8123/api/onboarding', timeout=5)" \
      > /dev/null 2>&1; then
      return 0
    fi
    sleep 5
  done
  echo "Home Assistant did not answer on :8123 within 5 minutes"
  docker logs "$name" 2>&1 | tail -60
  return 1
}

expected="$(docker run --rm --network none --entrypoint python3 "$image" -c \
  "import json; print(len(json.load(open('/opt/home-assistant-image/custom_components/.components.json'))))")"

docker run -d --name "$name" --network none -v "$cfg:/config" "$image" > /dev/null
wait_up
docker logs "$name" 2>&1 | grep '\[custom-components\]'
installed="$(docker logs "$name" 2>&1 | grep -c '\[custom-components\] .*: installed ' || true)"
if [ "$installed" -ne "$expected" ]; then
  echo "first start: expected $expected integrations installed, got $installed"
  exit 1
fi

docker restart "$name" > /dev/null
wait_up
kept="$(docker logs "$name" 2>&1 | grep -c '\[custom-components\] .*: .* already in place' || true)"
if [ "$kept" -ne "$expected" ]; then
  echo "second start: expected $expected integrations already in place, got $kept"
  exit 1
fi

if docker logs "$name" 2>&1 | grep -E 'Attempting install of|Unable to install package|copy failed'; then
  echo "Home Assistant tried to install a package, or the startup copy failed"
  exit 1
fi

ls "$cfg/custom_components"
echo "start test passed: $expected integrations, Home Assistant up offline on both starts"
