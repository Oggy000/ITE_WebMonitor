#!/usr/bin/env bash
# Explicit allowlist: no .env, database, virtualenv, SSH keys or build artifacts.
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p -- "$project_dir/.deploy"
tar --exclude='__pycache__' --exclude='*.pyc' -C "$project_dir" \
  -czf "$project_dir/.deploy/observatory.tar.gz" \
  backend frontend config deploy docs requirements.txt Dockerfile compose.yaml \
  .dockerignore .env.example README.md start.sh
printf 'Deployment bundle: %s/.deploy/observatory.tar.gz\n' "$project_dir"
printf 'The bundle has no secrets. Transfer your existing .env separately over SSH.\n'
