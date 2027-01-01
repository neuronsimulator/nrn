#!/bin/bash
# One pull-request comment that says what CI did and what to do next.
#
# NEURON CI, wheels, coverage, and the Windows installer each call this when
# their build finished. The comment is edited in place. Azure is read from
# its public build record, matched on pr.sourceSha. Elapsed time uses the
# build's startTime, so a retry does not count the hours the failed build
# sat. A retry that finishes after every GitHub job is picked up the next
# time one of those jobs updates the comment.
#
# Formatting and YAML are omitted. A skipped build does not call this script.
# Older commits keep the newest comment for that commit and no separate
# Azure timing line.
#
# Usage:
#   WORKFLOW_LABEL, WORKFLOW_RESULT, PR_NUMBER, HEAD_SHA, GITHUB_REPOSITORY,
#   and GH_TOKEN are required. GITHUB_RUN_ID supplies the start (created_at).
#   WHEELS_URL is the merged wheels artifact, when this is the wheels job.
#   DRY_RUN=1 prints the comment and does not post. START_ISO and FINISH_ISO
#   override the run lookup. --self-test checks the arithmetic and Azure.
#   --refresh rewrites the current commit's comment from the saved rows.
#
# A negative or sub-30-second span is "<1 min". Otherwise minutes are
# (seconds + 30) / 60.

set -uo pipefail

ORDER=(
  "NEURON CI"
  "Wheels"
  "Code coverage"
  "Windows installer"
  "Azure"
)

declare -gA STARTS=()
declare -gA FINISHES=()
declare -gA RESULTS=()
AZURE_LOOKED=false
AZURE_LINE=""
AZURE_LINK=""
WHEELS_LINK=""
COMMENT_ID=""
LABEL_KNOWN=false
LABEL_ON=false

reset_rows() {
  STARTS=()
  FINISHES=()
  RESULTS=()
  declare -gA STARTS=()
  declare -gA FINISHES=()
  declare -gA RESULTS=()
}

set_row() {
  local result=${4:-}
  if [ -z "$result" ]; then
    if [ "$3" = "running" ]; then
      result=running
    else
      result=success
    fi
  fi
  STARTS["$1"]=$2
  FINISHES["$1"]=$3
  RESULTS["$1"]=$result
}

to_epoch() {
  date -u -d "$1" +%s
}

# Round a start/finish pair to a minute string. Under 30 seconds is "<1 min".
elapsed_text() {
  local delta
  delta=$(( $(to_epoch "$2") - $(to_epoch "$1") ))
  if [ "$delta" -lt 30 ]; then
    printf '<1 min'
  else
    printf '%s min' $(( (delta + 30) / 60 ))
  fi
}

parse_rows() {
  local line label start finish result rest
  while IFS= read -r line; do
    line=${line%$'\r'}
    case "$line" in
      '<!-- ci-row:'*)
        line=${line#<!-- ci-row:}
        line=${line% -->}
        label=${line%%|*}
        rest=${line#*|}
        start=${rest%%|*}
        rest=${rest#*|}
        finish=${rest%%|*}
        result=${rest#*|}
        if [ "$result" = "$rest" ]; then
          result=""
        fi
        if [ -n "$label" ] && [ -n "$start" ] && [ -n "$finish" ]; then
          set_row "$label" "$start" "$finish" "$result"
        fi
        ;;
      '<!-- ci-link:wheels '*)
        WHEELS_LINK=${line#<!-- ci-link:wheels }
        WHEELS_LINK=${WHEELS_LINK% -->}
        ;;
      '<!-- ci-link:azure '*)
        AZURE_LINK=${line#<!-- ci-link:azure }
        AZURE_LINK=${AZURE_LINK% -->}
        ;;
    esac
  done <<<"$1"
}

result_word() {
  case "$1" in
    success|succeeded) printf passed ;;
    failure|failed|canceled) printf failed ;;
    success-retry) printf 'passed on retry' ;;
    failure-retry) printf 'failed on retry' ;;
    running) printf running ;;
    *) printf passed ;;
  esac
}

sentence_for() {
  local label=$1 word text
  word=$(result_word "${RESULTS[$label]}")
  case "$label" in
    "NEURON CI") text="Ubuntu CI ${word}" ;;
    Wheels) text="the wheels ${word}" ;;
    Azure) text="Azure ${word}" ;;
    "Code coverage") text="code coverage ${word}" ;;
    "Windows installer") text="the Windows installer ${word}" ;;
    *) text="${label} ${word}" ;;
  esac
  printf '%s%s.' "$(printf '%s' "$text" | cut -c1 | tr '[:lower:]' '[:upper:]')" "$(printf '%s' "$text" | cut -c2-)"
}

