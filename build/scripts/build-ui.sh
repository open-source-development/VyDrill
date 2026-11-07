#!/usr/bin/env bash
#
# Build the VyDrill user interface and install it into the Python package.
#
# This is a thin wrapper around build/scripts/build_ui.py, which does the real
# work and is cross-platform. The wrapper exists so the common case can be
# run from a shell on any operating system.
#
# Usage:
#   build/scripts/build-ui.sh [--skip-install] [--skip-npm-install]
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"

exec "$PYTHON" "$REPO_ROOT/build/scripts/build_ui.py" "$@"
