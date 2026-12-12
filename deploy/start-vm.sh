#!/usr/bin/env bash
# Spustit v původním adresáři projektu na VM, aby Compose použilo stejné svazky.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --https ) ]]; then
  echo 'Použití: bash deploy/start-vm.sh (web na HTTPS)' >&2
  exit 2
fi
if [[ ! -f .env ]]; then
  echo 'V adresáři projektu chybí .env s nastavením MQTT a Aimtec.' >&2
  exit 1
fi
chmod 600 .env
docker_cmd=(docker)
if ! docker info >/dev/null 2>&1; then docker_cmd=(sudo docker); fi
export MQTT_CLIENT_ID="ite26-blue-$(hostname -s)"

# Compose nahradí starý HTTP kontejner a Caddy převezme porty 80 a 443.
# Backend při startu sám zkontroluje migraci fronty před spuštěním MQTT.
"${docker_cmd[@]}" compose up --build -d --wait --wait-timeout 120

# Ověříme i důvěryhodný certifikát. Jeho první vystavení může chvíli trvat.
for attempt in {1..12}; do
  if [[ $(curl -fsS --max-time 5 https://aether209.zcu.cz/health) == '{"status":"ok"}' ]]; then
    echo 'Web běží na https://aether209.zcu.cz/'
    exit 0
  fi
  sleep 5
done
"${docker_cmd[@]}" compose logs --tail 30 caddy
echo 'HTTPS /health zatím nevrátilo {"status":"ok"}. Ověřte DNS, dostupnost portů 80/443 a log Caddy.' >&2
exit 1
