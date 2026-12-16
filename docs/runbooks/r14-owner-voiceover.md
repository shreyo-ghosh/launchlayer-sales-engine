# R14.3 private owner voiceover intake

Candidate offline rendering path, not yet an installed local scheduled worker. It does not substitute synthetic speech or upload owner voice to GitHub. Keep the inbox and outputs outside the repository, on a private disk. Do not commit audio, footage, manifests or media.

The producer prepares actual rights-cleared lab footage and writes the owner's audio into a local private inbox. After all files are complete, write ready.json atomically with schema 1, profile (short or flagship), script_sha256 (the exact approved script digest when available), voiceover and footage objects each containing file (basename only) and sha256 (exact lowercase hash). A script digest is a binding, not proof of review. Use separate pre-existing private directories. Example command (one-time worker integration, not a daily owner command):

    python launchlayer-operations/render_owner_voice.py PRIVATE_INBOX PRIVATE_OUTPUT

The runner returns WAITING_VOICEOVER until ready.json is present. One immutable job directory per manifest prevents concurrent duplicate renders or blind retries; review failed/uncertain jobs rather than deleting claims. The renderer maps the supplied narration to the actual footage, normalizes audio, pads the frame without cropping, and rejects footage shorter than narration. THOR measures the actual MP4 and records its exact hash, but no machine pass is editorial approval. No publishing permission is created.

Schema 2 adds a required `captions` object with the basename and SHA256 of a private UTF-8 SRT file. The producer supplies timed plain-text cues (no overlap, at most two lines of 42 characters each, end within narration). FFmpeg burns these into the output, including for Instagram. The manifest binds the caption input; rendered captions still require review for synchronization, accuracy and legibility. Schema 1 remains supported for existing inputs but has no burned captions. The renderer does not transcribe narration or claim editorial acceptance.

Still required: automate actual lab capture and full scripts, create atomic ready manifests when owner audio arrives, register and test the Windows/WSL local worker, generate timed caption input from actual narration, add diagrams/thumbnail/derivatives, independently verify exact script, footage, rights, speaker identity and final media. Do not ask the owner to run daily commands or publish until existing exact gates pass.
