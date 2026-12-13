#!/usr/bin/env bash
set -euo pipefail
# Reproducible miniature CI stage; exact input path supplied by caller.
test "$#" -eq 1
grep -Fx 'feature_enabled=true' "$1" >/dev/null || { echo "validation failed: feature_enabled must be true" >&2; exit 2; }
echo "validation passed"
