# LaunchLayer Avengers Autonomous Ops — Monthly Cost Model (₹500 INR Target)

> **Scope:** Expected monthly operating cost at planned autonomous volumes using existing AWS infrastructure, official platform APIs, and free tiers. No new paid services or SaaS tools are introduced. The **₹500/month** target is an operational target backed by an automated **90% (₹450 INR) hard stop** on autonomous paid AI model calls — not a billing-level AWS cap (AWS Budgets alerts notify without capping account charges).

## Exchange Rate & Tax Assumption
- Conservative landed USD→INR rate: **₹88.00/USD + 18% GST ≈ ₹104.00/USD** (`₹1.04` per `$0.01`).

## Monthly Cost Breakdown by Component (Planned Autonomous Volume)

| Component | Tier / Pricing Basis | Planned Monthly Volume | Expected Monthly USD | Expected Monthly INR (incl. 18% GST) |
| --- | --- | --- | --- | --- |
| **AWS Lambda (10 functions, arm64, 128 MB)** | Always-free tier: 1M requests + 400,000 GB-s/mo | ~2,500 invocations (~600 GB-s; 0.25% / 0.15% of free tier) | $0.00 | **₹0.00** |
| **Amazon DynamoDB (`launchlayer-friday-next`, `launchlayer-sales-dev-ledger`)** | On-demand (`ap-south-1`: ~$0.285/1M RRUs, ~$1.425/1M WRUs; 25 GB storage free) | ~30,000 RRUs + ~12,000 WRUs (~50 MB stored) | ~$0.026 | **~₹2.70** |
| **Amazon Bedrock (`apac.amazon.nova-micro-v1:0`)** | Pay-per-token (~$0.05/1M input, ~$0.20/1M output conservative APAC) | Strategy + Quality (30 runs/mo) + FRIDAY chat (~150 turns) + AI comment fallback (≤60/mo) ≈ 550k input, 160k output tokens | ~$0.060 | **~₹6.24** |
| **Google Gemini (`gemini-3.1-flash-lite`)** | Google AI Studio free tier (`GEMINI_FREE_TIER_CONFIRMED=true`, billing disabled) | 30 content runs/mo (1/day) | $0.00 | **₹0.00** |
| **API Gateway HTTP API + Cognito (`LITE`)** | Cognito 10k MAU always free; HTTP API ~$1.14/1M req | ~1,200 authenticated requests/mo (1 owner) | ~$0.001 | **~₹0.15** |
| **CloudWatch Logs (7d) + EventBridge + SSM Standard + S3 Backups** | CW 5 GB free; EventBridge schedules free; SSM Standard free; S3 ~2 MB | <50 MB logs, 3 schedules, ~2 MB versioned zip backups | ~$0.001 | **~₹0.10** |
| **Gmail API (Send/Read) & Calendly Read API** | Official workspace/API quotas (≤20 emails/day = ≤600/mo; read-only Calendly) | ≤600 emails/mo + ≤120 Calendly polls/mo | $0.00 | **₹0.00** |
| **YouTube Data API v3 + Instagram Graph API v25.0** | Free official developer quotas (YT 10,000 units/day; IG official app rate limits) | ≤250 YT quota units/day; ≤150 IG calls/day | $0.00 | **₹0.00** |
| **Publora (LinkedIn publishing)** | Existing active plan (no upgrade required) | ≤30 LinkedIn posts/mo | ₹0 incremental | **₹0.00** |
| **Lead Enrichment, Booking Reminders, Weekly Reporting** | Pure deterministic Python (zero LLM calls, zero Apollo/Clearbit) | 120 ticks + 4 weekly reports/mo | $0.00 | **₹0.00** |
| **AWS Cost Explorer (manual CLI only)** | $0.01/request (`cost_baseline.py` gated by `--confirm-billing-query`) | 0–4 manual checks/mo (never automated) | $0.00–$0.04 | **₹0.00–₹4.16** |
| **Steady-State Total** | | | **~$0.09–$0.13** | **~₹9–₹14 / month** |

## Burst / Worst-Case Stress Scenario (10× AI & DB Activity)

Even at 10× volume (5.5M Bedrock input tokens, 1.6M output tokens, 300k DynamoDB RRUs, 120k WRUs, 10 manual Cost Explorer queries):
- Bedrock Nova Micro: ~$0.60 (`~₹62`)
- DynamoDB on-demand: ~$0.26 (`~₹27`)
- Cost Explorer (10 manual queries): $0.10 (`~₹10.40`)
- Lambda / API GW / S3 / CW: <$0.05 (`~₹5`)
- **Stress-Test Total:** **~₹105/month** — leaving **~₹395/month (79%) headroom** below the ₹500 target.

## Automated Spend Metering & 90% Hard Stop
- **Monthly Target:** `₹500.00` (`50,000 paise` / `50,000,000 millipaise`).
- **Hard-Stop Threshold (90%):** `₹450.00` (`45,000 paise` / `45,000,000 millipaise`), leaving a **₹50 buffer**.
- **Projection Rule:** Before every autonomous paid AI model call (`doctor_strange`, `iron_man`, `captain_america` AI fallback, `chat.py`), `spend_guard` computes:
  $$\text{projected\_millipaise} = \max\left(\text{actual} + \text{est},\; \left\lfloor \frac{(\text{actual} + \text{est}) \times \text{days\_in\_month}}{\max(\text{day\_of\_month}, 7)} \right\rfloor\right)$$
  When `projected_millipaise >= 45,000,000` (≥90% of ₹500), **autonomous paid AI model calls are hard-stopped immediately** (`status: BLOCKED, reason: budget_hard_stop`). Deterministic, zero-cost lanes (safe FAQ replies, suppression checks, weekly report aggregation, existing approved reserve publishing) continue unaffected unless the owner engages the kill switch.
