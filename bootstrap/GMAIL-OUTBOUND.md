# R5.7 outbound Gmail authorization

The selected mailbox is admin@launchlayer.in. The existing /launchlayer/gmail/oauth credential remains untouched; it is read-only and used for inbound review. Do not copy or upgrade that credential in place.

Create a separate OAuth web client in the existing authorized Google Cloud project (enable Gmail API if necessary). For a one-time consent through Google's OAuth Playground, register https://developers.google.com/oauthplayground as an exact redirect URI. Use your own OAuth credentials and offline access. Authorize only the selected Workspace account and these two scopes:

- https://www.googleapis.com/auth/gmail.send
- https://www.googleapis.com/auth/gmail.metadata

The metadata scope permits Gmail profile verification with the same access token; send scope alone cannot call getProfile. Neither scope authorizes mailbox deletion. Workspace admin policy, consent screen publishing status and Google verification requirements still apply. External testing refresh tokens may expire after seven days. Use an authorized internal app where appropriate rather than weaken verification.

Exchange the authorization code privately. In Mumbai SSM Parameter Store create a new Standard SecureString named /launchlayer/gmail/send-oauth (never put this JSON in GitHub, a workflow artifact, chat, or a shell command):

```json
{
  "client_id": "YOUR_NEW_CLIENT_ID",
  "client_secret": "YOUR_NEW_CLIENT_SECRET",
  "refresh_token": "YOUR_NEW_REFRESH_TOKEN",
  "scopes": [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.metadata"
  ]
}
```

An authorized administrator can run launchlayer-operations/gmail_outbound.py to perform a token refresh and Gmail profile check only. It does not send a message. Remove the temporary Playground redirect URI when no longer needed.

This is a staged transport, not an enabled Lambda execution path. Before deployment, update the existing private approval module's sender to admin@launchlayer.in, require fresh approvals of any legacy-alias drafts, and reconcile the exact deployed package with private S3 backups. Connect authenticated operator decisions, fresh CRM/contact-history and opt-out suppression, and the atomic daily attempt quota (five, India time) with narrowly scoped DynamoDB and SSM permissions. Do not enable send until all live checks pass; the eligibility gate is intentionally injected and no scheduled entry point currently supplies it. Follow-up execution is explicitly blocked pending reply and suppression checks. Ambiguous submissions require manual reconciliation, not retries. The transport returns the Gmail message and thread IDs, but CRM persistence is not yet integrated. Do not grant the GitHub deploy role direct access to OAuth secrets.
