# Connect your accounts (YouTube, Instagram, Gmail, Calendly)

This is the one place that explains how to connect LaunchLayer's accounts to FRIDAY. You run one
helper in your own Mac terminal. It opens the sign-in pages, checks that each login belongs to the
right LaunchLayer account, and saves the result in AWS (Mumbai, `ap-south-1`) as an encrypted
`SecureString`. You never paste a password or token into chat, a command, or a file in this repo.

Connecting accounts does **not** switch anything on. Every autonomy and analytics flag stays OFF
and `NATIVE_SEND_ENABLED` stays `"false"` until you approve those separately
(`proposals/r11-autonomy/ACTIVATION_RUNBOOK.md`, `docs/runbooks/live-analytics-activation.md`).

## Before you start (one time, about 5 minutes)

1. **AWS login on your Mac.** Run `aws sts get-caller-identity`. If it prints account
   `197517025619`, you are ready. If it shows `InvalidClientTokenId` or `ExpiredToken`, sign in again:
   - IAM Identity Center (SSO): `aws configure sso` the first time, then `aws sso login`.
   - Console sign-in: `aws login`.
   - Access keys: create a new key for your IAM user in the AWS console, then `aws configure`.
     `InvalidClientTokenId` means the old key was deleted or deactivated.
2. **Google Cloud project `launchlayer-analytics`.**
   - YouTube Data API v3 and YouTube Analytics API: already enabled.
   - Also enable the **Gmail API**:
     <https://console.cloud.google.com/apis/library/gmail.googleapis.com?project=launchlayer-analytics>
   - On the OAuth consent screen (Google Auth Platform > Data access), add the two Gmail scopes
     `gmail.send` and `gmail.metadata` next to the four YouTube scopes.
   - **Publish the app** (Audience > Publishing status > *In production*). Use the privacy policy at
     <https://shreyo-ghosh.github.io/launchlayer-sales-engine/privacy/>. While the app is in *Testing*,
     Google cancels every sign-in after 7 days and FRIDAY loses access without warning.
     Until Google verifies the app, you will see "Google hasn't verified this app". Because you are
     signing in to your own accounts, click **Advanced > Go to LaunchLayer (unsafe)** to continue.
   - Keep the downloaded Desktop-app client JSON in your private folder, for example
     `~/launchlayer-secrets/`. The helper asks for its path. You can drag the file into the terminal.
3. **Meta app "LaunchLayer FRIDAY".** Under Instagram > *API setup with Instagram business login*,
   keep the Instagram app secret visible on that page. You will paste it into a hidden prompt.
4. **Calendly.** Create a personal access token at
   <https://calendly.com/integrations/api_webhooks> (Integrations > API and webhooks > Personal access
   tokens). If Calendly asks for scopes, choose `users:read` and `scheduled_events:read`.
5. **Get the helper.** In Terminal: `cd` into your copy of this repository and run `git pull`.

## The commands, in order (about 15 minutes)

Each step shows what it will store and asks you to type `yes` before saving. Add `--dry-run` to any
step to check everything without saving. Press `Ctrl-C` at any time to stop; nothing is saved.

| # | Command | What it asks for | What you will see | Time |
| --- | --- | --- | --- | --- |
| 1 | `python3 scripts/connect_credentials.py check` | nothing | Your AWS account, then a list of credential names marked present or missing. Values are never shown. | 1 min |
| 2 | `python3 scripts/connect_credentials.py youtube` | The path to the Desktop-app client JSON. Then a browser window: sign in with the Google account that owns the LaunchLayer channel, pick the channel, and **tick all four boxes**. | `Signed in to channel: LaunchLayer (UCOafZATka7QRig0GFKX9n6w)`, the redacted shape, then `Type yes`. | 4 min |
| 3 | `python3 scripts/connect_credentials.py instagram` | Hidden: the Instagram token from **Generate token**. Hidden: the Instagram app secret (Enter skips it). If Meta cannot confirm the expiry, it asks whether the token came from **Generate token**. | `Account: @launchlayer.tech (Business). Token valid for about 60 days.`, then `Type yes`. | 3 min |
| 4 | `python3 scripts/connect_credentials.py gmail` | The same client JSON path. In the browser, choose **admin@launchlayer.in** (not your personal Gmail) and approve "send email" and "view email metadata". | `Signed in as admin@launchlayer.in.`, then `Type yes`. If you pick another account, it stops and saves nothing. | 4 min |
| 5 | `python3 scripts/connect_credentials.py calendly` | Hidden: the Calendly personal access token. | `Calendly account: <your name> (email at <domain>)`, then `Type yes`. | 2 min |
| 6 | `python3 scripts/connect_credentials.py check` | nothing | All five names show `[present]`, and the Instagram expiry date is listed. | 1 min |

Hidden prompts show nothing while you paste. That is expected. Press Enter after pasting.

## What gets stored

