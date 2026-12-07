#!/usr/bin/env bash
# Publish the VyDrill GitHub release: create the tag, create the release and
# upload every release asset.
#
# The release assets are far too large for a git blob (GitHub's limit is
# 100 MB and the largest installer is over 600 MB), so they are published as
# release attachments.
#
# A GitHub personal access token with the `repo` scope is required.  Supply
# it through the GITHUB_TOKEN environment variable; the token is never
# written to disk and never passed on a command line, where it would be
# visible in the process list.
#
# Usage:
#   GITHUB_TOKEN=github_pat_... ./scripts/upload_release_assets.sh
#
# Options:
#   --repo <owner/name>     Target repository. Default open-source-development/VyDrill
#   --tag <tag>             Release tag. Default v1.0.0
#   --notes <file>          Release notes. Default docs/RELEASE_NOTES_v1.0.0.md
#   --dry-run               List what would be uploaded and exit.
#
# The script is idempotent: an asset that is already attached to the
# release is skipped, so an interrupted upload can simply be run again.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API="https://api.github.com"

REPO_SLUG="open-source-development/VyDrill"
TAG="v1.0.0"
NOTES_FILE="${REPO_ROOT}/docs/RELEASE_NOTES_v1.0.0.md"
DRY_RUN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --repo) REPO_SLUG="$2"; shift 2 ;;
        --tag) TAG="$2"; shift 2 ;;
        --notes) NOTES_FILE="$2"; shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "ERROR: GITHUB_TOKEN is not set." >&2
    echo "       Create a personal access token with the 'repo' scope at" >&2
    echo "       https://github.com/settings/tokens and export it:" >&2
    echo "           export GITHUB_TOKEN=github_pat_..." >&2
    exit 1
fi

AUTH=(-H "Authorization: Bearer ${GITHUB_TOKEN}" -H "Accept: application/vnd.github+json"
      -H "X-GitHub-Api-Version: 2022-11-28")

INSTALLER_DIR="${REPO_ROOT}/apps/installers"
MOBILE_DIR="${REPO_ROOT}/apps/Mobile_apk"

# --- the assets -------------------------------------------------------------
ASSETS=(
    "${INSTALLER_DIR}/SHA256SUMS"
    "${INSTALLER_DIR}/SHA256SUMS.asc"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-amd64.deb"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-amd64.tar.xz"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-amd64.tar.xz.asc"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-i386.deb"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-i386.tar.xz"
    "${INSTALLER_DIR}/vydrill-1.0.0-linux-i386.tar.xz.asc"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-amd64.msi"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-amd64.tar.xz"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-amd64.tar.xz.asc"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-i386.msi"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-i386.tar.xz"
    "${INSTALLER_DIR}/vydrill-1.0.0-windows-i386.tar.xz.asc"
    "${MOBILE_DIR}/VyDrill-1.0.0-universal.apk"
    "${MOBILE_DIR}/VyDrill-1.0.0-arm64-v8a.apk"
    "${MOBILE_DIR}/VyDrill-1.0.0-armeabi-v7a.apk"
    "${MOBILE_DIR}/VyDrill.apk"
    "${MOBILE_DIR}/VyDrill-YouTube-1.0.0-universal.apk"
    "${MOBILE_DIR}/VyDrill-YouTube-1.0.0-arm64-v8a.apk"
    "${MOBILE_DIR}/VyDrill-YouTube-1.0.0-armeabi-v7a.apk"
    "${MOBILE_DIR}/VyDrill-YouTube.apk"
)

# --- preflight --------------------------------------------------------------
missing=0
for asset in "${ASSETS[@]}"; do
    if [ ! -f "$asset" ]; then
        echo "ERROR: missing release asset: $asset" >&2
        missing=1
    fi
done
if [ "$missing" -ne 0 ]; then
    exit 1
fi

echo "=== Release assets (${#ASSETS[@]} files) ==="
total=0
for asset in "${ASSETS[@]}"; do
    size=$(stat -c%s "$asset")
    total=$((total + size))
    printf '  %-46s %10s\n' "$(basename "$asset")" "$(numfmt --to=iec --suffix=B "$size" 2>/dev/null || echo "$size")"
done
printf '  %-46s %10s\n' "TOTAL" "$(numfmt --to=iec --suffix=B "$total" 2>/dev/null || echo "$total")"
echo ""

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run: nothing was uploaded."
    exit 0
fi

# --- the tag ----------------------------------------------------------------
# The tag points at the commit that is already on the default branch, so it
# is created through the API rather than by pushing a tag object.
echo "=== Creating the tag ${TAG} ==="
tag_sha=$(curl -fsS "${AUTH[@]}" \
    -H "Content-Type: application/json" \
    -X POST "${API}/repos/${REPO_SLUG}/git/refs" \
    -d "$(printf '{"ref":"refs/tags/%s","sha":"%s"}' "$TAG" "$(git -C "$REPO_ROOT" rev-parse HEAD)")" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["object"]["sha"])') \
    || tag_sha=""
if [ -z "$tag_sha" ]; then
    echo "  the tag already exists; reusing it"
else
    echo "  created ${tag_sha}"
fi
echo ""

# --- the release ------------------------------------------------------------
echo "=== Creating the release ${TAG} ==="
release_json=$(curl -fsS "${AUTH[@]}" \
    -H "Content-Type: application/json" \
    -X POST "${API}/repos/${REPO_SLUG}/releases" \
    -d "$(python3 - "$TAG" "$NOTES_FILE" <<'PY'
import json, sys
tag, notes_path = sys.argv[1], sys.argv[2]
with open(notes_path, encoding="utf-8") as handle:
    body = handle.read()
print(json.dumps({
    "tag_name": tag,
    "name": "VyDrill 1.0.0",
    "body": body,
    "draft": False,
    "prerelease": False,
}))
PY
)") || release_json=""
if [ -z "$release_json" ]; then
    echo "  the release already exists; using it"
    release_json=$(curl -fsS "${AUTH[@]}" "${API}/repos/${REPO_SLUG}/releases/tags/${TAG}")
fi
upload_url=$(printf '%s' "$release_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["upload_url"])')
release_id=$(printf '%s' "$release_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
# The upload URL comes back as a template — `.../assets{?name,label}` — and
# the template part is not part of the address.
upload_url="${upload_url%%\{*}"
echo "  release id ${release_id}"
echo ""

# --- the assets -------------------------------------------------------------
echo "=== Uploading the assets ==="
existing=$(curl -fsS "${AUTH[@]}" "${API}/repos/${REPO_SLUG}/releases/${release_id}/assets" \
    | python3 -c 'import json,sys; print("\n".join(a["name"] for a in json.load(sys.stdin)))')

for asset in "${ASSETS[@]}"; do
    name=$(basename "$asset")
    if printf '%s\n' "$existing" | grep -qxF "$name"; then
        echo "  skipping ${name} (already attached)"
        continue
    fi
    size=$(stat -c%s "$asset")
    encoded=$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$name")
    echo "  uploading ${name} (${size} bytes)"
    curl -fsS --retry 5 --retry-delay 5 --retry-connrefused \
        "${AUTH[@]}" \
        -H "Content-Type: application/octet-stream" \
        -X POST "${upload_url}?name=${encoded}" \
        --data-binary "@${asset}" \
        -o /dev/null
    echo "    done"
done

echo ""
echo "=== Release published ==="
echo "  ${API}/repos/${REPO_SLUG}/releases/tag/${TAG}"
