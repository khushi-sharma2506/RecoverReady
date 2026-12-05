#!/usr/bin/env bash
# node --check over every UI JS file (ES modules, so copy to .mjs for the check).
set -eu
tmp=$(mktemp -d); n=0
while IFS= read -r -d '' f; do
  cp "$f" "$tmp/chk.mjs"
  node --check "$tmp/chk.mjs" || { echo "FAIL: $f"; exit 1; }
  n=$((n+1))
done < <(find code/src/ui/assets/js -name '*.js' -print0)
echo "js-syntax OK ($n files)"
