#!/bin/bash
# Add Check full CI when it is absent, then re-run the current runs.
#
# Usage: ci_label_full_and_rerun.sh PR_NUMBER HEAD_SHA
#
# If the label is already set, exit without starting the jobs again.
# The workflow token's labeled event does not start the CI workflows.
# ci/ci_rerun_full.sh re-runs the runs that already exist for this commit.

set -euo pipefail

PR=${1:?PR number}
SHA=${2:?HEAD_SHA}
REPO=${GITHUB_REPOSITORY:?}

has=$(gh pr view "$PR" --repo "$REPO" --json labels \
  --jq 'if any(.labels[]; .name == "Check full CI") then "true" else "false" end')
if [ "$has" = true ]; then
  echo "Check full CI is already set on pull request ${PR}."
  exit 0
fi

gh pr edit "$PR" --add-label "Check full CI" --repo "$REPO"
bash "$(cd "$(dirname "$0")" && pwd)/ci_rerun_full.sh" "$SHA"
