#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
pid=""
cleanup(){ if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi; rm -rf "$work"; }
trap cleanup EXIT
# Choose free loopback ports for CI; do not stop unrelated listeners.
read -r expected actual < <(python3 - <<'PY'
import socket
with socket.socket() as a, socket.socket() as b:
    a.bind(("127.0.0.1",0)); b.bind(("127.0.0.1",0))
    print(a.getsockname()[1],b.getsockname()[1])
PY
)
LAB_PORT="$actual" python3 -u app.py >"$work/app.log" 2>&1 & pid=$!
for i in {1..20}; do grep -q "Listening on $actual" "$work/app.log" && break; sleep .1; done
kill -0 "$pid"
grep -F "Listening on $actual" "$work/app.log"
if curl --fail --silent --max-time 2 "http://127.0.0.1:$expected/"; then echo "Unexpected response on wrong port"; exit 1; fi
test "$(curl --silent --fail --max-time 2 "http://127.0.0.1:$actual/")" = "listener healthy"
echo "OBSERVED: process alive, wrong port fails, actual listener responds."
