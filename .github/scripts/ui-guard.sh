#!/usr/bin/env bash
# UI guard: fail on unsafe DOM sinks or leftover merge-conflict markers.
set -u
UI=code/src/ui
rc=0
if grep -rnE 'innerHTML|outerHTML|insertAdjacentHTML|document\.write' "$UI"; then
  echo "FAIL: forbidden DOM sink found in $UI (use textContent / createElement)"; rc=1
fi
if grep -rnE '^(<<<<<<< |=======$|>>>>>>> )' "$UI" code/src .github ruff.toml 2>/dev/null; then
  echo "FAIL: merge-conflict marker found"; rc=1
fi
[ $rc -eq 0 ] && echo "ui-guard OK"
exit $rc
