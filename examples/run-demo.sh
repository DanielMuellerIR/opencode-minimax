#!/usr/bin/env bash
# Demo: review the agent's fix and choose whether to run its test.
#
# It copies the tiny demo project to a throwaway directory (your repo stays untouched),
# runs the agent confined to that directory, and shows the before/after.
#
# Requires: opencode and git on PATH, and a MiniMax API key. Set $MINIMAX_API_KEY, or (macOS) store it
# once in the Keychain and the tool finds it automatically:
#   security add-generic-password -a "$USER" -s minimax-api-key -U -w
set -euo pipefail

here="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
source "$here/_example-lib.sh"
python="$(command -v python3)"
git_bin="$(command -v git)"
demo_root="$(mktemp -d "${TMPDIR:-/tmp}/opencode-minimax-demo.XXXXXX")"
repo="$demo_root/repo"
work="$demo_root/demo"
trap 'printf "\nDemo directory: %s  (delete when you are done)\n" "$demo_root"' EXIT

demo_git() {
  env -i PATH="/usr/bin:/bin" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
    "$git_bin" -c core.hooksPath=/dev/null -C "$repo" "$@"
}

mkdir "$repo"
cp "$here/demo-project/"*.py "$repo/"
demo_git init --template= -q
demo_git add -- calc.py test_calc.py
demo_git -c user.name=opencode-minimax-demo -c user.email=demo@example.invalid commit -qm demo
demo_git worktree add -q --detach "$work" HEAD
trusted_git_dir="$(demo_git rev-parse --absolute-git-dir)"
base_commit="$(demo_git rev-parse HEAD)"

echo "== before: the test fails =="
( cd "$work" && env -i PATH="/usr/bin:/bin" HOME="$demo_root" TMPDIR="$demo_root" \
    "$python" -E -s -S -B test_calc.py </dev/null ) || true
echo

echo "== delegating the fix to MiniMax =="
task="Fix average() in calc.py: return 0.0 on empty input instead of raising. Keep it minimal; do not touch test_calc.py."
run_agent_supervised --dir "$work" --edit-only "$task" </dev/null
echo

echo "== the change the agent made =="
"$python" -I -S -B "$here/_show-worktree-changes.py" \
  --git-dir "$trusted_git_dir" --work-tree "$work" --base "$base_commit" --demo-snapshot "$demo_root/reviewed" </dev/null
echo

if [ -t 0 ] && [ -t 1 ]; then
  printf "After reviewing the change above, run its test in the sandbox? [y/N] "
  if IFS= read -r answer; then
    case "$answer" in
      y|Y|yes|YES)
        echo "== after: the protected test =="
        "$python" -I -S -B "$here/_run-demo-test.py" "$demo_root/reviewed" </dev/null
        exit
        ;;
    esac
  fi
fi
echo "The generated code was left for review."
