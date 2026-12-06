#!/usr/bin/env bash
set -Eeuo pipefail

REPO_URL="https://github.com/geek247-amzo/postlane.git"
INSTALL_DIR="${POSTLANE_INSTALL_DIR:-/opt/postlane}"

die() { printf 'Postlane install: %s\n' "$*" >&2; exit 1; }

if [[ "${EUID}" -ne 0 ]]; then
  die "Run with sudo, for example: curl -fsSL https://raw.githubusercontent.com/geek247-amzo/postlane/main/install.sh | sudo bash"
fi
[[ -r /etc/os-release ]] || die "This installer supports Ubuntu 22.04 and 24.04."
. /etc/os-release
[[ "${ID:-}" == ubuntu && ("${VERSION_ID:-}" == 22.04 || "${VERSION_ID:-}" == 24.04) ]] || die "Supported operating systems: Ubuntu 22.04 and 24.04."

if [[ ! -f "$INSTALL_DIR/compose.yaml" ]]; then
  command -v git >/dev/null || { apt-get update; DEBIAN_FRONTEND=noninteractive apt-get install -y git; }
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"
[[ -f compose.yaml && -f scripts/configure.py ]] || die "Install directory does not contain Postlane."

if ! docker compose version >/dev/null 2>&1; then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io docker-compose-v2
fi
systemctl enable --now docker

if [[ ! -e .env ]]; then
  if [[ ! -r /dev/tty ]]; then die "An interactive terminal is required for first-time setup."; fi
  printf 'Workspace hostname (example: inbox.example.com): ' >/dev/tty
  IFS= read -r APP_HOST </dev/tty
  printf 'Mail server hostname (example: mail.example.com): ' >/dev/tty
  IFS= read -r MAIL_HOST </dev/tty
  [[ "$APP_HOST" =~ ^[A-Za-z0-9.-]+$ && "$MAIL_HOST" =~ ^[A-Za-z0-9.-]+$ ]] || die "Enter valid DNS hostnames."
  python3 scripts/configure.py --host "$APP_HOST" --mail-host "$MAIL_HOST"
  chmod 600 .env
fi

APP_HOST="$(sed -n 's/^APP_HOST=//p' .env | head -n 1)"
MAIL_HOST="$(sed -n 's/^MAIL_HOST=//p' .env | head -n 1)"
[[ -n "$APP_HOST" && -n "$MAIL_HOST" ]] || die "APP_HOST and MAIL_HOST must be set in .env."

python3 scripts/sync_secrets.py
docker compose config --quiet
docker compose up -d --build
docker compose --profile mail up -d stalwart

printf '\nPostlane containers are starting.\n'
docker compose ps
printf '\nBefore using mail, complete the Stalwart setup over an SSH tunnel:\n'
printf '  ssh -L 8080:127.0.0.1:8080 <your-ubuntu-user>@<server-ip>\n'
printf 'Then open http://127.0.0.1:8080 and follow the Stalwart setup wizard.\n'
printf 'After Postlane first-run setup, connect Stalwart under Settings > Mail server. The restricted key is encrypted in the Postlane database.\n'
printf 'Alternatively, configure STALWART_API_URL and STALWART_API_TOKEN in %s/.env and recreate app/worker.\n' "$INSTALL_DIR"
printf 'Point %s to this server; configure mail DNS, reverse DNS and trusted mail TLS before accepting mail.\n' "$MAIL_HOST"
printf 'Open https://%s for Postlane first-run setup. Read BOOTSTRAP_TOKEN locally with: sudo grep ^BOOTSTRAP_TOKEN= %s/.env\n' "$APP_HOST" "$INSTALL_DIR"
printf '\nInstall path: %s\n' "$INSTALL_DIR"
