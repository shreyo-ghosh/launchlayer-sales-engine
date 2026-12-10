# FRIDAY live analytics: activation runbook

Status at merge: **code deployed, live collection OFF.** Nothing in this runbook has been applied.
Every step below changes IAM, Lambda environment, SSM parameters, or EventBridge schedules, so each
needs owner review. Follow the Terraform workflow and keep secrets off the command line.

## What works today, with no activation

The **Live analytics** panel in FRIDAY (`r5_analytics_view`) already shows live numbers from FRIDAY's
own private records:

| Card | Source | Live now? |
| --- | --- | --- |
| Open deals, deals won (30d), pipeline value, CRM email replies | Native CRM (`user#…#crm-v1`) | Yes |
| Cash received (30d and total) | Verified receipts (`user#…#business-receipts-v1`) | Yes |
| Emails sent / drafts staged (7d) | Daredevil slot ledger (`user#…#native-sales-slot#…`) | Yes |
| Calls booked (fallback) | Latest accepted Vision report (Calendly + CRM), dated | Yes |
| YouTube, Instagram, LinkedIn | Manual snapshot (`r5_growth_snapshot_commit`), labelled **Manual snapshot** | Manual until activated |
| Calendly direct, Publora posting counts | Official APIs | Needs IAM read (steps 4-5) |
| Website offer-page clicks | None exists | Gap (step 6) |

Pressing **Refresh live data** with the flag off records the business numbers in the trend history
and marks the external sources `disabled`. It makes no provider calls.

## Owner steps in plain language

Connect accounts with one helper: see **[Connect your accounts](connect-accounts.md)** for the exact
commands, prompts, renewals and safety properties.

1. **YouTube.** `python3 scripts/connect_credentials.py youtube`. Sign in once with the Google account
   that owns the LaunchLayer channel and approve all four permissions. The analytics card uses only the
   read permissions; upload and comment permissions serve Hawkeye and Captain America, which stay OFF.
2. **Instagram.** `python3 scripts/connect_credentials.py instagram` with an Instagram Login token
   that includes `instagram_business_manage_insights`. FRIDAY reads followers, reach, views, saves and
   shares, and warns when fewer than 14 days of the 60-day token remain.
3. **LinkedIn.** Ask LinkedIn for "Community Management API" access for the LaunchLayer company page.
   LinkedIn reviews the request, which takes days to weeks and needs business verification. Until then,
   enter LinkedIn numbers by hand in FRIDAY, and they show as **Manual snapshot**.
4. **Calendly and Publora.** Nothing to do. FRIDAY reuses the existing read tokens once the engineer
   grants read access (steps 4-5 below).
5. **Turn it on.** Once the tokens are stored, the engineer flips one switch (`ANALYTICS_LIVE_ENABLED=true`)
   and adds a schedule that refreshes every 2 hours during the day. You can also press **Refresh live data**
   at most once every 10 minutes.

## Credentials (SSM Parameter Store, `ap-south-1`, type `SecureString`, default `aws/ssm` key)

