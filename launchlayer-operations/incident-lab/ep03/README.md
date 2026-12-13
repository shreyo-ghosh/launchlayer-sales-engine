# CrashLoopBackOff diagnosis

Local teaching exercise. Docker, kind and kubectl; bash verify.sh creates a unique disposable local cluster and isolated kubeconfig. Requires image downloads.

## Reproduce
Run bash verify.sh for actual acceptance. For the recording reproduce each command from verify.sh in an isolated local kind cluster. Inspect status and restart reason, kubectl logs --previous and last termination exit code, then delete only the demo pod and apply fixed.yaml. Wait for Ready. Never use a production context. Do not reuse your default kubeconfig.

## Acceptance
Actual CrashLoopBackOff and prior log, exit 42, then corrected pod Ready. No service reachability claim from Ready alone. Capture actual output before recording. No employer or customer data; do not execute changes against production.
