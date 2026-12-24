"""Offline word timestamps. Input is mono 16 kHz signed little-endian PCM."""
import json
import os
from pathlib import Path
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"


def transcribe(model, language):
    import numpy as np

    audio = np.frombuffer(sys.stdin.buffer.read(), dtype="<i2").astype(np.float32) / 32768
    options = dict(language=language, task="transcribe", word_timestamps=True,
                   condition_on_previous_text=False, temperature=0.0)
    if model.is_dir():
        for name in ("model.bin", "config.json", "tokenizer.json"):
            if not (model / name).is_file():
                raise ValueError("incomplete local model")
        from faster_whisper import WhisperModel

        engine = WhisperModel(str(model), device="cpu", compute_type="int8",
                              local_files_only=True)
        segments, _ = engine.transcribe(audio, **options)
        return [[w.start, w.end, w.word] for s in segments for w in s.words]
    if not model.is_file() or model.suffix.lower() != ".pt":
        raise ValueError("expected a local checkpoint")
    import whisper

    # Absolute path only. Model aliases can trigger downloads.
    engine = whisper.load_model(str(model), device="cpu")
    result = engine.transcribe(audio, fp16=False, verbose=None, **options)
    return [[w["start"], w["end"], w["word"]]
            for s in result["segments"] for w in s["words"]]


def emit_words(recognize):
    """Keep the subprocess stdout protocol pure even when native libraries log.

    This helper runs only in a short-lived CLI subprocess. Redirect the actual
    stdout file descriptor (not just Python's sys.stdout) for the remainder of
    the process so delayed C/C++ diagnostics also go to stderr. Write the one
    JSON response through a separately duplicated original descriptor.
    """
    sys.stdout.flush()
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        words = recognize()
        protocol.write(json.dumps(words, allow_nan=False) + "\n")
        protocol.flush()


if __name__ == "__main__":
    try:
        emit_words(lambda: transcribe(Path(sys.argv[1]).resolve(strict=True),
                                      sys.argv[2] if len(sys.argv) > 2 else None))
    except ImportError as exc:
        sys.exit("missing Python dependency: " + (exc.name or "unknown"))
    except Exception as exc:
        sys.exit("local model loading or transcription failed: " + type(exc).__name__)

