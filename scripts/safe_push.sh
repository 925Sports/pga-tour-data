#!/usr/bin/env bash
# Conflict-aware push to main for data-update workflows.
#
# Usage: bash scripts/safe_push.sh <owned-path> [<owned-path> ...]
#
# The workflow must already have committed its changes locally. This script:
#   1. fetches origin/main and rebases this run's commit(s) on top;
#   2. if the rebase conflicts ONLY in files this workflow generates (the
#      owned paths), keeps this run's freshly generated version and continues;
#   3. if anything else conflicts, aborts and fails loudly (never "|| true");
#   4. pushes, retrying up to 5 times if another workflow pushes in between.
#
# Modelled on 925Sports/pga-best-ball .github/workflows/refresh.yml.
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "usage: $0 <owned-path> [<owned-path> ...]" >&2
  exit 2
fi
OWNED=("$@")

is_owned() {
  local f="$1" o
  for o in "${OWNED[@]}"; do
    o="${o%/}"
    if [[ "$f" == "$o" || "$f" == "$o"/* ]]; then
      return 0
    fi
    # Glob support, e.g. "data/cheat_sheet*.csv"
    # shellcheck disable=SC2053
    if [[ "$f" == $o ]]; then
      return 0
    fi
  done
  return 1
}

rebase_in_progress() {
  local d
  d="$(git rev-parse --git-dir)"
  [ -d "$d/rebase-merge" ] || [ -d "$d/rebase-apply" ]
}

resolve_rebase_conflicts() {
  local rounds=0
  while rebase_in_progress; do
    rounds=$((rounds + 1))
    if [ "$rounds" -gt 20 ]; then
      echo "Too many rebase conflict rounds; aborting."
      git rebase --abort || true
      return 1
    fi
    local conflicts
    conflicts="$(git diff --name-only --diff-filter=U)"
    if [ -z "$conflicts" ]; then
      echo "Rebase stopped without conflicts; aborting."
      git rebase --abort || true
      return 1
    fi
    echo "Rebase conflicts in:"
    echo "$conflicts" | sed 's/^/  - /'
    local f
    while IFS= read -r f; do
      [ -z "$f" ] && continue
      if ! is_owned "$f"; then
        echo "Unexpected conflict outside this workflow's generated files: $f"
        echo "Stopping without pushing."
        git rebase --abort || true
        return 1
      fi
      # During a rebase, stage 3 (--theirs) is the commit being replayed:
      # this run's freshly generated file.
      if git show ":3:$f" >/dev/null 2>&1; then
        echo "Keeping this run's version of $f"
        git checkout --theirs -- "$f"
        git add -- "$f"
      else
        echo "This run deleted $f; keeping the deletion"
        git rm -q --cached -- "$f" || true
        rm -f -- "$f"
      fi
    done <<< "$conflicts"
    GIT_EDITOR=true git rebase --continue || true
  done
  # Make sure we are not left mid-rebase
  if rebase_in_progress; then
    git rebase --abort || true
    return 1
  fi
  return 0
}

for attempt in 1 2 3 4 5; do
  git fetch origin main
  if ! git rebase origin/main; then
    if ! resolve_rebase_conflicts; then
      exit 1
    fi
  fi
  if git diff --quiet origin/main HEAD; then
    echo "origin/main already has this run's changes; nothing to push"
    exit 0
  fi
  if git push origin HEAD:main; then
    echo "Pushed to main (attempt $attempt)"
    exit 0
  fi
  echo "Push rejected on attempt $attempt; retrying"
  sleep $((attempt * 3))
done

echo "Could not push to main after 5 attempts"
exit 1