| Platform | SSM parameter name | Value format | Scopes / permissions | Status |
| --- | --- | --- | --- | --- |
| YouTube | `/launchlayer/youtube/oauth` (read first) | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[…]}` | `youtube.readonly`, `yt-analytics.readonly`, `youtube.upload`, `youtube.force-ssl` (one credential shared with Captain America and Hawkeye) | Written by `connect_credentials.py youtube` |
| YouTube (legacy fallback) | `/launchlayer/youtube/analytics-oauth` | same JSON | read only if the unified name is missing; may be deleted afterwards | Legacy |
| Instagram | `/launchlayer/instagram/access-token` | raw long-lived token string | Instagram API with Instagram Login: `instagram_business_basic`, `instagram_business_manage_insights` | Written by `connect_credentials.py instagram` |
| Instagram expiry | `/launchlayer/instagram/token-meta` | **String** (not secret) JSON with `expires_at` | none; drives the "expires in N days" note under 14 days | Written by the same step |
| LinkedIn | `/launchlayer/linkedin/analytics-token` | raw token, or JSON `{"access_token":"…","version":"YYYYMM"}` | Community Management API: `r_organization_social`, `rw_organization_admin` (page `143744064`) | **New**, needs LinkedIn approval |
| Publora | `/launchlayer/publora/secure-key` | raw key (existing) | read `list-posts` | Exists (Hawkeye) |
| Calendly | `/launchlayer/calendly/read-token` | raw token (existing) | read `users/me`, `scheduled_events`, invitees | Exists (Vision) |

These names match the ones Captain America, Vision, Hawkeye and Daredevil use. The earlier conflict
(`analytics-oauth` here versus `oauth` for autonomy) is resolved: one credential at
`/launchlayer/youtube/oauth` carries all four scopes, and `ANALYTICS_PARAMS` in `friday-next/chat.py`
tries it first, then the legacy name.

Collector safety properties:

- Each source checks the account identity before it reads data: YouTube channel
  `UCOafZATka7QRig0GFKX9n6w`, Instagram `17841476097716229` / `launchlayer.tech`, Calendly
  `launchlayer-techh`.
- Requests go only to allowlisted hosts, with no redirects, a 5 s timeout, a 1 MB response cap,
  bounded pagination, and a 15 s overall deadline.
- Error output carries only exception class names and HTTP status codes, never tokens or
  provider messages.

### Storing a secret without putting it on argv

Use `scripts/connect_credentials.py` for YouTube, Instagram, Gmail and Calendly
([Connect your accounts](connect-accounts.md)). For LinkedIn, until the helper covers it:

```bash
umask 077
tmp="$(mktemp)"          # paste the JSON or token into this file with an editor, not echo
${EDITOR:-vi} "$tmp"
aws ssm put-parameter --region ap-south-1 --type SecureString --overwrite \
  --name /launchlayer/linkedin/analytics-token --value "file://$tmp"
rm -P "$tmp" 2>/dev/null || shred -u "$tmp"
```

### YouTube: Google Cloud setup

1. Project `launchlayer-analytics`: **YouTube Data API v3** and **YouTube Analytics API** enabled. The
   consent screen lists `youtube.readonly`, `yt-analytics.readonly`, `youtube.upload` and
   `youtube.force-ssl`. Set publishing status to **In production**; in *Testing* mode refresh tokens
   expire after 7 days.
2. Run `python3 scripts/connect_credentials.py youtube`. It runs a loopback PKCE sign-in requesting
   exactly those four scopes, checks the granted scopes and the channel, and stores
   `/launchlayer/youtube/oauth`.
3. Quota: about 4 Data API units per run (channels, playlistItems, videos). At 9-15 runs/day that is
   under 60 of the 10,000 daily units. Analytics API quota is separate.
4. Not available from the API: impressions click-through rate and Shorts "stayed to watch". The card
   says so. Use YouTube Studio for those.

### Instagram: Meta setup

1. Meta app "LaunchLayer FRIDAY" > Instagram > *API setup with Instagram business login*. The token
   needs `instagram_business_basic` and `instagram_business_manage_insights` for `launchlayer.tech`.
2. Run `python3 scripts/connect_credentials.py instagram`. It exchanges a short-lived token for a
   60-day token (`ig_exchange_token`, needs the Instagram app secret) or confirms the expiry of a
   dashboard token (`ig_refresh_token`). It stores the raw token and the expiry note.
3. **Expiry:** 60 days. The card adds "Instagram token expires in N days" under 14 days and
   **Not connected · token_rejected** after expiry, keeping the last good numbers marked **Stale**.
   Renew by generating a token again and rerunning the step. Automatic refresh is not implemented.
4. Meta retired `impressions`. FRIDAY reports `views`, and the save+share rate uses 28-day account reach.
   If account insights are unavailable, the rate falls back to the latest posts and is labelled
   `recent_posts`.

### LinkedIn: developer setup

1. In the LinkedIn developer portal, create or reuse an app verified for the LaunchLayer company page
   (`143744064`). Request the **Community Management API** product.
2. After approval, authorise as a page admin with `r_organization_social` and `rw_organization_admin`.
   Store the token (60-day lifetime). Use JSON to pin `"version"` to a currently supported
   `LinkedIn-Version` (YYYYMM). The code defaults to `202611`.
3. FRIDAY reads page follower count (`networkSizes`) and lifetime share statistics (impressions,
   clicks, reactions, comments, shares, engagement). 24h/7d changes come from FRIDAY's own history.
4. Until approved, LinkedIn falls back to the owner's manual snapshot, labelled `source: manual`.

## IAM (role `launchlayer-friday-next`, not applied)

Add one inline statement. DynamoDB access is already sufficient: all analytics keys live under the
owner's `user#…` prefix in `launchlayer-friday-next`. No KMS statement is needed for the AWS-managed
`aws/ssm` key. If you use a customer-managed key, add `kms:Decrypt` with
`kms:ViaService = ssm.ap-south-1.amazonaws.com`.

