# Cost spike investigation

Local teaching exercise. Python 3, no AWS credentials. billing.csv is synthetic, not actual pricing or account data.

## Reproduce
Run python3 analyze.py. Review the two dates, group by service and usage, compare signed USD deltas. The synthetic VPC NAT bytes difference is +30.00 USD, fixed NAT hours and EC2 unchanged. Explain Cost Explorer conceptually; don't show simulated UI as real. Actual root cause requires billing and traffic evidence.

## Acceptance
Synthetic delta calculated with Decimal; no AWS API, no actual savings claims. Capture actual output before recording. No employer or customer data; do not execute changes against production.
