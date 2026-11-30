#!/usr/bin/env bash
# Run by the Deploy workflow over SSH. The job copies this commit's version to
# $DEPLOY_ROOT/.ci-deploy.sh first, so nothing has to exist on the server beforehand:
#
#   DEPLOY_ROOT=/opt/apps/alexandria bash /opt/apps/alexandria/.ci-deploy.sh deploy <commit>
#
# Accepts exactly `deploy <commit>`. Reads a gzipped tar on stdin holding `deploy/`
# (compose file, scripts, systemd units, generated .env) and `registry-auth` (`<user>:<token>`,
# short-lived GHCR token), swaps `deploy/` in, and runs deploy.sh.
set -euo pipefail

main() {
  local command="$*"
  if [[ ! "$command" =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
    echo "refused: expected 'deploy <commit>'" >&2
    exit 2
  fi
  local commit="${BASH_REMATCH[1]}"

  local root staging
  root="$(cd "${DEPLOY_ROOT:?}" && pwd)"
  umask 077
  staging="$(mktemp -d "$root/.incoming.XXXXXX")"
  # shellcheck disable=SC2064 # expand now: $staging is local
  trap "rm -rf -- '${staging:?}'" EXIT

  tar -xzf - -C "$staging" --no-same-owner
  [[ -f "$staging/deploy/docker-compose.prod.yml" && -f "$staging/deploy/.env" ]] ||
    { echo "incomplete bundle" >&2; exit 1; }
  grep -qx "IMAGE_TAG='$commit'" "$staging/deploy/.env" ||
    { echo "bundle is not for $commit" >&2; exit 1; }

  # Scoped Docker config for pulling private GHCR images without keeping credentials on disk.
  if [[ -f "$staging/registry-auth" ]]; then
    mkdir "$staging/docker"
    printf '{"auths":{"ghcr.io":{"auth":"%s"}}}\n' "$(tr -d '\n' <"$staging/registry-auth" | base64 -w0)" \
      >"$staging/docker/config.json"
    export DOCKER_PULL_CONFIG="$staging/docker"
  fi

  # Keep previous deploy/ next to it for inspection or rollback.
  rm -rf -- "${root:?}/deploy.previous"
  if [[ -d "$root/deploy" ]]; then mv "$root/deploy" "$root/deploy.previous"; fi
  mv "$staging/deploy" "$root/deploy"
  chmod +x "$root/deploy/scripts/"*.sh "$root/deploy/systemd/install.sh"

  "$root/deploy/scripts/deploy.sh"
}

main "$@"
exit
