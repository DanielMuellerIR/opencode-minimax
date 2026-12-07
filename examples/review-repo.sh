#!/usr/bin/env bash
# Read-only code review: the agent runs against a throwaway git worktree instead of your
# checkout. How strong that boundary is depends on the platform:
#   - macOS: the run is additionally confined with --sandbox, so the operating system
#     refuses every write outside the worktree. That matters here, because the worktree
#     shares its git directory with the original repository.
#   - other systems: the worktree keeps the review off your working tree, but nothing stops
#     a misdirected agent from writing to absolute paths outside it. Wrap the call in an
#     approved bubblewrap/firejail setup if you need that guarantee enforced.
# The worktree contains committed HEAD only. Commit the state you want reviewed first.
# Under macOS seatbelt, the shared Git directory stays read-only as part of the safety
# boundary, so Git operations that write metadata fail; the review task itself is read-only.
#
# Usage:  examples/review-repo.sh /path/to/your/repo
# Requires: opencode on PATH; a MiniMax API key via $MINIMAX_API_KEY or the macOS Keychain
# (store it with: security add-generic-password -a "$USER" -s minimax-api-key -U -w).
set -euo pipefail

repo="${1:?usage: review-repo.sh /path/to/your/repo}"
here="$(cd "$(dirname "$0")" && pwd)"
source "$here/_example-lib.sh"
task="Review this repository for real bugs. For each finding give file:line and a concrete fix. Do not change any files."

if [ -n "$(git -C "$repo" status --porcelain)" ]; then
  echo "ERROR: the source repository has uncommitted changes; commit them first" >&2
  exit 2
fi
scratch="$(mktemp -d)"
wt="$scratch/wt"
work="$wt"
registered=0
cleanup_worktree() {
  local status=$?
  trap - EXIT
  if [ "$registered" -eq 1 ] || [ -e "$wt/.git" ] ||
     git -C "$repo" worktree list --porcelain | grep -Fxq "worktree $wt"; then
    if ! git -C "$repo" worktree remove --force "$wt"; then
      printf 'ERROR: could not remove review worktree: %s\n' "$wt" >&2
      if [ "$status" -eq 0 ]; then status=1; fi
      exit "$status"
    fi
  fi
  if ! rmdir "$scratch"; then
    printf 'ERROR: could not remove review work directory: %s\n' "$scratch" >&2
    if [ "$status" -eq 0 ]; then status=1; fi
  fi
  exit "$status"
}
# Install before worktree add, so partial registration is covered as well.
trap cleanup_worktree EXIT
git -C "$repo" worktree add -f "$wt" HEAD >/dev/null
registered=1
trusted_git_dir="$(git -C "$repo" rev-parse --absolute-git-dir)"
base_commit="$(git -C "$repo" rev-parse HEAD)"

# codereview-ok: The shared Git directory remains read-only intentionally; this task only
# reads files and reports findings, while the worktree is discarded afterward (2026-08-20).
run_agent_supervised --dir "$wt" "$task"
