name: FRIDAY analytics daily check
on:
  schedule:
    - cron: '30 1 * * *'   # 07:00 IST
  workflow_dispatch:
permissions:
  contents: read
  id-token: write
concurrency:
  group: analytics-verify
  cancel-in-progress: false
jobs:
  collect:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Assume the analytics check role
        uses: aws-actions/configure-aws-credentials@7474bc4690e29a8392af63c5b98e7449536d5c3a # v4.3.1
        with:
          role-to-assume: arn:aws:iam::197517025619:role/launchlayer-friday-analytics-verify
          aws-region: ap-south-1
          role-duration-seconds: 900
      - name: Run the collector and check source statuses (no values printed)
        run: |
          set -euo pipefail
          aws lambda invoke --function-name launchlayer-friday-next --cli-binary-format raw-in-base64-out \
            --payload '{"action":"analytics_live_collect"}' /tmp/out.json >/dev/null
          python3 - <<'PY'
          import json, sys
          r = json.load(open("/tmp/out.json"))
          status = r.get("status")
          sources = r.get("sources") or {}
          summary = {"status": status, "sources": sources, "reason": r.get("reason")}
          print(json.dumps(summary))
          with open("/tmp/summary.md", "w") as f:
              f.write("### FRIDAY analytics check\n\n")
              f.write(f"- status: `{status}`\n")
              for k, v in sorted(sources.items()):
                  f.write(f"- {k}: `{v}`\n")
          if status != "COLLECTED":
              sys.exit(f"collector status {status}: check ANALYTICS_LIVE_ENABLED and ANALYTICS_OWNER")
          bad = sorted(k for k, v in sources.items() if v == "error")
          if bad:
              sys.exit("source errors: " + ", ".join(bad))
          PY
      - name: Job summary
        if: always()
        run: cat /tmp/summary.md >> "$GITHUB_STEP_SUMMARY" 2>/dev/null || true
