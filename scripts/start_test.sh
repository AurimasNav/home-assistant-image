#!/usr/bin/env bash
# Start the image the way the cluster does (s6 /init, no command override) with no
# network and a /config holding only configuration.yaml (default_config +
# image_cards) and a finished onboarding, twice:
#   1st start: the startup copy installs every baked integration;
#   2nd start: it finds them all in place and copies nothing.
# Home Assistant must come up both times and never try to pip install anything,
# and image_cards must serve every baked card (pinned sha256) and load it in the
# frontend page under its content-hash URL.
# Usage: scripts/start_test.sh <image>
set -euo pipefail

image="$1"
name="ha-start-test"
cfg="$(mktemp -d)"
log="${RUNNER_TEMP:-/tmp}/start-test.log"
components="$(cd "$(dirname "$0")/.." && pwd)/components.yaml"

cleanup() {
  docker logs "$name" > "$log" 2>&1 || true
  docker rm -f "$name" > /dev/null 2>&1 || true
}
trap cleanup EXIT

# /manifest.json is public; /api/onboarding is not served once onboarding is done.
wait_up() {
  for _ in $(seq 1 60); do
    if docker exec "$name" python3 -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8123/manifest.json', timeout=5)" \
      > /dev/null 2>&1; then
      return 0
    fi
    sleep 5
  done
  echo "Home Assistant did not answer on :8123 within 5 minutes"
  docker logs "$name" 2>&1 | tail -60
  return 1
}

# Every card is fetched over HTTP from the running Home Assistant and must match
# its pin in components.yaml byte for byte, and the frontend page must import it
# with ?v=<first 12 of the sha256>. Retried: Home Assistant answers before every
# integration is set up.
check_cards() {
  docker exec -i "$name" python3 - "${cards[@]}" <<'EOF'
import hashlib
import sys
import time
import urllib.request

base = "http://127.0.0.1:8123"
for _ in range(30):
    results = []
    try:
        page = urllib.request.urlopen(f"{base}/", timeout=10).read().decode()
        for arg in sys.argv[1:]:
            name, pin = arg.split("=", 1)
            with urllib.request.urlopen(f"{base}/image-cards/{name}", timeout=30) as resp:
                body, status, cache = resp.read(), resp.status, resp.headers.get("Cache-Control")
            got = hashlib.sha256(body).hexdigest()
            url = f"/image-cards/{name}?v={pin[:12]}"
            results.append((status == 200 and got == pin and url in page,
                            f"{name}: HTTP {status}, {len(body)} bytes, sha256 {got[:12]} (pinned {pin[:12]}), "
                            f"Cache-Control {cache!r}, frontend page imports {url}: {url in page}"))
    except OSError as exc:
        results = [(False, f"not served yet: {exc}")]
    if all(ok for ok, _ in results):
        break
    time.sleep(2)
for ok, line in results:
    print(f"  {'ok  ' if ok else 'FAIL'} {line}")
sys.exit(0 if all(ok for ok, _ in results) else 1)
EOF
}

expected="$(docker run --rm --network none --entrypoint python3 "$image" -c \
  "import json; print(len(json.load(open('/opt/home-assistant-image/custom_components/.components.json'))))")"
mapfile -t cards < <(docker run --rm --network none -v "$components:/components.yaml:ro" --entrypoint python3 "$image" -c \
  "import yaml; [print(f\"{e['card']}.js={e['sha256']}\") for e in yaml.safe_load(open('/components.yaml')) if 'card' in e]")
if [ "${#cards[@]}" -eq 0 ]; then
  echo "no cards in components.yaml"
  exit 1
fi

# image_cards: is all the integration needs. Until onboarding is done, / redirects
# to the onboarding page, which doesn't load the extra frontend modules.
cat > "$cfg/configuration.yaml" <<'EOF'
default_config:
image_cards:
EOF
mkdir "$cfg/.storage"
cat > "$cfg/.storage/onboarding" <<'EOF'
{"version": 4, "minor_version": 1, "key": "onboarding", "data": {"done": ["user", "core_config", "analytics", "integration"]}}
EOF

docker run -d --name "$name" --network none -v "$cfg:/config" "$image" > /dev/null
wait_up
docker logs "$name" 2>&1 | grep '\[custom-components\]'
installed="$(docker logs "$name" 2>&1 | grep -c '\[custom-components\] .*: installed ' || true)"
if [ "$installed" -ne "$expected" ]; then
  echo "first start: expected $expected integrations installed, got $installed"
  exit 1
fi
if ! check_cards; then
  echo "first start: image_cards does not serve or load every card"
  exit 1
fi

docker restart "$name" > /dev/null
wait_up
kept="$(docker logs "$name" 2>&1 | grep -c '\[custom-components\] .*: .* already in place' || true)"
if [ "$kept" -ne "$expected" ]; then
  echo "second start: expected $expected integrations already in place, got $kept"
  exit 1
fi
if ! check_cards; then
  echo "second start: image_cards does not serve or load every card"
  exit 1
fi

if docker logs "$name" 2>&1 | grep -E 'Attempting install of|Unable to install package|copy failed'; then
  echo "Home Assistant tried to install a package, or the startup copy failed"
  exit 1
fi

if docker logs "$name" 2>&1 | grep -E '(ERROR|CRITICAL).*image_cards|\[custom_components\.image_cards\]'; then
  echo "image_cards logged an error or warning"
  exit 1
fi

ls "$cfg/custom_components"
echo "start test passed: $expected integrations and ${#cards[@]} card(s), Home Assistant up offline on both starts"
