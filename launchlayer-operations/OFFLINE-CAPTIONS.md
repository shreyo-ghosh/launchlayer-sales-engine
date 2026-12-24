# Offline owner narration captions

Run from launchlayer-operations with Node 22, ffmpeg and ffprobe on PATH.
Use a local Python environment with NumPy and the corresponding engine.
Set VOICE_PYTHON to its Python executable if the command is not python.

    node transcribe_voice.mjs inbox/voice.wav models/small.pt review-001 en
    node transcribe_voice.mjs inbox/voice.m4a models/faster-whisper-small review-002

Supply a trusted local openai-whisper .pt checkpoint or a faster-whisper
CTranslate2 directory containing model.bin, config.json and tokenizer.json.
Use an actual snapshot directory for cached models. No model aliases or
downloads are supported by the worker itself. Omit the language code for automatic detection.
The destination must be a new directory under a private parent.

Use the same WAV, M4A, MP3 or FLAC recording as the owner renderer.
The tool checks for one audio stream and limits input to 512 MiB and 900
seconds. It times words against the shorter of probed and decoded duration.
Invalid timing, silence with no recognized words and individual words over
42 characters fail without substituting text or inventing timestamps. A
zero-duration token may be coalesced into an adjacent timed token only at
exactly the same observed boundary; unanchored tokens and overlap still fail.
Native recognition diagnostics are isolated from the JSON stdout protocol.

Only consume captions.srt with a completed captions.json. Match its voiceover
entry to ready.json and recompute both SHA256 hashes before use. Keep the
sidecar separate from ready.json. The schema-2 caption renderer reserves a separate subtitle matte below the
uncropped source footage. Stage its required captions entry only after
checking both hashes.
Renderer-incompatible markup, control characters, over 600 cues or an SRT
above 128000 bytes require review rather than silent transcription edits.
Review timing and technical terms against the recording.
An edited SRT invalidates its recorded digest. No publication is authorized.

## One-time private model provisioning (operator/automation, never a daily owner command)

The tested CPU setup is Python 3.12, faster-whisper 1.1.1, CTranslate2 4.9.5,
Hugging Face Hub 0.27.1 and requests 2.32.5. An isolated private environment
avoids changing FRIDAY or AWS. On a connected machine, provision once into an
owner-approved private directory, using the machine's venv Python executable:

    python -m venv PRIVATE_VENV
    PRIVATE_VENV_PYTHON -m pip install faster-whisper==1.1.1 ctranslate2==4.9.5 huggingface-hub==0.27.1 requests==2.32.5 tokenizers==0.23.3 av==19.1.0 onnxruntime==1.32.0 numpy==2.5.5
    PRIVATE_VENV_PYTHON -m pip check

Fetch only the public MIT-licensed model's exact snapshot once (no API token,
paid inference, or user audio uploaded). Example executed by the private
venv Python, with PRIVATE_MODEL_DIR replaced by its real private path:

```python
from huggingface_hub import snapshot_download
snapshot_download(repo_id="Systran/faster-whisper-base.en",
    revision="3d3d5dee26484f91867d81cb899cfcf72b96be6c",
    local_dir="PRIVATE_MODEL_DIR", token=False,
    allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.txt", "README.md"])
```

Check downloaded files against the observed SHA256 values before using them:

| File | SHA256 |
|---|---|
| config.json | f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb |
| model.bin | 2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef |
| tokenizer.json | 929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df |
| vocabulary.txt | ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf |

Then use the explicit local model directory and set VOICE_PYTHON to the venv
Python. Set HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1 during processing. The
engine transcribes on CPU with no provider call, and the existing private
queue atomically creates the caption/render handoff. Never commit model
weights, audio, captions, or private job manifests. The installed cloud
scratch environment is not proof of a persistent Windows scheduler.

Run regression fixtures with node --test test_transcribe_voice.mjs and
python -m unittest test_voice_words test_render_owner_voice test_owner_voice_queue.
Fixture tests do not perform speech recognition; obtain actual local model
acceptance separately. A machine pass or raw transcript is not a final
caption/creative review.

