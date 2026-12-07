# FRIDAY R5.8 preview

This is an isolated, Google-authenticated chat service, not a replacement for all operations dashboard actions yet. The original key-file login remains active until the SSO cutover is independently validated. No email sending, publishing, queue mutations or other agent actions are permitted through this chat service. Conversation memory belongs to the authenticated Cognito subject; 24 most recent turns/messages retained, 90-day inactivity expiry, last 10 messages passed to Nova Micro, 20 attempts/day and 300/month. No automatic model retries are intentionally requested by the application. No continuous compute.

## One-time configuration

Create a separate web OAuth client named **FRIDAY SSO** in the existing Google Cloud project. Do not alter the Gmail Sales Agent OAuth client or its working credential. Register the exact Cognito redirect URI:

https://launchlayer-friday-197517025619.auth.ap-south-1.amazoncognito.com/oauth2/idpresponse

Cognito domain availability must be verified. If unavailable, stop and choose a new prefix and matching redirect. Only openid/email/profile scopes are needed. Store the client credentials privately in a Standard SecureString in Mumbai, /launchlayer/friday/sso-oauth, using the JSON fields client_id and client_secret. Do not share secrets in chat, GitHub, workflow logs or screenshots.

The Terraform module has a separate S3 backend key and S3 lockfile. It must not import, modify, or apply the existing legacy infrastructure state. The private versioned LaunchLayer bucket is already provisioned. The Google client secret can be present in Terraform state: treat the state and all plan files as secrets. No public CI artifacts or state output. Use a trusted administrator to initialize the isolated backend and review its plan before applying. The existing OIDC roles do not have the broad provisioning permissions required for Cognito, Lambda, API Gateway, DynamoDB and IAM; do not widen them indiscriminately.

After successful provisioning, publish only the domain, client_id, endpoint, redirect fields from the public_browser_config output as docs/friday-next/config.json. Never publish Terraform state, provider details, or the OAuth client secret.

## Verification before key retirement

1. Confirm unauthenticated requests return 401 and wrong-account registration/login fails.
2. Sign in as admin@launchlayer.in; check real Cognito claims and authorization enforcement.
3. Send a harmless chat message, sign out/in, verify the stored history, and clear it.
4. Test usage caps, concurrent messages and session expiry.
5. Integrate legacy operations through authenticated, scoped routes and test every agent action and approvals separately; no implicit permission from model output.
6. Only after a complete operational SSO replacement is live, disable the old master key and remembered-device sessions. Preserve rollback and explicitly confirm the cutover.

Text chat is request/response, not streamed. Streaming, durable summaries, multi-conversation search, tool execution, and actual agent health verification are future integration steps.
