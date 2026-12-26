#!/usr/bin/env bash
# Install and enable the backup and healthcheck systemd timers on the server:
#   sudo /opt/apps/alexandria-prod/current/systemd/install.sh deploy
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
user="${1:?usage: install.sh <deploy-user>}"
id "$user" >/dev/null 2>&1 || { echo "user not found: $user" >&2; exit 1; }

unit_dir="$(cd "$(dirname "$0")" && pwd)"
deploy_dir="$(cd "$unit_dir/.." && pwd)"

for src in "$unit_dir"/alexandria-*.service "$unit_dir"/alexandria-*.timer; do
  name="$(basename "$src")"
  sed -e "s|__DEPLOY_USER__|$user|g" -e "s|__DEPLOY_DIR__|$deploy_dir|g" \
    "$src" >"/etc/systemd/system/$name"
  chmod 644 "/etc/systemd/system/$name"
done

systemctl daemon-reload
systemctl enable --now alexandria-backup.timer alexandria-healthcheck.timer
systemctl list-timers 'alexandria-*' --no-pager
