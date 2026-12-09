# LaunchLayer · FRIDAY and the sales engine

## Gemini drafts for December 10–13, 2026

Sign in and open **Gemini drafts** below the daily review. The two LinkedIn drafts and two short video scripts are private. They are stored separately from the publishing queue. The dashboard displays the edited versions. Only the signed AWS Lambda invocation can request this batch. The HTTP interface cannot trigger generation. A completed batch is reused. Scheduled checks never call Gemini.

The campaign uses Gemini 3.1 Flash-Lite with a fixed, public marketing brief and no customer or sales data. The manager reads a single encrypted parameter in Mumbai. Permission expires at the end of December 13 IST. Up to three attempts are allowed for the batch. Use a Google project on the free tier with billing disabled.

## Talk to FRIDAY

For hands-free conversation, open the dashboard in a private space, sign in and click **Enable hands-free** once per session. Allow microphone access and any English speech pack installation. Say **Hey Friday** and wait for the listening cue, or say **Hey Friday, brief me on sales** in one sentence. Wait for each reply to finish before speaking again. The browser pauses listening during responses. Short context is carried across turns. Nearby people can issue instructions, including confirmations.

Say **go to sleep** to return to wake mode or **stop listening** to turn off the microphone. After 30 seconds of silence FRIDAY waits for the wake phrase again. Hiding the tab, locking FRIDAY or leaving the page stops hands-free mode. This is a foreground browser feature. On-device recognition is the default. If unavailable, **Microphone privacy** offers a separate browser recognition option that may transmit even standby audio to the browser provider. Wake detection and local controls do not call Nova. Each conversational request counts toward the existing allowance.

