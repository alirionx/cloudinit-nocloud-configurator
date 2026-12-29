#!/usr/bin/env bash
# DEP-016: the chart must point to an existing image. Checks that the image tag used by default
# (`appVersion` in Chart.yaml) exists in the registry. The app version of this checkout may still
# be missing: docker-image.yml publishes it with the push that contains it (DEP-015).
#
#   deploy/check-image.sh          # CI check
#   deploy/check-image.sh --wait   # before a chart release: wait up to 20 minutes for the image
#
# Requires helm, curl and jq. The image must be public.
set -euo pipefail

cd "$(dirname "$0")/.."
CHART=deploy/helm/cloudinit-nocloud-configurator

tag="$(helm show chart "$CHART" | awk '/^appVersion:/ {gsub(/"/, "", $2); print $2}')"
repository="$(helm show values "$CHART" | awk '/^image:/ {f=1} f && /^  repository:/ {print $2; exit}')"
app_version="$(jq -r .version frontend/package.json)"
path="${repository#ghcr.io/}"

# Prints the HTTP status of the image manifest (200: exists, 404: missing).
manifest_status() {
  local token
  token="$(curl -sf "https://ghcr.io/token?scope=repository:${path}:pull" | jq -r .token)" || return 1
  curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer ${token}" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/${path}/manifests/${tag}"
}

deadline=$((SECONDS + 1200))
while true; do
  status="$(manifest_status)" || status="no answer"
  if [ "$status" = 200 ]; then
    echo "Image ${repository}:${tag} exists."
    exit 0
  fi
  if [ "${1:-}" != "--wait" ]; then break; fi
  if [ "$SECONDS" -ge "$deadline" ]; then break; fi
  echo "Waiting for ${repository}:${tag} (${status})"
  sleep 15
done

if [ "$status" != 404 ]; then
  echo "::error::Could not check ${repository}:${tag} in the registry (${status})."
  exit 1
fi
if [ "${1:-}" != "--wait" ] && [ "$tag" = "$app_version" ]; then
  echo "Image ${repository}:${tag} does not exist yet; it is released from this version of the app."
  exit 0
fi
echo "::error file=${CHART}/Chart.yaml::Image ${repository}:${tag} does not exist. Set 'appVersion' in ${CHART}/Chart.yaml to a released app version."
exit 1
