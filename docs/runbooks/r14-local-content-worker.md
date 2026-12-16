# R14.3 local content worker

The existing FRIDAY owner-authenticated API now exports one private digest-bound daily content draft using the exact r14_local_job_pull action. No additional AWS infrastructure or privileges. No inbound laptop endpoint. It returns a supported template only after the private content lane's integrity checks pass, not remote commands or approval.

The local worker reads via the existing HTTPS FRIDAY endpoint using a current Cognito owner ID token supplied in the process environment (FRIDAY_OWNER_ID_TOKEN), then contacts only local Ollama at 127.0.0.1:11434 using qwen3:4b. Do not persist tokens in the repo, command history or logs. It requests a full 1,050–1,600 word narration, scene cues, YouTube title and description, Instagram caption, thumbnail text, and three short drafts. JSON shape and length are checked, not technical or editorial quality. Actual model output and performance on the owner's laptop remain unverified. Each job has a private immutable claim folder, with no automatic retry after uncertainty. No paid inference, public media, or remote commands.

Run from the authorized local session with a pre-existing private workspace outside the Git repository:

    python launchlayer-operations/local_content_worker.py PRIVATE_WORKSPACE

This is an integration entry point, not an installed unattended Windows worker. Cognito token renewal with an existing authenticated local client, scheduled worker installation, actual reproducible lab capture, independent Iron Man/Pepper review, Whisper alignment, visual generation and automatic voiceover discovery/manifest creation remain open. Do not ask the owner to copy a fresh token every day; complete secure renewal before unattended acceptance. Never infer publication authority from a draft.

The recorded-voice renderer in this PR still needs pre-existing footage and exact ready manifest; it does not yet produce visuals from voice alone. The worker must be extended to generate actual lab and diagram assets before that goal is accepted.