| SSM name (`ap-south-1`) | Type | Value | Used by |
| --- | --- | --- | --- |
| `/launchlayer/youtube/oauth` | SecureString | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[4 URLs],"channel_id","created_at","created_by"}` | Analytics collector, Captain America (comments, metrics), Hawkeye (upload), legacy manager |
| `/launchlayer/instagram/access-token` | SecureString | Raw long-lived Instagram Login token (a plain string, no JSON) | Analytics collector, Captain America, Hawkeye, legacy manager |
| `/launchlayer/instagram/token-meta` | String (not secret) | JSON `{"schema":1,"login":"instagram","api_host":"graph.instagram.com","api_version":"v25.0","username","user_id","account_type","stored_at","expires_at","renew_by","expiry_source"}` | `check`, analytics expiry warning |
| `/launchlayer/gmail/send-oauth` | SecureString | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[gmail.send, gmail.metadata],"account":"admin@launchlayer.in",...}` | Daredevil `GmailTransport` |
| `/launchlayer/calendly/read-token` | SecureString | Raw personal access token (a plain string) | Vision, analytics collector, Daredevil bookings, legacy manager |

The scopes are full URLs, for example `https://www.googleapis.com/auth/youtube.upload`. The YouTube
scopes are `youtube.readonly`, `yt-analytics.readonly`, `youtube.upload` and `youtube.force-ssl`.
Hawkeye's upload check reads the `scopes` list. Gmail's transport requires exactly `gmail.send` and
`gmail.metadata`, and Google must grant exactly those two when the token refreshes. The helper requests
them with `include_granted_scopes=false`, so scopes from an older grant cannot slip in.

The old analytics-only name `/launchlayer/youtube/analytics-oauth` is no longer needed. The
collector reads `/launchlayer/youtube/oauth` first and only falls back to the old name if the new one
is missing. Once `youtube` is stored, you may delete the old parameter.

The existing read-only Gmail credential `/launchlayer/gmail/oauth` (inbound review) is unchanged.

## Renewals

- **Instagram (every 60 days).** The token stops working 60 days after it is created or refreshed.
  `check` and the FRIDAY analytics card warn when fewer than 14 days remain. To renew, click
  **Generate token** in the Meta dashboard again, then run step 3 again. Meta also offers a refresh
  call for long-lived tokens that are at least 24 hours old. The helper uses it to confirm the exact
  expiry when it can.
- **Google (YouTube and Gmail).** Refresh tokens stay valid while the app is *In production* and in
  use. They stop working if the app is left in *Testing* (after 7 days), if you change the Google
  password on that account (Gmail scopes), if you remove access at
  <https://myaccount.google.com/permissions>, or after 6 months without use. To reconnect, run step 2
  or step 4 again.
- **Calendly.** Personal access tokens do not expire. Revoke and replace a token on the same Calendly
  page, then run step 5 again.

## If something goes wrong

| Message | What to do |
| --- | --- |
| `Your AWS command-line login is not working` | Follow the sign-in fix it prints, then rerun `check`. |
| `Google did not grant: ...` | You unticked a box. Run the step again and tick every box. |
| `Google did not return a long-term authorization` | Remove "LaunchLayer" at <https://myaccount.google.com/permissions>, then run the step again. |
| `You signed in with an account at ..., not admin@launchlayer.in` | Run `gmail` again and choose admin@launchlayer.in. If it is not listed, click *Use another account*. |
| `Is the Gmail API enabled` | Enable the Gmail API (link above), wait a minute, and retry. |
| `This is a Facebook Login token` | Generate the token on the *Instagram business login* page, not the Graph API Explorer. |
| `different Instagram account` / `different Calendly account` | Sign in as @launchlayer.tech / the `launchlayer-techh` Calendly account. |
| Admin@launchlayer.in sign-in blocked by the organisation | In Google Workspace Admin > Security > API controls, allow the `launchlayer-analytics` OAuth client. |

## Safety properties of the helper

- Secrets come only from hidden prompts, the client file and the browser callback. They never appear
  on a command line, in environment variables, in printed output or in error messages. Errors are
  reduced to plain sentences with known token shapes redacted, and tracebacks are suppressed.
- AWS writes use `aws ssm put-parameter --cli-input-json file://...` from a `0600` file in a private
  temporary folder. The file is overwritten with zeros and deleted straight after the call, even on
  failure. `check` never runs `get-parameter --with-decryption`.
- Before writing, the helper checks that the AWS account is `197517025619` and not the root user. It
  also shows the parameter name, type, and a redacted value shape, then waits for `yes`.
- Google sign-in uses a loopback address on `127.0.0.1` with PKCE (S256) and a random `state`, and
  rejects callbacks with the wrong `state`. It requests `access_type=offline` and `prompt=consent`, and
  stores nothing unless the granted scopes match exactly. It also tests one refresh before storing.
- Identity checks match what the Lambdas enforce: YouTube channel `UCOafZATka7QRig0GFKX9n6w`,
  Instagram `17841476097716229` / `launchlayer.tech`, Gmail `admin@launchlayer.in`, Calendly
  `https://calendly.com/launchlayer-techh`.
- Tests: `friday-next/test_connect_credentials.py` (every network and AWS call mocked). They also feed
  the stored shapes into the real readers in `chat.py`, `hawkeye.py`, `captain_america.py`,
  `gmail_outbound.py`, `daredevil.py` and `vision.py`.

