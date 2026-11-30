#!/usr/bin/env bash
# Run rclone against the R2 remote defined in deploy/.env, e.g.:
#   deploy/scripts/r2.sh lsf r2:alexandria-backups/db/daily
set -euo pipefail
source "$(dirname "$0")/lib.sh"
export_r2_remote
exec rclone "$@"
