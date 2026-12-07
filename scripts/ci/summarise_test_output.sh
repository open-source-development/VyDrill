#!/usr/bin/env bash
# Run a test command and write a short report of the failure to the job
# summary.
#
# The logs of a failed workflow run can only be read with administrative
# rights, which a contributor who opened a pull request does not have. The
# job summary is public, so the names of the failing tests are written there:
# a failing run can be diagnosed from the run page itself.
#
# Usage:
#   scripts/ci/summarise_test_output.sh "<label>" <command> [arguments...]
#
# The command's output is streamed to the console and captured at the same
# time; the exit status of the command is the exit status of the script.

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
fi

exit "$status"
