#!/usr/bin/env bash
# DEP-014: a changed chart needs a new version. Fails if the tag chart-v<version> of the
# version in Chart.yaml exists and the chart directory differs from it. A version without
# tag is new. Only the chart counts, not the generated manifests in deploy/k8s (DEP-007).
#
#   deploy/check-chart-version.sh     # needs the tags (CI: checkout with fetch-depth: 0)
set -euo pipefail

cd "$(dirname "$0")/.."
CHART=deploy/helm/cloudinit-nocloud-configurator

version="$(helm show chart "$CHART" | awk '/^version:/ {print $2}')"
tag="chart-v${version}"

if ! git rev-parse -q --verify "refs/tags/${tag}" >/dev/null; then
  echo "Chart version ${version} is new (no tag ${tag})."
  exit 0
fi
if git diff --quiet "${tag}" -- "$CHART"; then
  echo "Chart unchanged since ${tag}."
  exit 0
fi
echo "::error file=${CHART}/Chart.yaml::Chart version ${version} is already released (tag ${tag}), but the chart changed since. Increase 'version' in ${CHART}/Chart.yaml."
git --no-pager diff --stat "${tag}" -- "$CHART" >&2
exit 1