row_labels() {
  local label
  declare -A seen=()
  for label in "${ORDER[@]}"; do
    if [ -n "${STARTS[$label]:-}" ]; then
      printf '%s\n' "$label"
      seen["$label"]=1
    fi
  done
  for label in "${!STARTS[@]}"; do
    if [ -z "${seen[$label]:-}" ]; then
      printf '%s\n' "$label"
    fi
  done
}

row_result() {
  local label=$1
  if [ -n "${RESULTS[$label]:-}" ]; then
    printf '%s' "${RESULTS[$label]}"
  elif [ "${FINISHES[$label]:-}" = "running" ]; then
    printf running
  else
    printf success
  fi
}

any_result() {
  local label want=$1
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    if [ "$(row_result "$label")" = "$want" ]; then
      return 0
    fi
  done < <(row_labels)
  return 1
}

has_slow_row() {
  [ -n "${STARTS[Code coverage]:-}" ] || [ -n "${STARTS[Windows installer]:-}" ]
}

read_label() {
  local val
  if [ "$LABEL_KNOWN" = true ]; then
    return 0
  fi
  LABEL_KNOWN=true
  LABEL_ON=false
  if [ "${CHECK_FULL_LABEL+x}" = x ]; then
    if [ "$CHECK_FULL_LABEL" = true ]; then
      LABEL_ON=true
    fi
    return 0
  fi
  val=$(gh api "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}" \
    --jq '[.labels[].name] | index("Check full CI") != null' 2>/dev/null || printf false)
  if [ "$val" = true ]; then
    LABEL_ON=true
  fi
}

fast_passed() {
  [ -n "${STARTS[NEURON CI]:-}" ] && [ -n "${STARTS[Wheels]:-}" ] && [ -n "${STARTS[Azure]:-}" ] \
    && [ "$(row_result "NEURON CI")" = success ] \
    && [ "$(row_result Wheels)" = success ] \
    && { [ "$(row_result Azure)" = success ] || [ "$(row_result Azure)" = success-retry ]; }
}

status_lines() {
  local label
  read_label
  if fast_passed && ! has_slow_row && [ "$LABEL_ON" = false ] && ! any_result running; then
    printf '%s\n' "Fast CI passed for \`${HEAD_SHA}\`."
    printf '\n'
    printf '%s\n' "Ubuntu CI, the wheels, and Azure passed. Final CI and Code Coverage are not reported yet, so this pull request cannot merge."
    printf '\n'
    printf '%s\n' "Next: add the Check full CI label when you want the slow jobs. That restarts the fast and slow GitHub Actions jobs from the beginning. Formatting, the YAML check, and Azure stay as they are."
    return 0
  fi
  if any_result failure || any_result failure-retry; then
    printf '%s\n' "CI failed for \`${HEAD_SHA}\`."
  elif [ "$LABEL_ON" = true ] && fast_passed \
    && [ -n "${STARTS[Code coverage]:-}" ] && [ -n "${STARTS[Windows installer]:-}" ] \
    && [ "$(row_result "Code coverage")" = success ] \
    && [ "$(row_result "Windows installer")" = success ]; then
    printf '%s\n' "Full CI passed for \`${HEAD_SHA}\`."
  elif any_result running || [ "$LABEL_ON" = true ]; then
    printf '%s\n' "CI is still running for \`${HEAD_SHA}\`."
  else
    printf '%s\n' "Fast CI passed for \`${HEAD_SHA}\`."
  fi
  printf '\n'
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    sentence_for "$label"
    printf ' '
  done < <(row_labels)
  printf '\n'
  if [ "$LABEL_ON" = false ] && ! has_slow_row && ! any_result failure && ! any_result failure-retry; then
    if any_result running; then
      printf '%s\n' "Final CI and Code Coverage are not reported yet, so this pull request cannot merge."
    fi
  fi
  printf '\n'
  if any_result failure || any_result failure-retry; then
    printf '%s\n' "Next: fix the failure and push, or use Re-run failed jobs on this commit."
  elif any_result running; then
    printf '%s\n' "Next: wait for the jobs still running. Add the Check full CI label when you want the slow jobs. That restarts the fast and slow GitHub Actions jobs from the beginning. Formatting, the YAML check, and Azure stay as they are."
  elif [ "$LABEL_ON" = true ]; then
    printf '%s\n' "Next: merge when the pull request is approved and the required checks are green."
  else
    printf '%s\n' "Next: add the Check full CI label when you want the slow jobs. That restarts the fast and slow GitHub Actions jobs from the beginning. Formatting, the YAML check, and Azure stay as they are."
  fi
}

