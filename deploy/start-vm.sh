#!/usr/bin/env bash
# Run on the VM after extracting the deployment bundle and transferring .env.
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$project_dir"
https=false
bind_address=0.0.0.0
compose_profiles=
http_port=${1:-80}
if [[ $http_port == --https ]]; then
  https=true
  http_port=8000
  bind_address=127.0.0.1
  compose_profiles=https
fi
if [[ ! $http_port =~ ^[0-9]{1,5}$ ]] || ((10#$http_port < 1 || 10#$http_port > 65535)); then
  printf 'Usage: bash deploy/start-vm.sh [HTTP_PORT: 1-65535, default 80 | --https]\n' >&2
  exit 1
fi
http_port=$((10#$http_port))
if [[ ! -f .env ]]; then
  printf 'Missing .env. Transfer the existing local .env containing broker credentials first.\n' >&2
  exit 1
fi
if ! command -v docker >/dev/null; then
  printf 'Install Docker first: sudo bash deploy/install-docker-debian.sh\n' >&2
  exit 1
fi
docker_command=(docker)
if ! docker info >/dev/null 2>&1; then
  docker_command=(sudo docker)
fi
"${docker_command[@]}" compose version >/dev/null
set_env() {
  local config_key=$1 config_value=$2 env_temp
  env_temp=$(mktemp "$project_dir/.env.tmp.XXXXXX")
  awk -v key="$config_key" -v value="$config_value" '
    BEGIN { found=0 }
    $0 ~ "^[[:space:]]*" key "=" { if (!found) print key "=" value; found=1; next }
    { print }
    END { if (!found) print key "=" value }
  ' .env > "$env_temp"
  chmod 600 "$env_temp"
  mv -- "$env_temp" .env
}
set_env DEMO_MODE false
set_env BIND_ADDRESS "$bind_address"
set_env HTTP_PORT "$http_port"
set_env COMPOSE_PROFILES "$compose_profiles"
set_env MQTT_CLIENT_ID "ite26-blue-$(hostname -s)"
chmod 600 .env
export DEMO_MODE=false BIND_ADDRESS="$bind_address" HTTP_PORT="$http_port"
export COMPOSE_PROFILES="$compose_profiles"
export MQTT_CLIENT_ID="ite26-blue-$(hostname -s)"
# Keep the same project name/directory across updates to retain its named volume.
"${docker_command[@]}" compose config --quiet
# Release ports 80/443 before switching an existing HTTPS deployment back to HTTP.
if [[ $https == false ]]; then
  "${docker_command[@]}" compose --profile https stop caddy
fi
"${docker_command[@]}" compose build observatory
"${docker_command[@]}" compose stop observatory
# Run under the new image, with the collector stopped so the old mapping cannot
# consume the requeued rows. The migration is atomic and runs once per mapping.
"${docker_command[@]}" compose run --rm --no-deps observatory python -m backend.migrate_customer --apply
if ! "${docker_command[@]}" compose up --detach --wait --wait-timeout 120; then
  "${docker_command[@]}" compose logs --tail 60 observatory
  printf 'Startup failed. Check the logs, available disk/RAM, and whether the chosen port is already occupied.\n' >&2
  exit 1
fi
"${docker_command[@]}" compose exec -T observatory python -c '
import json, urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8000/api/dashboard", timeout=10))
assert not d["demo"], "Demo must be disabled on the VM"
print("LIVE mode. MQTT:", d["system"]["mqtt"])
print("Aimtec export:", "ENABLED" if d["export"]["configured"] else "DISABLED",
      "| pending:", d["export"]["pending"],
      "| exported:", d["counters"]["exported"],
      "| last success:", d["export"]["last_success"])
for s in d["sensors"]:
    print(s["id"], "|", s["status"], "|", s["temperature"], "C |", s["total_count"], "stored readings")
'
if [[ $https == true ]]; then
  printf '\nHTTPS proxy started for https://aether209.zcu.cz/; HTTP redirects to HTTPS.\n'
  printf 'Certificate issuance requires public DNS and reachable TCP ports 80/443. It can take a moment.\n'
  printf 'Verify certificate and backend: curl -f https://aether209.zcu.cz/api/health\n'
  printf 'Certificate diagnostics: sudo docker compose logs --tail 60 caddy\n'
else
  printf '\nWeb is listening on VM port %s. New sensor readings normally arrive every 60 seconds.\n' "$http_port"
fi
printf 'Inspect diagnostics: sudo docker compose exec -T observatory python -m backend.check_mqtt --seconds 75\n'
