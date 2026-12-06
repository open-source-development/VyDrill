#!/usr/bin/env sh
#
# Start VyDrill on macOS or Linux.
#
# The only thing the user needs is Python. Everything else — the virtual
# environment, the dependencies, the application itself — is set up by
# launcher.py, which this script calls.
#
#   ./run.sh                 start VyDrill
#   ./run.sh --no-window     start it without the interface
#   ./run.sh --browser       start it in a local browser instead of a window
#   ./run.sh --verbose       print the engine's log to the terminal
#
# The script works from any folder and from any copy of the project: the
# launcher notices when the virtual environment belongs to another machine
# or another folder and repairs it by itself.

set -e

# Resolve this script's own directory, so the project may live anywhere.
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# Is this interpreter new enough? VyDrill needs Python 3.11 or newer.
is_supported() {
    command -v "$1" >/dev/null 2>&1 &&
        "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

# Find a Python 3.11 or newer. The newest one is tried first, so a machine
# with several Python versions uses the one it is meant to use.
PYTHON=""
for candidate in \
    "$VIRTUAL_ENV/bin/python" \
    python3.13 python3.12 python3.11 python3 python
do
    if is_supported "$candidate"; then
        PYTHON="$candidate"
        break
    fi
done

if [ -z "$PYTHON" ]; then
    echo "VyDrill needs Python 3.11 or newer, and no suitable Python was found." >&2
    echo "Install it from https://www.python.org/downloads/ and try again." >&2
    echo "On Ubuntu: sudo apt install python3 python3-venv" >&2
    exit 1
fi

exec "$PYTHON" "$HERE/launcher.py" "$@"
