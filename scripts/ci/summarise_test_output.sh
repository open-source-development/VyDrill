#!/usr/bin/env bash
# Run a test command and report the failure where everybody can read it.
#
# The logs of a failed workflow run can only be read with administrative
# rights, which a contributor who opened a pull request does not have. Two
# places are public, so the failure is written to both:
#
#   * the job summary, which is rendered on the run page itself;
#   * workflow-command annotations, which are attached to the check run and
#     are readable through the public API.
#
# The annotations are what make a failing run diagnosable without any rights
# at all: each failing test becomes one annotation carrying its file and its
# name.
#
# Usage:
#   scripts/ci/summarise_test_output.sh "<label>" <command> [arguments...]
#
# The command's output is streamed to the console and captured at the same
# time; the exit status of the command is the exit status of the script.
#
# The full log is also written to "$CI_TEST_LOG_FILE" when that variable names
# a file, so the workflow can attach it to the run.
#
# "$CI_TEST_PATH_PREFIX" is prepended to the file an annotation points at, so
# that a path the test runner prints relative to its own root still names a
# file in the repository.

set -uo pipefail

label="${1:-tests}"
shift || true

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <label> <command> [arguments...]" >&2
    exit 2
fi

log="$(mktemp)"
trap 'rm -f "$log"' EXIT

set +e
"$@" 2>&1 | tee "$log"
status="${PIPESTATUS[0]}"
set -e

if [ -n "${CI_TEST_LOG_FILE:-}" ]; then
    mkdir -p "$(dirname "$CI_TEST_LOG_FILE")"
    cp "$log" "$CI_TEST_LOG_FILE"
fi

if [ "$status" -ne 0 ]; then
    summary="${GITHUB_STEP_SUMMARY:-}"
    if [ -n "$summary" ]; then
        {
            echo "### ${label} failed"
            echo ""
            echo "The failing tests are listed below. The full log is attached to"
            echo "the workflow run."
            echo ""
            echo '```text'
            grep -E "(^FAILED|^ERROR|^FAIL |^E +|AssertionError|^Error:)" "$log" \
                | head -n 60 || true
            echo '```'
            echo ""
            echo "<details><summary>The last 60 lines of the output</summary>"
            echo ""
            echo '```text'
            tail -n 60 "$log" || true
            echo '```'
            echo "</details>"
        } >> "$summary"
    fi

    # -- Public annotations -------------------------------------------------
    #
    # One annotation per failing test, carrying the file the test lives in.
    # The annotation is what a reader without any rights sees, so it says
    # which test failed and not merely that something failed.
    python3 - "$log" "$label" "${CI_TEST_PATH_PREFIX:-}" <<'PY' || true
import re
import sys

log_path, label, prefix = sys.argv[1], sys.argv[2], sys.argv[3]

with open(log_path, encoding="utf-8", errors="replace") as handle:
    lines = handle.read().splitlines()


def escape(value: str) -> str:
    """Make a string safe as the message of a workflow command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    """Make a string safe as a property of a workflow command."""
    return escape(value).replace(":", "%3A").replace(",", "%2C")


# pytest reports "FAILED <file>::<test> - <reason>" and
# "ERROR <file>::<test> - <reason>"; vitest reports
# "FAIL  <file> > <suite> > <test>".
vitest_line = re.compile(r"^\s*FAIL\s+(\S+\.(?:tsx?|jsx?))\s*(?:>\s*(.*))?$")

emitted = 0
for line in lines:
    if line.startswith("FAILED ") or line.startswith("ERROR "):
        head, _, reason = line.partition(" - ")
        location = head.split(" ", 1)[1].strip()
        path, _, name = location.rpartition("::")
        if not path:
            path, name = location, location
        message = f"{label}: {name}"
        if reason.strip():
            message += f" — {reason.strip()}"
        print(f"::error file={escape_property(path)}::{escape(message)}")
        emitted += 1
        continue

    match = vitest_line.match(line)
    if match:
        path, suite = match.group(1), (match.group(2) or "").strip()
        message = f"{label}: {suite or path}"
        print(f"::error file={escape_property(prefix + path)}::{escape(message)}")
        emitted += 1

if emitted == 0:
    # Nothing recognisable was found, so the tail of the log is the report.
    tail = "\n".join(lines[-40:])
    print(
        "::error title="
        + escape_property(f"{label} failed")
        + "::"
        + escape("the failing test could not be identified; the last lines follow")
        + "%0A"
        + escape(tail)
    )
PY
fi

exit "$status"
