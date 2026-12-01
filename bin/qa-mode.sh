#!/usr/bin/env bash
# Harness adapter script, moved to adapters/claude-code/bin/qa-mode.sh. The specs call it by this path.
exec "$(dirname "$0")/../adapters/claude-code/bin/qa-mode.sh" "$@"
