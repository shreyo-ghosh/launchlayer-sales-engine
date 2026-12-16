# Offline owner narration captions

Run from launchlayer-operations with Node 22, ffmpeg and ffprobe on PATH.
Use a local Python environment with NumPy and the corresponding engine.
Set VOICE_PYTHON to its Python executable if the command is not python.

    node transcribe_voice.mjs inbox/voice.wav models/small.pt review-001 en
    node transcribe_voice.mjs inbox/voice.m4a models/faster-whisper-small review-002

Supply a trusted local openai-whisper .pt checkpoint or a faster-whisper
CTranslate2 directory containing model.bin, config.json and tokenizer.json.
Use an actual snapshot directory for cached models. No model aliases or
downloads are supported. Omit the language code for automatic detection.
The destination must be a new directory under a private parent.

Use the same WAV, M4A, MP3 or FLAC recording as the owner renderer.
The tool checks for one audio stream and limits input to 512 MiB and 900
seconds. It times words against the shorter of probed and decoded duration.
Invalid timing, silence with no recognized words and individual words over
42 characters fail without substituting text or inventing timestamps.

Only consume captions.srt with a completed captions.json. Match its voiceover
entry to ready.json and recompute both SHA256 hashes before use. Keep the
sidecar separate from ready.json. The existing renderer does not burn in
these captions. Review timing and technical terms against the recording.
An edited SRT invalidates its recorded digest. No publication is authorized.

Run the regression fixtures with node test_transcribe_voice.mjs.
They do not perform speech recognition.
