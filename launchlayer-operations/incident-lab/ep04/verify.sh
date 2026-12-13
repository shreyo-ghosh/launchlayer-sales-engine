#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
printf 'feature_enabled=false\n' >"$work/config"
set +e
bash check.sh "$work/config" >"$work/out" 2>&1
rc=$?
set -e
test "$rc" = 2
grep -F 'validation failed' "$work/out"
printf 'feature_enabled=true\n' >"$work/config"
bash check.sh "$work/config" | grep -F 'validation passed'
echo "OBSERVED: failing validation reproduced, corrected input passes."
