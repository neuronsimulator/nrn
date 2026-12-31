#!/bin/bash
# Keep one pull-request comment with the wall clock of the long CI workflows.
#
# NEURON CI, wheels, coverage, and the Windows installer each call this when
# their build actually finished (success or failure). The comment is edited
# in place. The span is the earliest start through the latest finish among
# the rows that have finished.
#
# Azure often finishes last, so no GitHub job is left to edit the table.
# Azure posts its own one-line comment. When a GitHub workflow finishes
# later, this script copies Azure's times from the public build record,
# matched on pr.sourceSha. queueTime is the start.
#
# Formatting and YAML are omitted. They are too short to move the span.
# A skipped build does not call this script.
#
# Usage:
#   WORKFLOW_LABEL, PR_NUMBER, HEAD_SHA, GITHUB_REPOSITORY, and GH_TOKEN
#   are required. GITHUB_RUN_ID supplies the start (created_at). DRY_RUN=1
#   prints the comment and does not post. START_ISO and FINISH_ISO override
#   the run lookup, which is how the local test avoids the Actions API.
#   ci_duration_comment.sh --self-test checks the arithmetic and the
#   Azure record for pull request 4043.
#
# The Azure one-liner in azure-pipelines.yml uses the same minute rounding.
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
AZURE_LOOKED=false
AZURE_LINE=""
COMMENT_ID=""

reset_rows() {
  STARTS=()
  FINISHES=()
  declare -gA STARTS=()
  declare -gA FINISHES=()
}

set_row() {
  STARTS["$1"]=$2
  FINISHES["$1"]=$3
}

to_epoch() {
  date -u -d "$1" +%s
}

# Nearest minute, so a finish of 20:54:50 is shown as 20:55. Elapsed stays
# on the exact timestamps; this only affects the clock columns.
disp_minute() {
  date -u -d "$1 + 30 seconds" +'%Y-%m-%d %H:%M'
}

disp_clock() {
  date -u -d "$1 + 30 seconds" +'%H:%M'
}

