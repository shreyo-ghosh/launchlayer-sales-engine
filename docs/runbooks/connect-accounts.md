# Connect your accounts (YouTube, Instagram, Gmail, Calendly)

This is the one place that explains how to connect LaunchLayer's accounts to FRIDAY. You run one
helper in your own terminal (Mac Terminal, or Windows 11 PowerShell: see the Windows section below). It opens the sign-in pages, checks that each login belongs to the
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
3. **Meta app "LaunchLayer FRIDAY"** (app ID `1531294118923221`, Instagram API with **Unified Login**,
   configuration `2403935217111747`). The token comes from Use cases > *Manage messaging & content on
   Instagram* > Customize > *API setup with Unified login* > *Generate access tokens* > **Generate token**
   (shown once). Optional but recommended: keep App settings > Basic > **App secret** visible; with it
   Meta reports the token's exact expiry and permissions. Also note the *Token expiration* shown in the
   configuration preview (Configure your app > configuration `2403935217111747`).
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
| 3 | `python3 scripts/connect_credentials.py instagram` | Hidden: the token from **Generate token**. Hidden: the Meta app secret (Enter skips it). Without the secret it asks for the *Token expiration* from the configuration preview (`never`, a number of days, or Enter if unsure). | `Token type: Instagram API with Unified Login ...`, `Account: @launchlayer.tech (id 17841476097716229).`, least-privilege notes, the expiry, the redacted shape, then `Type yes`. | 3 min |
| 4 | `python3 scripts/connect_credentials.py gmail` | The same client JSON path. In the browser, choose **admin@launchlayer.in** (not your personal Gmail) and approve "send email" and "view email metadata". | `Signed in as admin@launchlayer.in.`, then `Type yes`. If you pick another account, it stops and saves nothing. | 4 min |
| 5 | `python3 scripts/connect_credentials.py calendly` | Hidden: the Calendly personal access token. | `Calendly account: <your name> (email at <domain>)`, then `Type yes`. | 2 min |
| 6 | `python3 scripts/connect_credentials.py check` | nothing | All five names show `[present]`, and the Instagram expiry date is listed. | 1 min |

Hidden prompts show nothing while you paste. That is expected. Press Enter after pasting.

On Windows, use `python` (or `py -3`) instead of `python3`; every command is otherwise identical.
Step 7 (optional, any time): `python scripts/connect_credentials.py health` tests the stored logins
without changing anything. See "Health check" below.

## Windows 11 (PowerShell)

Written for: Windows PowerShell 5.1 or PowerShell 7, Python 3.9 or newer, AWS CLI v2. Use the VS Code
terminal or Windows Terminal. Do not use the legacy `cmd.exe` console for secrets.

```powershell
cd $HOME\Documents\launchlayer-sales-engine     # your clone
git pull --ff-only
python --version                                # 3.9 or newer. `python3` may be a Store stub on Windows: use `python`
aws --version                                   # AWS CLI v2
aws sts get-caller-identity                     # Account must be 197517025619
python scripts\connect_credentials.py check
python scripts\connect_credentials.py health
```

- **Named AWS profile:** `$env:AWS_PROFILE = "<profile name>"` (lasts for this window only).
- **Python not found:** install from <https://www.python.org/downloads/windows/> and tick *Add python.exe
  to PATH*, or use `py -3 scripts\connect_credentials.py ...`.
- **Client JSON path:** type or drag the file into the window. PowerShell turns a dragged path into
  `& 'C:\Users\you\launchlayer-secrets\client.json'`; the helper accepts that, plain paths and quoted paths.
- **Hidden prompts:** nothing appears while you paste. If the helper says "This terminal cannot hide
  what you type", switch to PowerShell, Windows Terminal or the VS Code terminal. It will not ask for a
  secret on a terminal that would show it.
- **Stuck sign-in:** the Google step opens your browser at `http://127.0.0.1:<port>`. If Windows
  Defender Firewall asks, choose *Cancel* or *Private networks only*; loopback needs no firewall rule.