## Instagram: what the code uses, and what is still open

All LaunchLayer Instagram code uses **Instagram API with Instagram Login** on
`https://graph.instagram.com/v25.0/` with a Bearer Instagram User token. That matches the owner's
token. No Facebook Login (`graph.facebook.com`) path exists or is needed. Meta's current pages show
`v27.0` in their examples. `v25.0` is still a supported version; move up in a separate change.

| Feature | Code | Endpoint | Permission (Instagram Login) | Owner's token has it? |
| --- | --- | --- | --- | --- |
| Identity check | all readers | `GET /me?fields=user_id,username` | `instagram_business_basic` | Yes |
| Insights (analytics) | `friday-next/chat.py` `analytics_instagram` | `GET /<IG_ID>/insights`, `GET /<MEDIA_ID>/insights` | `instagram_business_manage_insights` | Yes |
| Comment read and replies | `nick-fury/captain_america.py` | `GET /<MEDIA_ID>/comments`, `POST /<COMMENT_ID>/replies` | `instagram_business_manage_comments` | Yes |
| Reel publishing | `nick-fury/hawkeye.py` `_publish_instagram_official` | `POST /<IG_ID>/media` then `POST /<IG_ID>/media_publish` | `instagram_business_content_publish` | Yes |
| Private reply (DM to a commenter) | `nick-fury/captain_america.py` `_send_instagram_private_reply` | `POST /<IG_ID>/messages` with `recipient.comment_id` | See note | **Treat as no** |

**Private replies stay OFF** (`AUTO_COMMENT_DM_ENABLED` unset and `comments.dm_enabled` false). Meta's
private-replies page lists only `instagram_business_basic` and `instagram_business_manage_comments` for
Instagram Login. However, the `/messages` endpoint belongs to the Instagram Messaging API, which
documents `instagram_business_manage_messages`. That permission is not on the owner's token. Before
turning DMs on, add `instagram_business_manage_messages` to the Meta app, click **Generate token**
again, rerun step 3, and test one private reply by hand.

**Open issue for a separate backend PR (not fixed here):** `nick-fury/hawkeye.py`
`_publish_instagram_official` (lines 728-757) calls `POST /<IG_ID>/media_publish` (line 751) right after
creating the Reel container. It never checks `GET /<CONTAINER_ID>?fields=status_code` for `FINISHED`.
Meta's content-publishing guide says video containers process asynchronously and recommends polling
the status once per minute for up to 5 minutes. As written, a Reel publish will usually fail and be
marked `UNCERTAIN`. Instagram auto-publish is OFF, so this has no effect today. Hawkeye's identity check
(line 739) also puts the token in the URL query; switch it to the Bearer header in the same fix.

### Meta documentation relied on (fetched 2026-12-10)

- Long-lived token exchange (`GET https://graph.instagram.com/access_token?grant_type=ig_exchange_token&client_secret=…&access_token=…`, 60 days):
  <https://developers.facebook.com/docs/instagram-platform/reference/access_token>
- Refresh (`GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token`, token at least 24 hours old, new 60 days):
  <https://developers.facebook.com/docs/instagram-platform/reference/refresh_access_token>
- Dashboard **Generate token** tokens are long-lived (60 days); `/me` fields `user_id`, `username`, `account_type`:
  <https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/get-started>
- Publishing permissions, `media_publish`, container `status_code`:
  <https://developers.facebook.com/docs/instagram-platform/content-publishing>
- Private replies (`POST /<IG_ID>/messages`, `recipient.comment_id`):
  <https://developers.facebook.com/docs/instagram-platform/private-replies>

## IAM the Lambdas need for these names (review only, not applied)

No Terraform was changed. These statements are already present or already proposed:

- Captain America (`nick-fury/captain_america.tf`): `youtube/oauth`, `instagram/access-token`. Present.
- Vision (`nick-fury/vision.tf`) and legacy manager (`infra/friday.tf`): `calendly/read-token` (and
  `youtube/oauth`, `instagram/access-token` for the manager). Present.
- Hawkeye: `youtube/oauth`, `instagram/access-token`. Proposed in `ACTIVATION_RUNBOOK.md` section 3C.
- Daredevil worker: `gmail/send-oauth`, `calendly/read-token`. Proposed in `ACTIVATION_RUNBOOK.md`
  section 3B.

Still missing: the FRIDAY chat role (`launchlayer-friday-next`, used by the analytics collector). Add
this to `aws_iam_role_policy.chat` in `friday-next/main.tf` when live analytics is approved:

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

Without it, the cards show `not_connected · runtime_permission_missing`, and the expiry warning is
skipped. Both outcomes are safe. The person running the helper needs `sts:GetCallerIdentity`,
`ssm:DescribeParameters`, `ssm:GetParameter` (only on the String `token-meta`) and `ssm:PutParameter`
on the five names. They also need `kms:Encrypt` on the AWS-managed `aws/ssm` key, which an
administrator login already has.