```hcl
{ Effect = "Allow", Action = "ssm:GetParameter", Resource = [
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/analytics-oauth",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/access-token",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/token-meta",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/linkedin/analytics-token",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/publora/secure-key",
  "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/calendly/read-token"
] }
```

A missing parameter shows as `not_connected · credential_missing`. A parameter without IAM read shows
as `not_connected · runtime_permission_missing`. Both cases are safe.

## Lambda environment and schedule (`friday-next/main.tf`, not applied)

```hcl
# aws_lambda_function.chat → environment.variables
# Set by deploy_friday_next.py from the ANALYTICS_OWNER shell variable (never committed):
# ANALYTICS_LIVE_ENABLED = "true" only when an owner is supplied; otherwise "false" and empty.
# ANALYTICS_OWNER must equal NATIVE_CRM_OWNER on launchlayer-daredevil.
# Redeploying with analytics on and no owner stops; pass --analytics-off to switch it off on purpose.

resource "aws_cloudwatch_event_rule" "analytics" {
  name                = "launchlayer-friday-analytics"
  schedule_expression = "cron(15 0-16/2 * * ? *)"   # every 2 h, 05:45-21:45 IST (9 runs/day)
}
resource "aws_cloudwatch_event_target" "analytics" {
  rule  = aws_cloudwatch_event_rule.analytics.name
  arn   = aws_lambda_function.chat.arn
  input = jsonencode({ action = "analytics_live_collect" })   # exact; any other shape is treated as HTTP and rejected
}
resource "aws_lambda_permission" "analytics" {
  statement_id  = "AllowAnalyticsSchedule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.chat.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.analytics.arn
}
```

Keep timeout 25 s and memory 128 MB. Collection is capped at 15 s, and sources run in parallel.

**Release interaction:** `bootstrap/avengers_cd.py` refuses releases when `friday-next/*.tf` differs from
`INFRA_BASELINE`. It also verifies that function configuration is unchanged during a code release. After
the reviewed `terraform apply`, bump `INFRA_BASELINE` in a follow-up PR, as the code comment there
requires.

## Activation order

1. Store or confirm the SSM parameters (table above). Keep the flag off.
2. Apply IAM and env with `ANALYTICS_LIVE_ENABLED=false`. Release code if needed.
3. Set `ANALYTICS_LIVE_ENABLED=true` and `ANALYTICS_OWNER`. Run one manual check:
   `aws lambda invoke --function-name launchlayer-friday-next --cli-binary-format raw-in-base64-out --payload '{"action":"analytics_live_collect"}' /tmp/out.json && cat /tmp/out.json`.
   The output lists only source statuses, for example `{"status":"COLLECTED","sources":{"youtube":"ok",…}}`.