- **Client file safety on Windows:** keep it in a folder only you can read (for example
  `%USERPROFILE%\launchlayer-secrets`). Windows has no `chmod`; to restrict it yourself run
  `icacls "$HOME\launchlayer-secrets" /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F"`.
- **Connect the Unified Login Instagram token (replaces the current one only after you type `yes`):**

  ```powershell
  python scripts\connect_credentials.py instagram --dry-run   # rehearse: nothing is written
  python scripts\connect_credentials.py instagram             # store after reviewing the redacted shape
  python scripts\connect_credentials.py health --only instagram calendly
  ```

- **Temporary files.** The helper creates a private folder under `%TEMP%`, runs `icacls /inheritance:r
  /grant:r *<your SID>:F` on the folder and the file, then reads the access list back. If the access
  list is not exactly "you only" (no Everyone, Users, Authenticated Users or SYSTEM entry), it stops
  **before** the secret is written. The file is overwritten and deleted straight after the AWS call,
  even on failure. On Mac and Linux the same folder is `0700` and the file `0600`, verified by `stat`.

## What gets stored

| SSM name (`ap-south-1`) | Type | Value | Used by |
| --- | --- | --- | --- |
| `/launchlayer/youtube/oauth` | SecureString | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[4 URLs],"channel_id","created_at","created_by"}` | Analytics collector, Captain America (comments, metrics), Hawkeye (upload), legacy manager |
| `/launchlayer/instagram/access-token` | SecureString | **Unified Login / Facebook Login:** JSON `{"schema":2,"login":"unified"\|"facebook","api_host":"graph.facebook.com","api_version":"v25.0","access_token","ig_user_id":"17841476097716229","username","app_id","config_id","client_business_id","stored_at"}`. **Instagram Login (legacy):** the raw token string. Readers choose the API host from this shape, never from the token's first letters. | Analytics collector, Captain America, Hawkeye; sales worker `instagram_review.py` (raw value only, see below) |
| `/launchlayer/instagram/token-meta` | String (not secret) | JSON with `login`, `token_type`, `api_host`, `user_id`, `app_id`, `config_id`, `client_business_id`, `stored_at`, `expires_at` (or `null`), `never_expires`, `data_access_expires_at`, `renew_by`, `expiry_source` (`debug_token`, `owner_configuration`, `exchange`, `refresh`, `estimated` or `unknown`) and `scopes`. Never contains the token. | `check`, `health`, analytics expiry warning |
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

## Health check (read-only)

`python scripts/connect_credentials.py health` (or `health --only instagram calendly`). It reads the
five stored logins from AWS **in memory only**, tests each against its own service, and prints
`[PASS]`, `[WARN]`, `[FAIL]`, `[INFO]` or `[SKIP]` rows. It never prints a token, a refresh token, a
full email address or a client secret. Exit code: `0` all good, `3` at least one `[FAIL]`, `2` AWS login
problem, `1` wrong AWS account.

| Credential | What it calls (all read-only) | Reports |
| --- | --- | --- |
| YouTube | Google token endpoint (refresh-token exchange), `channels?mine=true`, one YouTube Analytics report for views | Channel identity, granted permissions, refresh-token validity, stored scope list, age (7-day Testing-mode warning) |
| Instagram (Unified Login) | `graph.facebook.com/v25.0/17841476097716229?fields=id,username`, `me/assigned_instagram_accounts`, `debug_token` (if Meta allows), insights read, media and comments list, `content_publishing_limit` (quota read) | Account identity, assignment to the system-user token, token validity, `instagram_basic` / `instagram_content_publish` / `instagram_manage_insights` / `instagram_manage_comments`, unnecessary extra permissions, expiry (Meta's answer, else `token-meta`) |
| Instagram (Instagram Login, legacy) | `graph.instagram.com/v25.0/me`, insights read, media and comments list, `content_publishing_limit`, `me/conversations` (list) | Account identity, token validity, which of the five `instagram_business_*` permissions work, expiry from `token-meta` |
| Gmail send | Token refresh, `users/me/profile` | Mailbox identity, exactly `gmail.send` + `gmail.metadata`, token validity |
| Gmail read | Token refresh, `users/me/profile` | Mailbox identity, `gmail.readonly`, token validity |
| Calendly | `users/me`, `scheduled_events?count=1` | Account identity, token validity, bookings read permission |

What it deliberately does **not** do: upload, publish (`media_publish`), reply to comments or DMs, send
or read email, call Instagram's token-refresh endpoint (it would change the token), write to SSM, or
touch any flag. `youtube.upload` and `youtube.force-ssl` are confirmed from Google's granted-scope list
but not exercised, because the only way to exercise them is to upload or post.

Limits you should know:

- Instagram expiry depends on how the token was issued. For Unified Login it is set by the configuration
  (`never` or a fixed period) and Meta reports it only to an app token (`debug_token`), so `health`
  uses Meta's answer when it can and otherwise the value recorded in `token-meta`. Nothing assumes 60
  days except a legacy Instagram Login token whose exchange did not return a lifetime.
- Calendly personal access tokens do not expire, and scopes can only be seen in the Calendly page.
  A `403` on bookings means the token was created without `scheduled_events:read`.
- A Google refresh exchange issues a fresh one-hour access token. It changes nothing stored, but it is a
  request Google can see in the account's security log.

## Legacy SSM names: which Lambdas still depend on them

Checked by `friday-next/test_connect_health.py` (`LegacyNames`) on every CI run.

| Legacy name | Status | Who still reads it |
| --- | --- | --- |
| `/launchlayer/youtube/analytics-oauth` | Superseded by `/launchlayer/youtube/oauth` | Only `friday-next/chat.py` as a **second** fallback (first `/launchlayer/youtube/oauth`). That file ships inside `launchlayer-friday-next` and `launchlayer-daredevil`. No Lambda requires the old name; no Terraform grants it. It is safe to delete once `health` shows YouTube passing. |
| Calendly JSON `{"access_token": ...}` in `/launchlayer/calendly/read-token` | Superseded by the raw token string | `daredevil.calendly_token()` still accepts it; Vision and the analytics collector send the stored value as-is, so store the raw token (step 5). `health` warns if it finds the JSON form. |
| `/launchlayer/gmail/oauth` | Not legacy: the read-only inbound credential | Daredevil inbound review. Unchanged. |

All other names the Lambdas read (`youtube/oauth`, `instagram/access-token`, `calendly/read-token`,
`gmail/send-oauth`, `hubspot/*`, `publora/secure-key`, `gemini/api-key`, `linkedin/analytics-token`) are
current. The `friday-next` role currently has no SSM grant, so analytics shows `runtime_permission_missing`
until the separately reviewed IAM change is applied (see the last section).

## Renewals

- **Instagram (depends on the configuration).** A Unified Login token (Business Integration System
  User token) lasts as long as configuration `2403935217111747` says: `never`, or a fixed period. It
  also stops if the business removes the app or moves @launchlayer.tech to another business portfolio.
  `check`, `health` and the FRIDAY analytics card warn when fewer than 14 days remain (or when data
  access ends). To renew, click **Generate token** again and rerun step 3. A legacy Instagram Login
  token lasts 60 days from creation or refresh.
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
| `Meta did not accept this token on any Instagram API` | The token was copied incompletely, expired or was revoked. Click **Generate token** again (it is shown once). |
| `This token can reach ... Instagram account(s), but not @launchlayer.tech` | In the Meta login, choose the LaunchLayer business portfolio and tick @launchlayer.tech. |
| `This token was issued to a different Meta app` | Generate it from the LaunchLayer FRIDAY app (`1531294118923221`). |
| `Missing permissions LaunchLayer needs: ...` | Edit configuration `2403935217111747` and add the listed permission, then generate a new token. |
| `Calendly's network firewall (Cloudflare 1010) blocked this request` | Not a token problem. The helper and Lambdas now send a `User-Agent`; update with `git pull`. If it persists, a proxy or VPN is altering requests: retry off the VPN. |
| `Calendly accepted the token but refused this request: a permission or scope is missing` | Create a token with `users:read` and `scheduled_events:read`. |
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
- The `health` command reads secrets only for the five known names (it refuses any other name), keeps
  them in memory, registers them with the redactor, and issues only GET requests plus the standard
  Google refresh-token exchange. Tests assert that no request mentions publishing, messaging or sending.
- Console safety: on Windows consoles with an older code page the helper replaces characters it cannot
  show instead of crashing; the AWS CLI is run by its full path with no shell, no stdin and UTF-8 output.
- Calendly: `api.calendly.com` sits behind Cloudflare, which answers Python's default `Python-urllib/x.y`
  agent with `403` (Cloudflare error 1010) before Calendly sees the token. PowerShell's
  `Invoke-RestMethod` sends its own agent, which is why it worked. The helper, Vision, Daredevil and the
  FRIDAY analytics collector now send `LaunchLayer-FRIDAY/1.0`. Errors are classified: a Cloudflare
  block (an `Error 1xxx` title, `error code: 1xxx` body or `cf-mitigated: challenge` header) is reported
  as a block, not a token problem; `401` as invalid or revoked; any other `403` as a missing scope. If Python uses an HTTPS proxy (environment or Windows settings), its host is named.
- Tests: `friday-next/test_connect_credentials.py`, `friday-next/test_connect_health.py` and `friday-next/test_instagram_unified.py` (every network and AWS call mocked). They also feed
  the stored shapes into the real readers in `chat.py`, `hawkeye.py`, `captain_america.py`,
  `gmail_outbound.py`, `daredevil.py` and `vision.py`.

## Instagram: what the code uses

Every Instagram reader accepts both stored shapes and picks the API host from the stored shape:

| Stored value | API host | Identity check | Permission family |
| --- | --- | --- | --- |
| JSON `schema 2`, `login: "unified"` (owner's current Meta setup) | `https://graph.facebook.com/v25.0/` | `GET /17841476097716229?fields=id,username` (with Unified Login, `/me` is the system user, not the account) | `instagram_*` |
| JSON `schema 2`, `login: "facebook"` (Page-based) | `https://graph.facebook.com/v25.0/` | same | `instagram_*` + Page permissions |
| Raw string (legacy) | `https://graph.instagram.com/v25.0/` | `GET /me?fields=user_id,username` | `instagram_business_*` |

The token always travels in the `Authorization: Bearer` header, never in a URL (Meta's `debug_token`
needs the inspected token as `input_token`; the helper sends that only to `graph.facebook.com` over TLS
and never prints it).

| Feature | Code | Endpoint (both hosts) | Unified Login permission |
| --- | --- | --- | --- |
| Identity | Hawkeye, Captain America, FRIDAY analytics | see above | `instagram_basic` |
| Insights (analytics) | `friday-next/chat.py` `analytics_instagram` | `GET /<IG_ID>/insights`, `GET /<MEDIA_ID>/insights` | `instagram_manage_insights` |
| Comment read and replies | `nick-fury/captain_america.py` | `GET /<MEDIA_ID>/comments`, `POST /<COMMENT_ID>/replies` | `instagram_manage_comments` |
| Reel publishing | `nick-fury/hawkeye.py` `_publish_instagram_official` | `POST /<IG_ID>/media`, poll `GET /<CONTAINER_ID>?fields=status_code` until `FINISHED`, then `POST /<IG_ID>/media_publish` | `instagram_content_publish` |
| Private reply (DM) | `nick-fury/captain_america.py` `_send_instagram_private_reply` | `POST /<IG_ID>/messages`, legacy Instagram Login only; refused for a `graph.facebook.com` credential until Meta's system-user behaviour is verified | `instagram_manage_messages` (stays OFF) |

Least privilege: LaunchLayer needs exactly `instagram_basic`, `instagram_content_publish`,
`instagram_manage_insights` and `instagram_manage_comments`. Meta's default Unified Login configuration
also adds `instagram_manage_messages` (required by Meta for that configuration; DMs stay OFF in
LaunchLayer), `ads_management` and `ads_read`. The helper and `health` list any extras so they can be
removed from the configuration. `business_management` is only needed to refresh tokens with Meta's
token management API.

Pepper Potts does not hold or read the Instagram token. It schedules through Publora using the target
`instagram-17841476097716229`, so it needs no change.

The legacy manager (`src/friday_cloud.py` + `src/instagram.py`) is deployed by Terraform, not by the
Avengers CD workflow. Its scheduled review replies to comments and can publish Reels without any
autonomy flag, so its Instagram step is off unless `LEGACY_INSTAGRAM_ENABLED=true` (not set anywhere),
`src/instagram.py` refuses writes with a `graph.facebook.com` credential, `infra/friday.tf` no longer
grants it the Instagram token, and its review schedule is `DISABLED`. These take effect in AWS only when
that Terraform stack is applied; until then the live rule `launchlayer-friday` stays `ENABLED`
(`cron(0 3,8,14 * * ? *)`, checked 10 Dec 2026). Disabling it stops every legacy `review` run, not only
Instagram: legacy YouTube replies, Publora replenishment, Calendly and HubSpot sync, the budget summary
and the `friday#manager` snapshot refresh. The copy live today predates schema 2: given a JSON value
its Instagram step fails closed and posts nothing.

The sales worker `launchlayer-sales-dev-worker` (source not in this repository) includes
`instagram_review.py`, a read-only report that sends the stored value as a raw `Bearer` token to
`graph.facebook.com/v25.0/17841476097716229`. It does not parse schema 2, so with a JSON value that
report fails (nothing is posted). It also cannot work with an Instagram Login token, which
`graph.facebook.com` does not accept.

### Meta documentation relied on (fetched 2026-12-10)

- Unified Login get started (configuration, Generate token, `/me?fields=client_business_id`, `/me/assigned_instagram_accounts`):
  <https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started>
- Unified Login tokens (Business Integration System User token, expiry set by the configuration, `graph.facebook.com` with the account ID in the path):
  <https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/authentication>
- Unified Login permissions and the `instagram_business_*` to `instagram_*` mapping:
  <https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/permissions>
- `debug_token` (needs an app token or an app developer's token; `expires_at` 0 means no expiry):
  <https://developers.facebook.com/docs/graph-api/reference/debug_token/>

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

## IAM the Lambdas need for these names

These statements are present, in Terraform awaiting `terraform apply`, or proposed:

- Captain America (`nick-fury/captain_america.tf`): `youtube/oauth`, `instagram/access-token`. Present.
- Vision (`nick-fury/vision.tf`) and legacy manager (`infra/friday.tf`): `calendly/read-token` (and
  `youtube/oauth` for the manager). Present. The manager's `instagram/access-token` grant is removed
  in Terraform; it stays live until that stack is applied.
- Sales worker (role outside this repository): `instagram/access-token` allowed (checked with
  `aws iam simulate-principal-policy`, 10 Dec 2026).
- Hawkeye (`nick-fury/hawkeye.tf`): `instagram/access-token` in Terraform, awaiting apply.
  `youtube/oauth` is still only proposed in `ACTIVATION_RUNBOOK.md` section 3C.
- FRIDAY chat role (`friday-next/main.tf`, `launchlayer-friday-next`): `instagram/access-token` and
  `instagram/token-meta` in Terraform, awaiting apply.
- Daredevil worker: `gmail/send-oauth`, `calendly/read-token`. Proposed in `ACTIVATION_RUNBOOK.md`
  section 3B.

Reading a credential does not act on it: Hawkeye publishes only when autonomy and its channel flags are
on, and FRIDAY collects analytics only with `ANALYTICS_LIVE_ENABLED=true`. Both stay off.

Apply only these two policies with `python bootstrap/apply_instagram_iam.py` (plan only), then the
same command with `--apply`. It plans each stack targeted at its one IAM policy and stops unless the
only change is the Instagram read, so Lambda code and other resources are never touched.

After that apply, bump `INFRA_BASELINE` in
`bootstrap/avengers_cd.py` in a follow-up PR; until then Avengers code releases stop with
`infrastructure differs from approved deployed baseline`.

The rest of the analytics collector's names are still missing from the FRIDAY chat role. Add them to
`aws_iam_role_policy.chat` in `friday-next/main.tf` when live analytics is approved:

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
