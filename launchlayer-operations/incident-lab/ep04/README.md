# CI/CD first failed validation

Local teaching exercise. Bash, grep; bash verify.sh creates and cleans a temporary fixture.

## Reproduce
Run bash verify.sh. For a recording create a disposable temp directory and write feature_enabled=false to a config file. Run bash check.sh with that path; inspect the exit code 2. Replace with feature_enabled=true, run again, verify exit code 0. This is a miniature pipeline stage, not a real external deployment.

## Acceptance
Bad config exits 2; corrected config exits 0. Never bypass a real required check. Capture actual output before recording. No employer or customer data; do not execute changes against production.
