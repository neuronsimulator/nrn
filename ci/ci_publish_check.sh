#!/bin/bash
# Create a completed check run on HEAD_SHA.
# Usage: ci_publish_check.sh NAME CONCLUSION TITLE SUMMARY
# Requires GH_TOKEN, GITHUB_REPOSITORY, and HEAD_SHA.
# The check is what branch protection reads. The job that runs this script
# must not itself be named Final CI or Code Coverage: a skipped job with
# that name is reported, and a skipped required check does not block the merge.

set -euo pipefail

name="$1"
conclusion="$2"
title="$3"
summary="$4"

# A pull request from a fork cannot create a check on the base repository.
# The default-branch workflow_run publishes those checks and does not check
# out the pull request. Same-repo pull requests and branch pushes publish here.
if [ -n "${GITHUB_EVENT_PATH:-}" ] && [ -f "${GITHUB_EVENT_PATH}" ]; then
  pr_head=$(jq -r '.pull_request.head.sha // empty' "$GITHUB_EVENT_PATH")
  head_repo=$(jq -r '.pull_request.head.repo.full_name // empty' "$GITHUB_EVENT_PATH")
  if [ -z "${HEAD_SHA:-}" ]; then
    if [ -n "$pr_head" ]; then
      HEAD_SHA=$pr_head
    else
      HEAD_SHA=${GITHUB_SHA:-}
    fi
    export HEAD_SHA
  fi
  if [ -n "$pr_head" ] && [ "$head_repo" != "${GITHUB_REPOSITORY:-}" ]; then
    echo "Fork pull request: not publishing ${name}."
    exit 0
  fi
fi

if [ -z "${HEAD_SHA:-}" ]; then
  echo "HEAD_SHA is required" >&2
  exit 1
fi

jq -n \
  --arg name "$name" \
  --arg sha "$HEAD_SHA" \
  --arg conclusion "$conclusion" \
  --arg title "$title" \
  --arg summary "$summary" \
  '{name:$name, head_sha:$sha, status:"completed", conclusion:$conclusion, output:{title:$title, summary:$summary}}' \
  | gh api --method POST "repos/${GITHUB_REPOSITORY}/check-runs" --input -
