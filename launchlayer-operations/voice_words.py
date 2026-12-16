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


if __name__ == "__main__":
    try:
        words = transcribe(Path(sys.argv[1]).resolve(strict=True),
                           sys.argv[2] if len(sys.argv) > 2 else None)
        print(json.dumps(words, allow_nan=False))
    except ImportError as exc:
        sys.exit("missing Python dependency: " + (exc.name or "unknown"))
    except Exception as exc:
        sys.exit("local model loading or transcription failed: " + type(exc).__name__)
