#!/usr/bin/env bash
# JobHunter backend installer for an Oracle Cloud Always Free VM
# (Ubuntu 22.04/24.04). Run as root or with sudo, from anywhere:
#   sudo JOBHUNTER_REPO=https://github.com/<you>/job-hunter.git \
#        bash deploy/oracle/install.sh
# After it finishes: fill /opt/jobhunter/.env, point the Caddyfile
# hostname at this VM, and open ports 80/443 (see DEPLOY.md).
set -euo pipefail

APP_DIR=/opt/jobhunter
REPO_URL="${JOBHUNTER_REPO:-}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Run with sudo." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv git curl debian-keyring debian-archive-keyring apt-transport-https

# Caddy (automatic HTTPS reverse proxy) from the official apt repo.
if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
    > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update
  apt-get install -y caddy
fi

if ! id jobhunter >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$APP_DIR" --shell /usr/sbin/nologin jobhunter || true
fi

if [ ! -f "$APP_DIR/server.py" ]; then
  if [ -z "$REPO_URL" ]; then
    echo "JOBHUNTER_REPO is required when $APP_DIR is empty." >&2
    exit 1
  fi
  git clone "$REPO_URL" "$APP_DIR"
else
  # Refresh an existing clone in place (keeps data/ and .env).
  git -C "$APP_DIR" pull --ff-only || true
fi

python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  echo "=> Edit $APP_DIR/.env now (JWT_SECRET_KEY, API keys), then restart."
fi

install -m 644 "$APP_DIR/deploy/oracle/jobhunter.service" /etc/systemd/system/jobhunter.service
systemctl daemon-reload
systemctl enable --now jobhunter

if [ ! -f /etc/caddy/Caddyfile ]; then
  cp "$APP_DIR/deploy/oracle/Caddyfile.example" /etc/caddy/Caddyfile
  echo "=> Edit /etc/caddy/Caddyfile with your hostname, then: systemctl restart caddy"
else
  echo "=> Existing /etc/caddy/Caddyfile kept; make sure it proxies to 127.0.0.1:8011."
fi

chown -R jobhunter:jobhunter "$APP_DIR"
systemctl restart jobhunter

echo "Done. Backend: http://127.0.0.1:8011/api/health"
echo "Open ports 80/443 in the OCI Security List, point DNS at this VM,"
echo "set the Caddyfile hostname, then: systemctl restart caddy"