disp_day() {
  date -u -d "$1 + 30 seconds" +'%Y-%m-%d'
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
  local line label start finish rest
  while IFS= read -r line; do
    line=${line%$'\r'}
    case "$line" in
      '<!-- ci-row:'*)
        line=${line#<!-- ci-row:}
        line=${line% -->}
        label=${line%%|*}
        rest=${line#*|}
        start=${rest%%|*}
        finish=${rest#*|}
        if [ -n "$label" ] && [ -n "$start" ] && [ -n "$finish" ]; then
          set_row "$label" "$start" "$finish"
        fi
        ;;
    esac
  done <<<"$1"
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

# Finished rows only. A running Azure build has no finish yet, so it must
# not stretch the span.
footer_line() {
  local label start finish earliest latest es ef azure_running=false
  local elapsed ds df
  earliest=""
  latest=""
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    start=${STARTS[$label]}
    finish=${FINISHES[$label]}
    if [ "$finish" = "running" ]; then
      azure_running=true
      continue
    fi
    es=$(to_epoch "$start")
    ef=$(to_epoch "$finish")
    if [ -z "$earliest" ] || [ "$es" -lt "$(to_epoch "$earliest")" ]; then
      earliest=$start
    fi
    if [ -z "$latest" ] || [ "$ef" -gt "$(to_epoch "$latest")" ]; then
      latest=$finish
    fi
  done < <(row_labels)
  if [ -z "$earliest" ]; then
    if [ "$azure_running" = true ]; then
      printf '%s\n' "Azure is still running, so the span is not known yet."
    fi
    return 0
  fi
  elapsed=$(elapsed_text "$earliest" "$latest")
  ds=$(disp_minute "$earliest")
  if [ "$(disp_day "$earliest")" = "$(disp_day "$latest")" ]; then
    df=$(disp_clock "$latest")
  else
    df=$(disp_minute "$latest")
  fi
  if [ "$azure_running" = true ]; then
    printf '%s\n' "Start to finish: ${elapsed}, ${ds} to ${df} UTC. Azure is still running, so this span does not include it yet."
  else
    printf '%s\n' "Start to finish: ${elapsed}, ${ds} to ${df} UTC."
  fi
}

render_body() {
  local label start finish disp_s disp_f elapsed
  printf '%s\n' "CI wall clock for \`${HEAD_SHA}\`"
  printf '\n'
  printf '%s\n' "Each line is one workflow, from the time it started to the time it finished. The span is the earliest start through the latest finish."
  printf '\n'
  printf '%s\n' "| Workflow | Start (UTC) | Finish (UTC) | Elapsed |"
  printf '%s\n' "| --- | --- | --- | --- |"
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    start=${STARTS[$label]}
    finish=${FINISHES[$label]}
    disp_s=$(disp_minute "$start")
    if [ "$finish" = "running" ]; then
      printf '| %s | %s | still running | |\n' "$label" "$disp_s"
    else
      disp_f=$(disp_minute "$finish")
      elapsed=$(elapsed_text "$start" "$finish")
      printf '| %s | %s | %s | %s |\n' "$label" "$disp_s" "$disp_f" "$elapsed"
    fi
  done < <(row_labels)
  printf '\n'
  footer_line
  printf '\n'
  printf '<!-- ci-wall-clock %s -->\n' "$HEAD_SHA"
  while IFS= read -r label; do
    [ -n "$label" ] || continue
    printf '<!-- ci-row:%s|%s|%s -->\n' "$label" "${STARTS[$label]}" "${FINISHES[$label]}"
  done < <(row_labels)
}

# Newest build for this pull-request head on refs/pull/N/merge.
# Prints "completed START FINISH", "running START", or "none".
azure_lookup() {
  local url json line
  url="https://dev.azure.com/neuronsimulator/nrn/_apis/build/builds?api-version=7.1&branchName=refs/pull/${PR_NUMBER}/merge&%24top=50&queryOrder=queueTimeDescending"
  json=$(curl -fsS --max-time 30 "$url") || return 1
  line=$(printf '%s' "$json" | jq -r --arg sha "$HEAD_SHA" '
    [.value[]? | select(.triggerInfo["pr.sourceSha"] == $sha)]
    | if length == 0 then "none"
      else .[0]
        | if .status == "completed" and (.finishTime != null) then
            "completed \(.queueTime) \(.finishTime)"
          else
            "running \(.queueTime)"
          end
      end
  ') || return 1
  [ -n "$line" ] || return 1
  printf '%s\n' "$line"
}

apply_azure_line() {
  local kind rest start finish
  [ -n "$AZURE_LINE" ] || return 0
  kind=${AZURE_LINE%% *}
  rest=${AZURE_LINE#* }
  case "$kind" in
    completed)
      start=${rest%% *}
      finish=${rest#* }
      set_row "Azure" "$start" "$finish"
      ;;
    running)
      set_row "Azure" "$rest" "running"
      ;;
  esac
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
  printf '%s\n' "$body" | grep -F "<!-- ci-row:${WORKFLOW_LABEL}|${OUR_START}|${OUR_FINISH} -->" >/dev/null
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
  if [ "${DRY_RUN:-}" = 1 ]; then
    reset_rows
    set_row "$WORKFLOW_LABEL" "$OUR_START" "$OUR_FINISH"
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
    set_row "$WORKFLOW_LABEL" "$OUR_START" "$OUR_FINISH"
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
      delete_older "$id"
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

  reset_rows
  set_row "NEURON CI" "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z"
  set_row "Wheels" "2026-12-30T20:20:11Z" "2026-12-30T20:43:36Z"
  set_row "Azure" "2026-12-30T20:20:15.64912Z" "2026-12-30T21:02:16.4011492Z"
  body=$(render_body)
  if printf '%s\n' "$body" | grep -F "Start to finish: 42 min, 2026-12-30 20:20 to 21:02 UTC." >/dev/null \
    && printf '%s\n' "$body" | grep -F "| NEURON CI | 2026-12-30 20:20 | 2026-12-30 20:55 | 35 min |" >/dev/null \
    && printf '%s\n' "$body" | grep -F "<!-- ci-wall-clock ${HEAD_SHA} -->" >/dev/null; then
    printf 'ok span uses earliest start and latest finish\n'
  else
    printf 'FAIL span body:\n%s\n' "$body" >&2
    fail=1
  fi

  reset_rows
  set_row "NEURON CI" "2026-12-30T20:20:09Z" "2026-12-30T20:54:50Z"
  set_row "Azure" "2026-12-30T20:20:05Z" "running"
  body=$(render_body)
  if printf '%s\n' "$body" | grep -F "Start to finish: 35 min, 2026-12-30 20:20 to 20:55 UTC. Azure is still running, so this span does not include it yet." >/dev/null \
    && printf '%s\n' "$body" | grep -F "| Azure | 2026-12-30 20:20 | still running | |" >/dev/null; then
    printf 'ok a running Azure row stays out of the span\n'
  else
    printf 'FAIL running Azure body:\n%s\n' "$body" >&2
    fail=1
  fi

  PR_NUMBER=4043
  HEAD_SHA="036a35432847c4f043ace16e1fe52b492bfde0b4"
  if line=$(azure_lookup); then
    start=${line#completed }
    start=${start%% *}
    finish=${line##* }
    if [ "${line%% *}" = "completed" ] && [ "$(elapsed_text "$start" "$finish")" = "42 min" ]; then
      printf 'ok Azure 4043 at %s is 42 min\n' "$HEAD_SHA"
    else
      printf 'FAIL Azure lookup: %s\n' "$line" >&2
      fail=1
    fi
  else
    printf 'FAIL Azure lookup request failed\n' >&2
    fail=1
  fi

  return "$fail"
}

main() {
  if [ "${1:-}" = "--self-test" ]; then
    self_test
    return
  fi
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