render_body() {
  local label finish elapsed
  status_lines
  printf '\n'
  printf '%s\n' "| Workflow | Result | Elapsed |"
  printf '%s\n' "| --- | --- | --- |"
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    finish=${FINISHES[$label]}
    if [ "$finish" = "running" ]; then
      printf '| %s | %s | |\n' "$label" "$(result_word "$(row_result "$label")")"
    else
      elapsed=$(elapsed_text "${STARTS[$label]}" "$finish")
      printf '| %s | %s | %s |\n' "$label" "$(result_word "$(row_result "$label")")" "$elapsed"
    fi
  done < <(row_labels)
  if [ -n "$WHEELS_LINK" ] || [ -n "$AZURE_LINK" ]; then
    printf '\n'
  fi
  if [ -n "$WHEELS_LINK" ]; then
    printf 'Wheels artifact: %s\n' "$WHEELS_LINK"
  fi
  if [ -n "$AZURE_LINK" ]; then
    printf 'Azure artifact: %s\n' "$AZURE_LINK"
  fi
  printf '\n'
  printf '<!-- ci-wall-clock %s -->\n' "$HEAD_SHA"
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    printf '<!-- ci-row:%s|%s|%s|%s -->\n' \
      "$label" "${STARTS[$label]}" "${FINISHES[$label]}" "$(row_result "$label")"
  done < <(row_labels)
  if [ -n "$WHEELS_LINK" ]; then
    printf '<!-- ci-link:wheels %s -->\n' "$WHEELS_LINK"
  fi
  if [ -n "$AZURE_LINK" ]; then
    printf '<!-- ci-link:azure %s -->\n' "$AZURE_LINK"
  fi
}