4. Open FRIDAY → **Live analytics** → *Data sources & freshness*. Each badge should read Live, Partial
   (with a reason), Not connected (with a connect hint), or Manual snapshot.
5. Add the EventBridge rule.

**Rollback:** set `ANALYTICS_LIVE_ENABLED=false` or disable the rule. Stored snapshots remain and age
into **Stale**. Nothing is deleted.

## Cost estimate (₹/month, ap-south-1, ₹104/USD including 18% GST, same basis as the autonomy cost model)

Assumptions: 9 scheduled runs/day plus up to 6 owner refreshes/day, about 450 collections/month. The
panel is visible about 4 h/day with 5-minute auto-refresh, about 1,440 views/month.

| Component | Volume | ₹/month |
| --- | --- | --- |
| Lambda (arm64, 128 MB, ~3 s) | ~1,900 invocations, ~700 GB-s (free tier 400,000 GB-s) | ₹0 (≤ ₹1 without free tier) |
| DynamoDB writes | ~110 WRU/collection (latest ~25 KB + history ≤120 KB + lock) → ~50K WRU | ~₹7 |
| DynamoDB reads | ~150 RRU/view, ~200 RRU/collection → ~0.3M RRU | ~₹9 |
| API Gateway HTTP API | ~1,900 requests | ~₹0.2 |
| SSM Standard parameters + `aws/ssm` KMS decrypts | 1-2 new params; ~2,300 decrypts (free tier 20K) | ₹0 |
| EventBridge scheduled rule, CloudWatch Logs (1 status line/run, 7-day retention) | 1 rule; <1 MB | ₹0 |
| YouTube Data/Analytics, Instagram Graph, LinkedIn, Calendly, Publora APIs | official free quotas / existing plans | ₹0 |
| Paid AI | none (no model calls in analytics) | ₹0 |
| **Total** | | **≈ ₹15-20/month** |

Together with the autonomy steady state (about ₹9-14), the total stays near ₹35, well under the ₹500
target and its 90% hard stop. Analytics makes no paid AI calls, so the budget guard never blocks it.

## Known gaps

- **Website offer-page clicks:** no counter exists on GitHub Pages. Funnel "clicks" shows `—` with a hint.
  Calendly bookings already carry `r5_offer` / `organic_social` UTM attribution, shown on the Calendly card.
  A free counter (for example Cloudflare Web Analytics) needs a separate approved change.
- **Instagram and LinkedIn token refresh** is manual (60-day tokens). Instagram warns under 14 days
  (from `/launchlayer/instagram/token-meta`); expiry shows as Not connected with the last good data
  marked Stale.
- **YouTube CTR and Shorts "stayed to watch"** are not available from the YouTube Analytics API.
- **HubSpot** is read only via Vision's accepted report. Native CRM is the live pipeline source.
- **LinkedIn per-post analytics** are not collected. Page-level lifetime totals and FRIDAY-computed
  deltas only.

## Appendix: dashboard contract (FRIDAY API, `POST /chat`)

- `{"action":"r5_analytics_view"}` is read-only and cheap. It returns the unified payload.
- `{"action":"r5_analytics_refresh"}` is rate-limited to once per 10 minutes per owner (shared with the
  schedule). It returns the same payload plus
  `refresh: {"state":"REFRESHED"|"RATE_LIMITED","retry_after_seconds":int}`.
- Payload keys: `state, schema="analytics-live-v1", generated_at, live_enabled, last_refresh{fetched_at,next_allowed_at},
  kpis[], platforms{YouTube,Instagram,LinkedIn}, business{pipeline,cash,email,vision,website,calendly},
  funnel[], monetization{YouTube,Instagram,LinkedIn}, trends{}, freshness[], publish_authorized=false,
  send_authorized=false, scope`. Field-level detail is in `friday-next/test_live_analytics.py`.
