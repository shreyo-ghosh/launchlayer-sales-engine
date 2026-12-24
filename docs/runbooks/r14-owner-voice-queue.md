# Private owner-voice queue integration

Connect the existing offline caption generator and schema-2 renderer without manual
ready manifests. This is a pull-only local worker, not an installed Windows
scheduled task and not a publication or independent review system.

1. Create separate private `incoming` and `claims` directories outside Git.
2. The producer creates one slot directory under incoming, writes the exact
   original script and rights-cleared lab footage there, and prepares its once-only
   production request:

       python launchlayer-operations/owner_voice_queue.py prepare PRIVATE_INCOMING/2026-12-25 short script.md lab.mp4 recording.m4a

   The producer still owns actual lab/diagram capture and script review. The owner
   only needs to record the requested narration and place it as `recording.m4a`
   (or the previously assigned filename). Use a completed download/copy, or write
   under a temporary filename and then rename.
3. The local scheduler invokes:

       python launchlayer-operations/owner_voice_queue.py tick PRIVATE_INCOMING PRIVATE_CLAIMS PRIVATE_WHISPER_MODEL --language en

   A complete local Whisper checkpoint and installed existing FFmpeg, Node and
   Python dependencies are required; nothing is downloaded automatically. An
   absent owner recording or local model is an explicit waiting state, with no
   job claim. The queue is bounded to seven slot directories; archive completed
   **source directories** privately, retaining immutable claims and evidence.
4. For a stable recording, the worker binds the exact script, footage and audio,
   reserves once, copies and verifies inputs, runs offline caption generation,
   checks the caption manifest against the recording, creates schema-2 ready.json
   atomically, and invokes the existing renderer. Only redacted states and hashes
   are printed. A failed or uncertain exact claim is **never automatically replayed**.
   Changing the recording creates a new digest and still requires fresh review.
5. The existing renderer stores its immutable media and machine evidence under
   the claim's rendered directory. A machine pass is RENDERED_REVIEW_REQUIRED,
   not rights, creative, technical or business approval. Genuine independent
   review of the exact finished playback, speaker/rights, title, cover, metadata
   and duplicate checks precedes Hawkeye intake and any public action.

The scheduler installation, actual locally installed model, authenticated
script/footage producer ingestion, S3 versioned review registration and native
publication must still be verified on the production path. No tokens, private
inputs or output media may enter the public repository. Do not ask for a daily
owner command. An empty queue, missing model, and fixture tests do not establish
business acceptance.
