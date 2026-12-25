#!/bin/sh
set -eu
# A local operator creates one detached checkout per agent.
test "$#" -eq 2 || { echo "usage: agent-worktree.sh REPO NEW_DIRECTORY" >&2; exit 2; }
case "$2" in /*) ;; *) echo "Use an absolute destination" >&2; exit 2;; esac
git -C "$1" worktree add --detach "$2" HEAD
exec local-terminal-mcp --compact --root "$2"
