#!/usr/bin/env bash
# Local development: one Python process, SQLite, no Docker or frontend build.
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$project_dir"
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --demo && $1 != --help ) ]]; then
  printf 'Použití: ./start.sh [--demo]\n' >&2
  exit 2
fi
if [[ ${1:-} == --help ]]; then
  printf './start.sh         Skutečná MQTT data na http://localhost:8000\n./start.sh --demo  Ukázková data v samostatné databázi\nUkončení: Ctrl+C. Jiný port: PORT=8001 ./start.sh\n'
  exit 0
fi
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv || { printf 'Nainstalujte Python a modul venv (např. sudo apt install python3-venv).\n' >&2; exit 1; }
fi
if ! .venv/bin/python - <<'PY'
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
try:
    for line in Path('requirements.txt').read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        package, expected = line.split('==')
        if version(package) != expected:
            raise ValueError(package)
except (PackageNotFoundError, ValueError):
    raise SystemExit(1)
PY
then
  .venv/bin/python -m pip install -r requirements.txt
fi
if [[ ! -f .env ]]; then
  cp .env.example .env
  chmod 600 .env
  if [[ ${1:-} != --demo ]]; then
    printf 'Vytvořen soubor .env. Doplňte do něj MQTT_PASSWORD a spusťte znovu ./start.sh.\n'
    printf 'Pro vyzkoušení bez připojení: ./start.sh --demo\n'
    exit 1
  fi
fi
# Never use the VM client ID or public bind address for a local run.
export HOST=127.0.0.1 PORT="${PORT:-8000}" DEMO_MODE=false
export MQTT_CLIENT_ID="${MQTT_CLIENT_ID:-ite26-blue-local-$(hostname -s)}"
printf '\nOtevřete http://localhost:%s\nUkončení: Ctrl+C\n\n' "$PORT"
exec .venv/bin/python -m backend "$@"