Open [FRIDAY](https://shreyo-ghosh.github.io/launchlayer-sales-engine/), sign in, select **Open FRIDAY assistant**, then **Talk to FRIDAY**. Allow microphone access on your private device. Tap once per turn or type and select **Ask FRIDAY**. The browser may send audio to its speech recognition service. Spoken replies use installed English voices, preferring Irish English when available. Choose a voice under **Voice and manual commands**. Use a browser with speech recognition, or type if unavailable.

- Ask "Vision, brief me on bookings and sales" or "Spider-Man, draft a LinkedIn post for startup CTOs." Drafts are private suggestions.
- Ask "Friday, focus Instagram on containers." Review the proposed specialist, channel and topic. Tap the mic again and say "confirm focus" or "discard", or use the buttons. Confirmed changes enter the scheduled review queue. Voice alone does not authenticate a user.
- The eight specialists are roles within one assistant. Nova can advise, draft and propose editorial focus. It cannot publish, send messages or change AWS settings. Only the existing focus commands can be queued. Manual typed focus commands bypass inference and go straight to the queue.
- The dashboard sends the request, a short prior exchange and limited manager summaries to Amazon Bedrock via Mumbai with APAC cross-region inference. Keep secrets out. The dashboard keeps the exchange in tab memory. No OpenAI API or ChatGPT credits are used by the runtime.
- The existing DynamoDB ledger reserves at most 20 attempts per IST day and 300 per IST month, including failures. Each call allows 350 output tokens and no SDK retries. New calls stop if reported actual or forecast account spending reaches USD 2 or billing checks fail. AWS Budgets can lag and the USD 2.50 alert does not cap account-wide charges. Check the month-end invoice including taxes and conversion against INR 500.

## AWS operations and dashboard

[Open FRIDAY](https://shreyo-ghosh.github.io/launchlayer-sales-engine/). On a private browser profile, optionally check **Remember this device for 30 days** before choosing `friday-access.key`. Otherwise each new tab requires the file. Keep the file outside the repository. The browser stores a temporary bearer token in local storage. Anyone using that profile or running scripts on the same GitHub Pages origin can access the dashboard, including its controls. **Forget this device** revokes the session in AWS and removes it locally. Clearing browser data alone only removes the local copy. Sessions expire after 30 days, cannot renew themselves and become invalid when the main key rotates. AWS stores a keyed digest and expiry in the existing ledger.

EventBridge runs the Mumbai Lambda at 08:30, 13:30 and 19:30 IST. It checks tracked Publora deliveries, checks AWS DevOps, Containers and Cloud Financial Management feeds, prepares channel drafts from a reference library and retains seven days of reviews. Open Daily review for results. Choose a channel and enter `focus rollback`, `focus containers` or `focus cloud cost` for the next review. Use `focus auto` to restore evidence-based choices for the selected channels. The journal shows remaining scripts and clips after each scheduling attempt. Other requests are flagged as unsupported. Scheduled reviews and direct typed focus commands use no model inference.

AWS checks Publora capacity each review. After confirmed LinkedIn delivery it can schedule one company post for the next week from 15 original posts, once per script. A DynamoDB reservation prevents automatic retries on uncertain submissions. At each review AWS checks up to 100 provider records, skips drafts, and recovers missing submissions for the three business channels. Ambiguous or incomplete inventories hold publishing for review. If a reservation has no matching provider record, inspect it manually. At zero monthly capacity reviews and draft preparation continue. Native platform credentials are separate. AWS matches public YouTube feed entries to tracked videos by channel and video ID. It records eight days of view snapshots and captures 24, 48 and 72 hour checkpoints within a twelve-hour window. Missing samples remain unknown. When the preceding post is published, AWS can schedule one weekly Reel or Short per channel from three original tutorials in docs/videos. One submission per review is allowed. Each clip is checksum verified and reserved once per channel. The optional AWS studio adds one tutorial per Monday morning review until all nine exercises are rendered. Add new reviewed material after exhaustion. Replies and other analytics still require integrations. Existing scheduled posts remain with Publora. The desktop manager is paused. Do not enable both managers.

Keep the Publora credential at `/launchlayer/publora/secure-key` as a SecureString. Preserve the ignored local Terraform variables including `friday_hash` for future plans. Omitting the digest disables the optional cloud resources in Terraform. Always inspect the full plan before applying. AWS Budgets alerts do not cap spend.

## Editorial research

Reviews select dated AWS articles from the previous 45 days that match release safety, cloud cost or container operations. In the absence of an operator focus or a clear LinkedIn booking lead, FRIDAY favors less-covered topics and then the freshest matching reference. The journal shows the dated sources. Articles inform topic choice only. The publishing library contains original, reviewed scripts and videos. Source headlines are never sent as instructions or published automatically.

## Booking attribution

New LinkedIn campaign links carry a post-specific Calendly UTM tag. New Reels and Shorts link to the [delivery review page](https://shreyo-ghosh.github.io/launchlayer-sales-engine/book/). Each channel and clip has a distinct tag. Captions may require copying the address. Untagged visits and earlier posts are excluded from attribution. In Mumbai, store an optional LaunchLayer Calendly personal token with users:read and scheduled_events:read as a Standard SecureString at /launchlayer/calendly/read-token. The manager checks the account URL and counts only matching active bookings created after publication for posts up to 30 days old. It stores aggregate counts without guest details. Missing access, pagination or more than four active events in the query window marks the sync unavailable and preserves prior counts. The scheduler compares mean active bookings created in the first 72 hours per published post within each channel, using only fresh complete windows across at least two topics. A unique positive lead gets a tentative follow-up when unused copy is available. Explicit focus takes priority. A booking alone establishes neither qualification nor revenue.

## AWS video studio

The deployed ARM64 Lambda uses a 1 GB memory allocation and a 150 second timeout. It renders four six-second cards from the prepared exercises, stores encrypted MP4s in the private S3 friday/ prefix, and issues one-hour signed links for ingestion. The three original clips remain hosted on Pages. The studio is finite and does not generate unreviewed technical advice. Enable both enable_video_studio and enable_artifact_bucket alongside friday_hash for the live stack. Rebuild the ignored layer before planning on another machine.

    python -m pip download --no-deps --only-binary=:all: --platform manylinux2014_aarch64 --python-version 312 --implementation cp --abi cp312 --dest ../arm-wheels imageio-ffmpeg==0.6.0 Pillow==11.3.0
    python launchlayer-operations/build_layer.py ../arm-wheels

## Instagram community

Sign in to Meta for Developers before opening My Apps. Use Instagram Login for @launchlayer.tech and store the access token in Mumbai as a Standard SecureString at /launchlayer/instagram/access-token. Grant basic, comment management and publishing access. The manager checks the handle, matches tracked media to the account, and checks comments on up to two recent matched posts. One recognized reply per pass is allowed. Unmatched questions need human review. With zero Publora monthly credits, AWS can prepare a weekly Reel and check processing before publishing at the evening review. Confirm delivery in Instagram if processing or publishing is uncertain. These native operations require a valid Meta token.

## YouTube community

Enable YouTube Data API v3 in the LaunchLayer Google project. Download a Desktop OAuth client as ~/Downloads/launchlayer-youtube.json outside Git. Run python launchlayer-operations/connect_youtube.py locally and choose the Launch Layer channel. The helper uses a loopback callback with PKCE, verifies channel ownership and saves a Standard SecureString in Mumbai. The YouTube force-ssl scope allows comment writes. External apps in Testing can require consent again after seven days. To renew the same client, run python launchlayer-operations/connect_youtube.py --renew and select Launch Layer again. The default command never overwrites a stored key. Revoke access through Google Account permissions when disconnecting.

Each AWS review inspects up to 50 recent published threads. Only tracked videos with an unanswered top-level comment matching one of four exact questions are eligible. One reply per review at most. A reserved comment stays blocked if a write is uncertain. Check YouTube Studio for unmatched questions and failures. When an authenticated Publora Starter response confirms zero monthly credits, AWS can upload an unused verified clip directly to the authorized YouTube channel. It requests private visibility with a future weekly publication time. A full queue alone does not trigger this path. Both routes share a per-clip reservation. Check Studio for held or uncertain deliveries. Direct delivery is verified only after YouTube reports the processed video as public.

## Closed sales

In LaunchLayer HubSpot, open Development ? Keys ? Service Keys. Create a service key with only crm.objects.deals.read. Store its token in Mumbai as a Standard SecureString at /launchlayer/hubspot/deals-read. AWS verifies the account ID before searching deals and flags incomplete results above 100 closed-won deals.

When a deal has a verified source, copy the campaign tag shown in FRIDAY into its HubSpot description. Attribution requires one matching tag and a close date after publication. Only aggregate counts and amounts by currency are retained. Closed deal value does not establish payment.

## Legacy desktop setup and foundation reference

FRIDAY monitors LaunchLayer’s LinkedIn, Instagram and YouTube activity. Choose a channel to see its next post, recent results, and Vision’s proposed experiment. Assign instructions to a specialist for one channel or all three. The manager checks for new instructions at 08:30, 13:30 and 19:30 India time. The browser refreshes local records every 30 seconds.

| Channel | Editorial focus | Evidence to review |
| --- | --- | --- |
| LinkedIn company | Agency and SaaS delivery problems | Impressions, clicks, comments, qualified discussions |
| Instagram @launchlayer.tech | Short visual drills and practical tips | Views, saves, shares, comments |
| YouTube Launch Layer | DevOps walkthroughs and Shorts | Views, watch time, subscribers, questions |

## Open the dashboard

On Windows use Python 3.11 or 3.12. From this repository run the following, or double-click **launchlayer-operations/Start FRIDAY.cmd**.

```powershell
python -B launchlayer-operations/friday.py
```

Open [FRIDAY on this computer](http://127.0.0.1:8769/). Keep it on the loopback address. The dashboard uses local SQLite files and has no separate login. A new clone starts with empty records. Keep one working copy as the source of truth. Back up local databases securely before migrating machines.

1. Select a channel and a team member. Check the instruction channel before submitting.
2. Enter an instruction such as “Vision, compare saves on our last two Instagram Reels.” Queue it and check the status. You can cancel queued work. Cancellation applies to the instruction queue. Existing scheduled posts require a separate verified change.
3. Read the outcome in FRIDAY after a manager pass. A dash means the metric was unavailable. Click Refresh to reload local results. The status describes the configured manager schedule. Delivery is confirmed separately by the social platform.

## What runs where

For another installation, review the [manager instructions](launchlayer-operations/manager.txt), set the local operations directory and verify each business account before enabling the three daily reviews. Keep only one manager active to avoid duplicate posts.

- The recurring Codex manager reads the [team guide](launchlayer-operations/team.md), FRIDAY inbox and dated reviews. It uses connected Publora tools for publishing and signed-in business dashboards for engagement and metrics. The schedule, account access and private journals live outside Git. A clone alone cannot publish. The desktop manager needs the host and its connections available for each pass.
- The manager uses the shared included quota. Aim for one post per channel per week and keep one upcoming slot per channel when capacity permits. Check current capacity before every submission. Use free tools only. When data or permissions are missing, record the limitation. Public replies are limited to one helpful response per verified inbound comment. No DMs, bulk engagement, paid promotion or outbound email.
- Each channel has an isolated action ledger. It reserves a slot before writing, tracks pending outcomes and prevents duplicate replies. A daily review records actual post-level evidence. Vision compares 24-hour, 72-hour and seven-day observations, keeps missed observations explicit and requires evidence for attributed leads, bookings and wins.
- AWS runs a separate dry-run foundation. The Lambda handlers produce mock integrations and fixture token counts. Live publishing uses the desktop manager and Publora. Terraform state, credentials, dashboard records and generated videos are excluded from version control.

## Create a vertical tutorial

For local Windows rendering with Arial and Consolas installed, use the free media libraries below. Each storyboard row contains a headline, command and explanation. Review the generated MP4, platform settings, caption and account before scheduling.

```powershell
python -m pip install --target launchlayer-operations/.media-tools pillow imageio-ffmpeg
python launchlayer-operations/render_short.py launchlayer-operations/docker.json
python -B -m unittest discover -s launchlayer-operations -v
```

## AWS dry-run foundation

The following configuration targets Mumbai (`ap-south-1`). The business contact is `launchlayer.techh@gmail.com`. The original orchestrator and worker deny Bedrock. The separate FRIDAY manager can invoke only the APAC Nova Micro profile and its six scoped destinations.

## Local verification

Use Python 3.12 and Terraform 1.13.3. The Python suite uses only the standard library and substitutes local doubles for SQS and DynamoDB. Terraform initialization downloads pinned providers from HashiCorp. The Terraform tests run plan-only against a mocked AWS provider.

```sh
python -m unittest discover -s tests -v
terraform fmt -check -recursive
terraform -chdir=infra init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra validate
terraform -chdir=infra test
terraform -chdir=bootstrap init -backend=false -input=false -lockfile=readonly
terraform -chdir=bootstrap validate
```

## Dry-run behavior

- Two Python 3.12 ARM64 Lambda functions under `launchlayer-sales-dev-*`. The orchestrator validates a job and passes it to encrypted SQS. The worker previews the result and writes to DynamoDB. There is no function URL or public endpoint. SQS redrives a message after five failed receives to a 14-day DLQ.
- Each accepted job puts its preview and atomically adds simulated paise and input/output tokens to its business month in one conditional `TransactWriteItems` call. An existing identical job is acknowledged without a second debit. Reusing a job ID for a different model or month fails. A confirmed exhausted budget skips the job and logs the outcome. Conflicts, malformed messages and unconfirmed failures follow SQS retry/redrive. Job records persist for idempotency.
- Both EventBridge rules and the SQS event source mapping start disabled. The mapping caps worker concurrency at two if enabled after review. The functions use the shared regional pool because the reported quota is 10. There is no reservation for either new function and no reference to the existing function. For a later operational stop, disable the schedules and mapping to stop new queue work. The handler override `ENGINE_STOPPED=true` prevents further SDK calls from invocations that observe it. Avoid leaving an enabled consumer in that state because failed messages can redrive.
- DynamoDB is on demand. CloudWatch retains function logs for seven days. The optional private, encrypted S3 bucket defaults off. There is no VPC or provisioned runtime.
- The simulated monthly counter is ₹500 (50,000 paise in the R11 autonomy budget target; existing `infra/main.tf` keeps `MONTHLY_LIMIT_PAISE = "30000"` until the activation runbook is applied) and buckets jobs by their timestamp in India time. Micro and Lite use fixed estimates of 25 and 50 paise. These are test inputs. AWS Budgets uses a separately reviewed USD amount, explicitly includes tax, and sends account-wide actual alerts at 50%, 80% and 100%, plus a forecast at 100% when a forecast is available. Account-wide alerts can include the existing function. A budget alert cannot cap AWS billing.

The orchestrator accepts an EventBridge event with `id` and `time`, or a manual dry-run payload with the same stable ID on retries. This is a sample fixture for local testing.

```json
{
  "job_id": "local-example-001",
  "submitted_at": "2026-12-06T12:00:00+05:30",
  "model": "micro",
  "dry_run": true
}
```

## AWS plan review

Use a dedicated, temporary non-root AWS identity, such as an IAM Identity Center role, on the intended AWS account. Keep authentication material in the AWS credential tooling. Each Terraform root has isolated local state. Before reviewing a plan, check for name collisions and avoid importing the existing Lambda. Keep all changes gated on separate approval after plan review. For a future apply, use a dedicated temporary deployment role with iam:PassRole limited to the two LaunchLayer runtime roles and iam:PassedToService limited to lambda.amazonaws.com.

Set these Terraform variables locally through an ignored `.tfvars` file or `TF_VAR_*` environment variables.

| Variable | Value |
| --- | --- |
| `account_id` | The intended 12-digit AWS account ID, also used to constrain the provider. |
| `monthly_alert_usd` | A reviewed USD equivalent for the ₹500 target (see `proposals/r11-autonomy/ACTIVATION_RUNBOOK.md`; existing `infra/main.tf` baseline enforces `<= 3` until updated). |
| `bedrock_destinations` | Optional map of exact AWS foundation-model ARNs for both Nova profiles. Omit for a configuration-only review. |
| `enable_artifact_bucket` | Defaults to false. |
| `engine_stopped` | Defaults to false. When true, sets the handler override on both functions. |

Once read-only AWS access is available, compare the account's inference profile responses using these commands. Use the returned `models[].modelArn` arrays as `micro` and `lite` in `bedrock_destinations`. Check the source profile ARN and the complete model list before relying on the policy output. AWS also evaluates the source foundation-model ARN, which the output includes automatically. The public Nova Micro card omits the APAC profile reported by this account, so this repository requires the exact account-returned lists before it generates the optional policy output.

```sh
aws bedrock get-inference-profile --region ap-south-1 --inference-profile-identifier apac.amazon.nova-micro-v1:0 --query '{profile:inferenceProfileArn,status:status,models:models[].modelArn}'
aws bedrock get-inference-profile --region ap-south-1 --inference-profile-identifier apac.amazon.nova-lite-v1:0 --query '{profile:inferenceProfileArn,status:status,models:models[].modelArn}'
```

The scoped policy output is an unattached review artifact. It allows only the named Nova inference profiles and their exact underlying models via the corresponding profile conditions. Cross-region inference can process requests outside Mumbai. See [AWS geographic cross-region inference](https://docs.aws.amazon.com/bedrock/latest/userguide/geographic-cross-region-inference.html) and the [Nova Micro model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-micro.html).

To review the foundation with a dedicated identity and the intended inputs:

```sh
terraform -chdir=infra init -input=false -lockfile=readonly
terraform -chdir=infra plan -input=false -no-color
```

Review the account and region, disabled triggers, Bedrock deny, account alert settings, role scopes and every proposed resource change. For a fresh default plan, expect new LaunchLayer resources only and zero changes or destroys.

## Separate GitHub OIDC bootstrap

The first AWS plan can be reviewed locally using the dedicated identity. The separate `bootstrap/` root proposes the account-wide GitHub OIDC provider and a read-only plan role trusted only by the `terraform-plan` environment of `shreyo-ghosh/launchlayer-sales-engine`, using its immutable GitHub owner and repository IDs. Plan this root separately with `account_id`. If an OIDC provider is already present by the time of review, reconcile ownership of that singleton before any provisioning. Keep bootstrap and application state separate.

```sh
terraform -chdir=bootstrap init -input=false -lockfile=readonly
terraform -chdir=bootstrap plan -input=false -no-color
```

GitHub Actions runs credential-free validation on pull requests and pushes to `main`. A manual run from `main` can additionally run AWS plan after a separately approved bootstrap makes the role available. Set the repository variables `AWS_PLAN_ROLE_ARN`, `AWS_ACCOUNT_ID`, `MONTHLY_ALERT_USD` and optionally `BEDROCK_DESTINATIONS_JSON`. Before approving the bootstrap, configure and verify the `terraform-plan` GitHub environment with a deployment branch rule that permits only `main` and required reviewers where available. Protect `main` and require review for changes under `.github/workflows/`. The environment permissions, branch protection and live OIDC token exchange must be verified separately from the Terraform plan. The hosted plan is for the initial review with empty state. Post-deployment drift checks would require a separately reviewed state backend and read access. The workflow contains no deployment step.