# Newest build for this pull-request head on refs/pull/N/merge.
# Prints "id|start|finish|result|project" or "none".
# Elapsed uses startTime. A retry's startTime is the retry, not the
# original queue, so the wait before Re-run failed jobs is not counted.
azure_lookup() {
  local url json line id start finish status result project attempt
  url="https://dev.azure.com/neuronsimulator/nrn/_apis/build/builds?api-version=7.1&branchName=refs/pull/${PR_NUMBER}/merge&%24top=50&queryOrder=queueTimeDescending"
  json=$(curl -fsS --max-time 30 "$url") || return 1
  line=$(printf '%s' "$json" | jq -r --arg sha "$HEAD_SHA" '
    [.value[]? | select(.triggerInfo["pr.sourceSha"] == $sha)]
    | if length == 0 then "none"
      else .[0]
        | [
            (.id | tostring),
            (.startTime // .queueTime // ""),
            (.finishTime // ""),
            (.status // ""),
            (.result // ""),
            (.project.id // "")
          ] | join("|")
      end
  ') || return 1
  [ -n "$line" ] || return 1
  if [ "$line" = none ]; then
    printf '%s\n' none
    return 0
  fi
  IFS='|' read -r id start finish status result project <<<"$line"
  attempt=1
  if attempt_max=$(curl -fsS --max-time 30 "https://dev.azure.com/neuronsimulator/nrn/_apis/build/builds/${id}/timeline?api-version=7.1" \
    | jq '[.records[]?.attempt // 1] | max // 1'); then
    attempt=$attempt_max
  fi
  if ! [[ "$attempt" =~ ^[0-9]+$ ]]; then
    attempt=1
  fi
  if [ "$status" != completed ] || [ -z "$finish" ]; then
    printf '%s|%s||running|%s\n' "$id" "$start" "$project"
    return 0
  fi
  case "$result" in
    succeeded) result=success ;;
    *) result=failure ;;
  esac
  if [ "$attempt" -gt 1 ]; then
    result="${result}-retry"
  fi
  printf '%s|%s|%s|%s|%s\n' "$id" "$start" "$finish" "$result" "$project"
}

apply_azure_line() {
  local id start finish result project
  [ -n "$AZURE_LINE" ] || return 0
  [ "$AZURE_LINE" = none ] && return 0
  IFS='|' read -r id start finish result project <<<"$AZURE_LINE"
  if [ "$result" = running ]; then
    set_row "Azure" "$start" running running
    return 0
  fi
  set_row "Azure" "$start" "$finish" "$result"
  if [ "$result" = success ] || [ "$result" = success-retry ]; then
    AZURE_LINK="https://dev.azure.com/neuronsimulator/${project}/_apis/build/builds/${id}/artifacts?artifactName=drop&api-version=7.1&%24format=zip"
  fi
}

ensure_azure() {
  local line
  if [ "$AZURE_LOOKED" = true ]; then
    apply_azure_line
    return 0
  fi
  if line=$(azure_lookup); then
    AZURE_LINE=$line
    AZURE_LOOKED=true
    apply_azure_line
  fi
}

comments_json() {
  gh api --paginate \
    "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments?per_page=100" \
    | jq -s '
        if length == 0 then []
        elif (.[0] | type) == "array" then add
        else .
        end
      '
}

# Leave COMMENT_ID set to the highest comment that carries this commit's
# marker, and parse its rows. COMMENT_ID is empty when there is no such
# comment. This must not run in a command substitution: the parsed rows
# have to survive in this shell.
load_existing() {
  local marker json id body
  COMMENT_ID=""
  marker="<!-- ci-wall-clock ${HEAD_SHA} -->"
  json=$(comments_json) || return 1
  id=$(printf '%s' "$json" | jq -r --arg marker "$marker" '
    [ .[] | select((.body // "") | contains($marker)) ]
    | max_by(.id)
    | .id // empty
  ')
  if [ -z "$id" ] || [ "$id" = "null" ]; then
    return 0
  fi
  body=$(printf '%s' "$json" | jq -r --arg id "$id" '
    .[] | select(.id == ($id | tonumber)) | .body // ""
  ')
  parse_rows "$body"
  COMMENT_ID=$id
}

write_comment() {
  local id=$1 body=$2
  if [ -z "$id" ]; then
    jq -n --arg body "$body" '{body:$body}' \
      | gh api --method POST \
        "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments" \
        --input - \
        --jq .id
  else
    jq -n --arg body "$body" '{body:$body}' \
      | gh api --method PATCH \
        "repos/${GITHUB_REPOSITORY}/issues/comments/${id}" \
        --input - \
        --jq .id
  fi
}

read_comment_body() {
  gh api "repos/${GITHUB_REPOSITORY}/issues/comments/${1}" --jq .body
}

delete_older() {
  local keep=$1 marker json old
  marker="<!-- ci-wall-clock ${HEAD_SHA} -->"
  json=$(comments_json) || return 0
  while IFS= read -r old; do
    [ -n "$old" ] || continue
    [ "$old" = "$keep" ] && continue
    gh api --method DELETE \
      "repos/${GITHUB_REPOSITORY}/issues/comments/${old}" >/dev/null || true
  done < <(printf '%s' "$json" | jq -r --arg marker "$marker" --arg keep "$keep" '
    .[] | select((.body // "") | contains($marker)) | select(.id != ($keep | tonumber)) | .id
  ')
}

our_row_present() {
  local body=$1
  printf '%s\n' "$body" | grep -F "<!-- ci-row:${WORKFLOW_LABEL}|${OUR_START}|${OUR_FINISH}|${OUR_RESULT} -->" >/dev/null
}

delete_extra_markers() {
  local json old
  json=$(comments_json) || return 0
  while IFS= read -r old; do
    [ -n "$old" ] || continue
    gh api --method DELETE \
      "repos/${GITHUB_REPOSITORY}/issues/comments/${old}" >/dev/null || true
  done < <(printf '%s' "$json" | jq -r '
    [ .[]
      | select((.body // "") | contains("<!-- ci-wall-clock "))
      | {id, sha: ((.body // "") | capture("<!-- ci-wall-clock (?<sha>[0-9a-f]+) -->").sha)}
    ]
    | group_by(.sha)
    | .[]
    | sort_by(.id)
    | .[0:-1][]
    | .id
  ')
}

delete_wallclock_lines() {
  local json old
  json=$(comments_json) || return 0
  while IFS= read -r old; do
    [ -n "$old" ] || continue
    gh api --method DELETE \
      "repos/${GITHUB_REPOSITORY}/issues/comments/${old}" >/dev/null || true
  done < <(printf '%s' "$json" | jq -r '
    .[] | select((.body // "") | startswith("Azure wall clock for ")) | .id
  ')
}

# GitHub sometimes stores a trailing newline that command substitution drops.
strip_tail() {
  local s=$1
  while true; do
    case "$s" in
      *$'\n') s=${s%$'\n'} ;;
      *$'\r') s=${s%$'\r'} ;;
      *) break ;;
    esac
  done
  printf '%s' "$s"
}

same_body() {
  [ "$(strip_tail "$1")" = "$(strip_tail "$2")" ]
}

update_comment() {
  local attempt id body got
  OUR_START=$START_ISO
  OUR_FINISH=$FINISH_ISO
  OUR_RESULT=${WORKFLOW_RESULT:-success}
  if [ -n "${WHEELS_URL:-}" ]; then
    WHEELS_LINK=$WHEELS_URL
  fi
  if [ "${DRY_RUN:-}" = 1 ]; then
    reset_rows
    if [ -n "${WHEELS_URL:-}" ]; then
      WHEELS_LINK=$WHEELS_URL
    fi
    set_row "$WORKFLOW_LABEL" "$OUR_START" "$OUR_FINISH" "$OUR_RESULT"
    ensure_azure
    render_body
    return 0
  fi
  for attempt in 1 2 3 4 5; do
    reset_rows
    if ! load_existing; then
      sleep "$attempt"
      continue
    fi
    id=$COMMENT_ID
    if [ -n "${WHEELS_URL:-}" ]; then
      WHEELS_LINK=$WHEELS_URL
    fi
    set_row "$WORKFLOW_LABEL" "$OUR_START" "$OUR_FINISH" "$OUR_RESULT"
    ensure_azure
    body=$(render_body)
    printf '%s\n' "$body"
    id=$(write_comment "$id" "$body") || id=""
    if [ -z "$id" ] || [ "$id" = "null" ]; then
      sleep "$attempt"
      continue
    fi
    sleep 1
    got=$(read_comment_body "$id") || got=""
    if same_body "$got" "$body" && our_row_present "$got"; then
      delete_extra_markers
      delete_wallclock_lines
      return 0
    fi
    sleep "$attempt"
  done
  echo "Could not update the wall-clock comment." >&2
  return 1
}

fetch_run_start() {
  local json start
  json=$(gh api "repos/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}") || return 1
  start=$(printf '%s' "$json" | jq -r '.created_at // .run_started_at // empty')
  [ -n "$start" ] || return 1
  printf '%s\n' "$start"
}

self_test() {
  local fail=0 got body line start finish
  CHECK_FULL_LABEL=false
  LABEL_KNOWN=false
  check_elapsed() {
    got=$(elapsed_text "$1" "$2")
    if [ "$got" = "$3" ]; then
      printf 'ok elapsed %s\n' "$3"
    else
      printf 'FAIL elapsed %s -> %s, want %s\n' "$1" "$got" "$3" >&2
      fail=1
    fi
  }
  check_elapsed "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z" "35 min"
  check_elapsed "2026-12-30T20:20:15.64912Z" "2026-12-30T21:02:16.4011492Z" "42 min"
  check_elapsed "2026-12-30T20:20:09Z" "2026-12-30T21:02:16Z" "42 min"
  check_elapsed "2026-12-30T20:20:00Z" "2026-12-30T20:20:29Z" "<1 min"
  check_elapsed "2026-12-30T20:20:00Z" "2026-12-30T20:20:30Z" "1 min"
  check_elapsed "2026-12-30T20:20:00Z" "2026-12-30T20:21:30Z" "2 min"

  if same_body $'hello\r\n\r\n' "hello" && ! same_body "hello" "hello!"; then
    printf 'ok trailing newlines do not change the comment\n'
  else
    printf 'FAIL comment comparison\n' >&2
    fail=1
  fi

  HEAD_SHA="036a35432847c4f043ace16e1fe52b492bfde0b4"
  reset_rows
  set_row "NEURON CI" "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z"
  set_row "Wheels" "2026-12-30T20:20:11Z" "2026-12-30T20:43:36Z"
  body=$(render_body)
  reset_rows
  parse_rows "$body"
  set_row "Wheels" "2026-12-30T20:21:00Z" "2026-12-30T20:50:00Z"
  if [ "${STARTS[NEURON CI]:-}" = "2026-12-30T20:20:09Z" ] \
    && [ "${FINISHES[NEURON CI]:-}" = "2026-12-30T20:54:50Z" ] \
    && [ "${STARTS[Wheels]:-}" = "2026-12-30T20:21:00Z" ]; then
    printf 'ok merge keeps the first row\n'
  else
    printf 'FAIL merge dropped or changed the first row\n' >&2
    fail=1
  fi

  CHECK_FULL_LABEL=false
  LABEL_KNOWN=false
  reset_rows
  set_row "NEURON CI" "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z"
  set_row "Wheels" "2026-12-30T20:20:11Z" "2026-12-30T20:43:36Z"
  set_row "Azure" "2026-12-30T20:20:15.64912Z" "2026-12-30T21:02:16.4011492Z" success
  body=$(render_body)
  if printf '%s\n' "$body" | grep -F "Fast CI passed for \`${HEAD_SHA}\`." >/dev/null \
    && printf '%s\n' "$body" | grep -F "Ubuntu CI, the wheels, and Azure passed. Final CI and Code Coverage are not reported yet, so this pull request cannot merge." >/dev/null \
    && printf '%s\n' "$body" | grep -F "Next: add the Check full CI label when you want the slow jobs." >/dev/null \
    && printf '%s\n' "$body" | grep -F "| NEURON CI | passed | 35 min |" >/dev/null \
    && printf '%s\n' "$body" | grep -F "<!-- ci-wall-clock ${HEAD_SHA} -->" >/dev/null; then
    printf 'ok a passing fast set says what to do next\n'
  else
    printf 'FAIL fast-pass body:\n%s\n' "$body" >&2
    fail=1
  fi

  LABEL_KNOWN=false
  reset_rows
  set_row "NEURON CI" "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z"
  set_row "Azure" "2026-12-30T20:20:05Z" running running
  body=$(render_body)
  if printf '%s\n' "$body" | grep -F "| Azure | running | |" >/dev/null \
    && printf '%s\n' "$body" | grep -F "Next: wait for the jobs still running." >/dev/null; then
    printf 'ok a running Azure row stays unfinished\n'
  else
    printf 'FAIL running Azure body:\n%s\n' "$body" >&2
    fail=1
  fi

  PR_NUMBER=4043
  HEAD_SHA="036a35432847c4f043ace16e1fe52b492bfde0b4"
  if line=$(azure_lookup); then
    IFS='|' read -r _id start finish result _project <<<"$line"
    if [ "$result" = failure ] && [ "$(elapsed_text "$start" "$finish")" = "42 min" ]; then
      printf 'ok Azure 4043 at %s is 42 min\n' "$HEAD_SHA"
    else
      printf 'FAIL Azure lookup: %s\n' "$line" >&2
      fail=1
    fi
  else
    printf 'FAIL Azure lookup request failed\n' >&2
    fail=1
  fi

  HEAD_SHA="2c39f437cd733c7ce5d310a97f045b1d9c86d2c2"
  if line=$(azure_lookup); then
    IFS='|' read -r _id start finish result _project <<<"$line"
    if [ "$result" = success-retry ] && [ "$(elapsed_text "$start" "$finish")" = "32 min" ]; then
      printf 'ok Azure retry at %s is 32 min\n' "$HEAD_SHA"
    else
      printf 'FAIL Azure retry lookup: %s\n' "$line" >&2
      fail=1
    fi
  else
    printf 'FAIL Azure retry lookup request failed\n' >&2
    fail=1
  fi

  return "$fail"
}

refresh() {
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${PR_NUMBER:?PR_NUMBER is required}"
  : "${HEAD_SHA:?HEAD_SHA is required}"
  if ! load_existing; then
    echo "Could not read the pull request comments." >&2
    return 1
  fi
  if [ -n "${WHEELS_URL:-}" ]; then
    WHEELS_LINK=$WHEELS_URL
  fi
  ensure_azure
  body=$(render_body)
  if [ "${DRY_RUN:-}" = 1 ]; then
    printf '%s\n' "$body"
    return 0
  fi
  id=$(write_comment "$COMMENT_ID" "$body") || return 1
  delete_extra_markers
  delete_wallclock_lines
}

main() {
  case "${1:-}" in
    --self-test)
      self_test
      return
      ;;
    --refresh)
      refresh
      return
      ;;
  esac
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${PR_NUMBER:?PR_NUMBER is required}"
  : "${HEAD_SHA:?HEAD_SHA is required}"
  : "${WORKFLOW_LABEL:?WORKFLOW_LABEL is required}"
  if [ -z "${START_ISO:-}" ]; then
    : "${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
    START_ISO=$(fetch_run_start) || {
      echo "Could not read the workflow run start." >&2
      return 1
    }
  fi
  if [ -z "${FINISH_ISO:-}" ]; then
    FINISH_ISO=$(date -u +'%Y-%m-%dT%H:%M:%SZ')
  fi
  update_comment
}

main "$@"
