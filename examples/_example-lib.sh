#!/usr/bin/env bash
# Shared signal forwarding for examples that need to inspect or clean up after the agent.

run_agent_supervised() {
  _agent_pid=""
  _pending_signal=""

  _forward_agent_signal() {
    _signal="$1"
    _status="$2"
    if [ -z "$_agent_pid" ]; then
      _pending_signal="$_signal"
      _pending_status="$_status"
      return
    fi
    # Complete the child's bounded cleanup before running our EXIT trap.
    trap '' INT TERM HUP
    if [ -n "$_agent_pid" ]; then
      kill -s "$_signal" "$_agent_pid" 2>/dev/null || true
      wait "$_agent_pid" 2>/dev/null || true
    fi
    exit "$_status"
  }

  # Non-interactive Bash background jobs inherit SIGINT ignored.
  trap '_forward_agent_signal TERM 130' INT
  trap '_forward_agent_signal TERM 143' TERM
  trap '_forward_agent_signal HUP 129' HUP
  "$here/_run-agent.sh" "$@" &
  _agent_pid=$!
  if [ -n "$_pending_signal" ]; then
    _forward_agent_signal "$_pending_signal" "$_pending_status"
  fi
  set +e
  wait "$_agent_pid"
  _agent_status=$?
  set -e
  trap - INT TERM HUP
  _agent_pid=""
  return "$_agent_status"
}

show_worktree_changes() {
  python3 "$here/_show-worktree-changes.py" \
    --git-dir "$1" --work-tree "$2" --base "$3"
}
