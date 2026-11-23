#!/usr/bin/env bash
# Based on https://docs.docker.com/engine/install/debian/ (official Apt repository).
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
  exec sudo bash "$0" "$@"
fi
if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
  systemctl enable --now docker
  printf 'Docker and Compose are already installed.\n'
  exit 0
fi
. /etc/os-release
if [[ ${ID:-} != debian || ! ${VERSION_ID:-} =~ ^(12|13)$ ]]; then
  printf 'This installer supports Debian 12/13. Check /etc/os-release and the official Docker instructions.\n' >&2
  exit 1
fi
# Do not remove packages belonging to an existing container installation.
for package in docker.io docker-compose docker-doc docker-buildx podman-docker containerd runc; do
  if [[ $(dpkg-query -W -f='${Status}' "$package" 2>/dev/null || true) == 'install ok installed' ]]; then
    printf 'Existing package %s requires manual review before installing Docker CE.\n' "$package" >&2
    printf 'See https://docs.docker.com/engine/install/debian/#uninstall-old-versions\n' >&2
    exit 1
  fi
done
apt-get update
apt-get install -y ca-certificates curl
install -m 0755 -d /etc/apt/keyrings
docker_key_temp=$(mktemp)
trap 'rm -f -- "$docker_key_temp"' EXIT
curl -fsSL https://download.docker.com/linux/debian/gpg -o "$docker_key_temp"
install -m 0644 "$docker_key_temp" /etc/apt/keyrings/docker.asc
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: ${VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
docker compose version
