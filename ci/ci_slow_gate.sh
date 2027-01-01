#!/bin/bash
# Decide whether this GitHub Actions run builds, and whether it includes
# the slow set (Check full CI).
#
# Environment:
#   GITHUB_REPOSITORY  owner/repo
#   HEAD_SHA           commit the pull request or push built
#   BEFORE_SHA         previous commit for a push or synchronize; empty if none
#   BASE_SHA           pull request base; used when the pull request is opened
#   EVENT_NAME         push, pull_request, merge_group, workflow_dispatch, workflow_call
#   EVENT_ACTION       opened, synchronize, reopened, labeled, or empty
#   LABEL_NAME         label just added, or empty
#   HAS_FULL_LABEL     true when the pull request already has Check full CI.
#                      The plan reads this from the pull request at job start.
#                      A re-run keeps the original event payload, so the payload
#                      labels are not this value.
#   GH_TOKEN           optional; the public API is used when it is empty
#
# A documentation-only diff whose previous commit has green Final CI,
# Code Coverage, and neuronsimulator.nrn sets carry=true and does not build.
# Issue 1063: a path filter that skips the workflow never reports those
# checks, so the pull request cannot merge. Any other diff builds.
#
# other_label=true when this run was started by a label other than Check
# full CI. That run does not build. Approval re-runs a different run.
#
# Prints carry, build, full, and other_label. When GITHUB_OUTPUT is set,
# writes them there. Exits 0. A GitHub or network error does not carry
# checks forward.

set -u

CARRY=false
BUILD=true
FULL=false
OTHER_LABEL=false

is_doc() {
  case "$1" in
    *.md | *.rst | docs/*) return 0 ;;
    *) return 1 ;;
  esac
}

api_get() {
  # A hung or failed request must not carry checks forward. Callers treat a
  # non-zero status as "not documentation" or "not green".
  if [ -n "${GH_TOKEN:-}" ]; then
    curl -fsS --max-time 30 \
      -H "Authorization: Bearer ${GH_TOKEN}" \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      "$1"
  else
    curl -fsS --max-time 30 \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      "$1"
  fi
}

check_success() {
  local sha="$1"
  local name="$2"
  local enc json
  enc=$(printf '%s' "$name" | jq -sRr @uri)
  json=$(api_get "https://api.github.com/repos/${GITHUB_REPOSITORY}/commits/${sha}/check-runs?check_name=${enc}&per_page=100") || return 1
  printf '%s' "$json" | jq -e --arg n "$name" '
    [.check_runs[] | select(.name == $n)]
    | sort_by(.id)
    | last
    | .conclusion == "success"
  ' > /dev/null
}

docs_only() {
  local before="$1"
  local head="$2"
  local json count=""
  local f
  json=$(api_get "https://api.github.com/repos/${GITHUB_REPOSITORY}/compare/${before}...${head}") || return 1
  # The compare API returns at most 300 files. A full page is not proof
  # that every remaining file is documentation.
  count=$(printf '%s' "$json" | jq -r 'if .files == null then "bad" else (.files | length) end') || return 1
  if [ "$count" = "bad" ] || [ "$count" = "300" ]; then
    return 1
  fi
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    if ! is_doc "$f"; then
      return 1
    fi
  done < <(printf '%s' "$json" | jq -r '.files[]? | .filename, (.previous_filename // empty)')
  return 0
}

case "${EVENT_NAME:-}" in
  push | merge_group)
    FULL=true
    ;;
  workflow_dispatch | workflow_call)
    # A release calls windows.yml. That build always runs.
    FULL=true
    BUILD=true
    ;;
  pull_request)
    if [ "${HAS_FULL_LABEL:-}" = "true" ]; then
      FULL=true
    fi
    ;;
esac

# Adding some other label must not cancel or rebuild this commit.
# other_label marks that run so an approval re-run can leave it alone.
if [ "${EVENT_NAME:-}" = "pull_request" ] && [ "${EVENT_ACTION:-}" = "labeled" ] && [ "${LABEL_NAME:-}" != "Check full CI" ]; then
  BUILD=false
  FULL=false
  OTHER_LABEL=true
fi

if [ "${EVENT_NAME:-}" != "workflow_dispatch" ] && [ "${EVENT_NAME:-}" != "workflow_call" ] && [ "$BUILD" = "true" ]; then
  before=""
  if [ "${EVENT_NAME:-}" = "pull_request" ] && { [ "${EVENT_ACTION:-}" = "opened" ] || [ "${EVENT_ACTION:-}" = "reopened" ]; }; then
    before="${BASE_SHA:-}"
  elif [ -n "${BEFORE_SHA:-}" ] && [ "${BEFORE_SHA}" != "0000000000000000000000000000000000000000" ]; then
    before="${BEFORE_SHA}"
  fi
  if [ -z "$before" ] && [ -n "${HEAD_SHA:-}" ]; then
    before=$(api_get "https://api.github.com/repos/${GITHUB_REPOSITORY}/commits/${HEAD_SHA}" | jq -r '.parents[0].sha // empty') || before=""
  fi
  if [ -n "$before" ] && [ -n "${HEAD_SHA:-}" ] && [ "$before" != "${HEAD_SHA}" ]; then
    if docs_only "$before" "${HEAD_SHA}" \
      && check_success "$before" "Final CI" \
      && check_success "$before" "Code Coverage" \
      && check_success "$before" "neuronsimulator.nrn"; then
      CARRY=true
      BUILD=false
      FULL=false
    fi
  fi
fi

printf 'carry=%s\n' "$CARRY"
printf 'build=%s\n' "$BUILD"
printf 'full=%s\n' "$FULL"
printf 'other_label=%s\n' "$OTHER_LABEL"

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    printf 'carry=%s\n' "$CARRY"
    printf 'build=%s\n' "$BUILD"
    printf 'full=%s\n' "$FULL"
    printf 'other_label=%s\n' "$OTHER_LABEL"
  } >> "$GITHUB_OUTPUT"
fi
