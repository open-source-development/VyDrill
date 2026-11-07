#!/usr/bin/env bash
#
# Build the OS-neutral VyDrill distribution.
#
# Produces the wheel, the source distribution and the portable zipapp bundle.
# There is no per-operating-system artefact: the same files run on Windows,
# macOS and Linux.
#
# Usage:
#   build/scripts/build-distribution.sh [--skip-ui] [--no-isolation] [--skip-portable]
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"

exec "$PYTHON" "$REPO_ROOT/build/scripts/build_distribution.py" "$@"
