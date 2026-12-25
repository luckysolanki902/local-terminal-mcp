#!/bin/sh
set -eu
# Run with an explicit, dedicated checkout containing no secrets.
test "$#" -eq 1 && test -d "$1" || { echo "usage: isolated.sh PROJECT" >&2; exit 2; }
project=$(cd "$1" && pwd -P)
test "$project" != / && test "$project" != "$HOME" || exit 2
exec docker run --rm -i --init --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --pids-limit 64 --memory 512m --cpus 1 \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --mount "type=bind,src=$project,dst=/workspace,readonly" \
  "${CMDJET_IMAGE:-ghcr.io/luckysolanki902/cmdjet:2.1.0}"
