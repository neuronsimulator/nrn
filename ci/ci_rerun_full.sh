#!/bin/bash
# Re-run the latest real pull_request run of each full-CI workflow for a SHA.
#
# Usage: ci_rerun_full.sh HEAD_SHA
#        ci_rerun_full.sh --self-test
#
# Approval adds Check full CI with the workflow token. That token does not
# start workflows on the labeled event, so the runs that already exist for
# this commit are re-run. A re-run keeps its original event and reads the
# label from the pull request when it plans.
#
# A label other than Check full CI starts an extra run. Its plan step is
# named other-label. That run is left alone. A run whose plan step is named
# plan-build is the push run. A run that has neither step yet is still
# starting; it is used only when no plan-build run exists.

set -euo pipefail

workflows() {
  printf '%s\n' \
    "NEURON CI" \
    "NEURON Code Coverage" \
    "Windows Installer" \
    "Build NEURON Python wheels for CI"
}

step_names() {
  local run_id=$1
  gh api --paginate "repos/${REPO}/actions/runs/${run_id}/jobs?per_page=100" \
    --jq '.jobs[]?.steps[]?.name'
}

run_ids() {
  local workflow=$1
  gh run list --repo "$REPO" --commit "$HEAD_SHA" --workflow "$workflow" \
    --event pull_request --limit 30 --json databaseId,createdAt \
    --jq 'sort_by(.createdAt) | reverse | .[].databaseId'
}

choose_run() {
  local workflow=$1 id names fallback=""
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    names=$(step_names "$id")
    if printf '%s\n' "$names" | grep -Fxq 'other-label'; then
      echo "skip other-label run ${id} for ${workflow}" >&2
      continue
    fi
    if printf '%s\n' "$names" | grep -Fxq 'plan-build'; then
      printf '%s' "$id"
      return 0
    fi
    if [ -z "$fallback" ]; then
      fallback=$id
    fi
  done < <(run_ids "$workflow")
  if [ -n "$fallback" ]; then
    printf '%s' "$fallback"
    return 0
  fi
  return 1
}

run_status() {
  gh run view "$1" --repo "$REPO" --json status --jq .status
}

wait_until_settled() {
  local id=$1 i status
  for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
    status=$(run_status "$id")
    case "$status" in
      queued | in_progress | waiting | pending | requested | action_required)
        sleep 5
        ;;
      *)
        return 0
        ;;
    esac
  done
  echo "Run ${id} is still ${status}." >&2
  return 1
}

rerun_one() {
  local id=$1 status
  status=$(run_status "$id")
  case "$status" in
    completed) ;;
    *)
      gh run cancel "$id" --repo "$REPO" || true
      wait_until_settled "$id"
      ;;
  esac
  gh run rerun "$id" --repo "$REPO"
}

rerun_workflows() {
  local workflow id
  REPO=${GITHUB_REPOSITORY:?}
  while IFS= read -r workflow; do
    [ -n "$workflow" ] || continue
    if ! id=$(choose_run "$workflow"); then
      echo "No pull request run to re-run for ${workflow}."
      continue
    fi
    echo "Re-run ${id} for ${workflow}."
    rerun_one "$id"
  done < <(workflows)
}

self_test() {
  local root log fake
  root=$(mktemp -d)
  log="${root}/log"
  fake="${root}/gh"
  cat > "$fake" << 'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "${GH_LOG:?}"
case "$1 $2" in
  "run list")
    wf=""
    prev=""
    for a in "$@"; do
      if [ "$prev" = "--workflow" ]; then
        wf=$a
      fi
      prev=$a
    done
    case "$wf" in
      "NEURON CI") printf '%s\n' 22 11 ;;
      "NEURON Code Coverage") printf '%s\n' 33 ;;
      "Windows Installer") printf '%s\n' 44 ;;
      *) ;;
    esac
    ;;
  "api --paginate")
    case "$*" in
      *runs/22/jobs*) printf '%s\n' other-label ;;
      *runs/11/jobs*) printf '%s\n' plan-build ci ;;
      *runs/33/jobs*) printf '%s\n' plan-build ;;
      *runs/44/jobs*) printf '%s\n' checkout ;;
      *) ;;
    esac
    ;;
  "run view")
    case "$3" in
      33)
        if grep -F 'run cancel 33' "${GH_LOG}" >/dev/null; then
          printf '%s\n' completed
        else
          printf '%s\n' in_progress
        fi
        ;;
      *) printf '%s\n' completed ;;
    esac
    ;;
  "run cancel"|"run rerun") ;;
  *)
    echo "unexpected gh: $*" >&2
    exit 1
    ;;
esac
EOF
  chmod +x "$fake"
  GH_LOG=$log PATH="${root}:${PATH}" GITHUB_REPOSITORY=neuronsimulator/nrn \
    bash "$0" abcdef >>"$log" 2>&1
  grep -F 'skip other-label run 22 for NEURON CI' "$log" >/dev/null
  grep -F 'Re-run 11 for NEURON CI.' "$log" >/dev/null
  grep -F 'run rerun 11' "$log" >/dev/null
  grep -F 'run cancel 33' "$log" >/dev/null
  grep -F 'run rerun 33' "$log" >/dev/null
  grep -F 'Re-run 44 for Windows Installer.' "$log" >/dev/null
  grep -F 'No pull request run to re-run for Build NEURON Python wheels for CI.' "$log" >/dev/null
  if grep -F 'run rerun 22' "$log" >/dev/null; then
    echo "FAIL re-ran the other-label run" >&2
    exit 1
  fi
  rm -rf "$root"
  echo "ok"
}

if [ "${1:-}" = "--self-test" ]; then
  self_test
  exit 0
fi

HEAD_SHA=${1:?HEAD_SHA}
rerun_workflows
