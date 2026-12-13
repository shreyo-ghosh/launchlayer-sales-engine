#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# Create a fresh disposable kind cluster. Never use the current kubectl context.
cluster="ll-r12-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
work=$(mktemp -d)
cleanup(){ kind delete cluster --name "$cluster" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT
kind create cluster --name "$cluster" --kubeconfig "$work/kubeconfig" --wait 120s
k(){ kubectl --kubeconfig "$work/kubeconfig" --context "kind-$cluster" "$@"; }
k apply -f pod.yaml
found=false
for i in {1..90}; do
  status=$(k get pod launchlayer-crash-lab -o jsonpath='{.status.containerStatuses[0].state.waiting.reason}' 2>/dev/null || true)
  if [[ "$status" == CrashLoopBackOff ]]; then found=true; break; fi
  sleep 2
done
test "$found" = true
k logs launchlayer-crash-lab --previous | grep -F missing-demo-config
test "$(k get pod launchlayer-crash-lab -o jsonpath='{.status.containerStatuses[0].lastState.terminated.exitCode}')" = 42
k delete pod launchlayer-crash-lab --wait=true --timeout=60s
k apply -f fixed.yaml
k wait --for=condition=Ready pod/launchlayer-crash-lab --timeout=120s
k logs launchlayer-crash-lab | grep -F demo-config-loaded
echo "OBSERVED: CrashLoopBackOff, previous log, exit 42, corrected pod Ready."
