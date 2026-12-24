"""Bounded, private owner-voice inbox -> offline captions -> exact media review.

The producer prepares a script/footage pair and assigns one recording filename.
The owner only deposits the recording. No publishing, remote execution, TTS,
model download, or approval is performed here.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import render_owner_voice as render

JOB = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
AUDIO = {".wav", ".m4a", ".mp3", ".flac"}
SCRIPT = {".txt", ".md"}
MAX_JOBS = 7
STABLE_SECONDS = 20


def snapshot(path):
    st = path.stat()
    return (st.st_size, st.st_mtime_ns, st.st_ino)


def atomic_json(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def entry(path):
    return {"file": path.name, "sha256": render.thor.sha(path)}


def read_request(job):
    p = render.local_file(job, "production.json", {".json"})
    if p.stat().st_size > 16000:
        raise ValueError("oversize production request")
    d = json.loads(p.read_text(encoding="utf-8"))
    if (not isinstance(d, dict) or set(d) != {"schema", "profile", "script", "footage", "voiceover_file"}
            or type(d["schema"]) is not int or d["schema"] != 1
            or d["profile"] not in render.thor.PROFILES
            or not isinstance(d["voiceover_file"], str)
            or not render.NAME.fullmatch(d["voiceover_file"])
            or Path(d["voiceover_file"]).suffix.lower() not in AUDIO):
        raise ValueError("invalid production request")
    script = render.verified_input(job, d["script"], SCRIPT)
    footage = render.verified_input(job, d["footage"], {".mp4"})
    if script.name == footage.name or d["voiceover_file"] in (script.name, footage.name):
        raise ValueError("conflicting input filenames")
    return d, script, footage


def prepare(job, profile, script_file, footage_file, voiceover_file):
    """Producer-only setup, before handing the assigned recording name to owner."""
    job = Path(job).resolve(strict=True)
    if profile not in render.thor.PROFILES:
        raise ValueError("invalid profile")
    script = render.local_file(job, script_file, SCRIPT)
    footage = render.local_file(job, footage_file, {".mp4"})
    if not render.NAME.fullmatch(voiceover_file) or Path(voiceover_file).suffix.lower() not in AUDIO:
        raise ValueError("invalid assigned voice filename")
    target = job / "production.json"
    if target.exists() or target.is_symlink():
        raise ValueError("production request already exists")
    d = {"schema": 1, "profile": profile, "script": entry(script),
         "footage": entry(footage), "voiceover_file": voiceover_file}
    # Publish a complete request atomically and never replace a concurrent one.
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=job,
                                         prefix=".producer-", delete=False) as f:
            temp = Path(f.name)
            json.dump(d, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return d


def model_ready(model):
    return ((model.is_file() and model.suffix.lower() == ".pt" and model.stat().st_size > 0)
            or (model.is_dir() and all((model / n).is_file() and (model / n).stat().st_size > 0
                                      for n in ("model.bin", "config.json", "tokenizer.json"))))


def transcribe(voice, model, out, language):
    script = Path(__file__).resolve().with_name("transcribe_voice.mjs")
    args = ["node", str(script), str(voice), str(model), str(out)]
    if language:
        args.append(language)
    # No stdout/stderr (which may contain private transcript or paths) in logs.
    subprocess.run(args, capture_output=True, check=True, timeout=3900)


def result(state, job_id=None, media=None):
    d = {"state": state, "publication_authorized": False}
    if job_id:
        d["job_id"] = job_id
    if media:
        d["media_sha256"] = media
    return d


def process(job, claims, model, language=None, now=time.time,
            caption_worker=transcribe, renderer=render.process_once):
    """Claim once per exact request + owner recording, never auto-replay failures."""
    if not (job / "production.json").exists():
        return result("WAITING_PRODUCER")
    d, script, footage = read_request(job)
    path = job / d["voiceover_file"]
    if not path.exists():
        return result("WAITING_VOICEOVER")
    voice = render.local_file(job, d["voiceover_file"], AUDIO)
    if now() - voice.stat().st_mtime < STABLE_SECONDS:
        return result("WAITING_STABLE_VOICEOVER")
    if not model_ready(model):
        return result("WAITING_LOCAL_WHISPER_MODEL")
    # Probe complete input before claiming; partial/corrupt uploads stay held.
    before = snapshot(voice)
    duration = render.probe(voice, "audio")
    low, high = render.thor.PROFILES[d["profile"]]["seconds"]
    if not low <= duration <= high:
        return result("VOICEOVER_DURATION_OUTSIDE_PROFILE")
    voice_ref = entry(voice)
    if snapshot(voice) != before:
        return result("WAITING_STABLE_VOICEOVER")
    binding = {"production": d, "voiceover": voice_ref}
    job_id = render.digest(binding)
    claim = claims / job_id
    try:
        claim.mkdir(mode=0o700)
    except FileExistsError:
        return result("ALREADY_CLAIMED", job_id)
    state = claim / "status.json"
    atomic_json(state, {**result("PROCESSING_OR_UNCERTAIN", job_id), "binding": binding})
    try:
        inbox, out = claim / "inbox", claim / "rendered"
        inbox.mkdir(mode=0o700)
        out.mkdir(mode=0o700)
        for src, ref in ((script, d["script"]), (footage, d["footage"]), (voice, voice_ref)):
            dest = inbox / ref["file"]
            shutil.copyfile(src, dest)
            if (snapshot(voice) != before or render.thor.sha(dest) != ref["sha256"]
                    or render.thor.sha(src) != ref["sha256"]):
                raise ValueError("input changed during copy")
        if read_request(job)[0] != d:
            raise ValueError("production request changed")
        caption_dir = claim / "transcript"
        caption_worker(inbox / voice_ref["file"], model, caption_dir, language)
        manifest = render.local_file(caption_dir.resolve(strict=True), "captions.json", {".json"})
        if manifest.stat().st_size > 16000:
            raise ValueError("oversize caption manifest")
        cap = json.loads(manifest.read_text(encoding="utf-8"))
        if (cap.get("schema") != 1 or cap.get("voiceover") != voice_ref
                or cap.get("captions_verified") is not False
                or cap.get("publication_authorized") is not False):
            raise ValueError("caption manifest not bound to exact recording")
        subtitle = render.verified_input(caption_dir.resolve(strict=True), cap.get("captions"), {".srt"})
        if subtitle.name != "captions.srt":
            raise ValueError("unexpected subtitle filename")
        shutil.copyfile(subtitle, inbox / "captions.srt")
        if render.thor.sha(inbox / "captions.srt") != cap["captions"]["sha256"]:
            raise ValueError("caption changed during copy")
        ready = {"schema": 2, "profile": d["profile"], "script_sha256": d["script"]["sha256"],
                 "voiceover": voice_ref, "footage": d["footage"], "captions": cap["captions"]}
        atomic_json(inbox / "ready.json", ready)
        rendered = renderer(inbox, out)
        if rendered.get("publication_authorized") is not False:
            raise ValueError("unexpected authorization")
        final = result(rendered["state"], job_id, rendered.get("media_sha256"))
        atomic_json(state, {**final, "binding": binding, "render_job_id": rendered.get("job_id"),
                            "captions_verified": False, "independent_review_required": True})
        return final
    except Exception as exc:
        final = result("FAILED_REVIEW_REQUIRED", job_id)
        # Record type only. Never log private media paths or transcript.
        atomic_json(state, {**final, "binding": binding, "reason": type(exc).__name__})
        return final


def tick(incoming, claims, model, language=None):
    incoming = Path(incoming).resolve(strict=True)
    claims = Path(claims).resolve(strict=True)
    model = Path(model).resolve()
    if (not incoming.is_dir() or not claims.is_dir() or incoming == claims
            or incoming in claims.parents or claims in incoming.parents):
        raise ValueError("separate private inbox and claims directories required")
    if language is not None and not re.fullmatch(r"[a-z]{2,3}", language):
        raise ValueError("invalid local language")
    jobs = sorted(p for p in incoming.iterdir()
                  if not p.is_symlink() and p.is_dir() and JOB.fullmatch(p.name))
    if len(jobs) > MAX_JOBS:
        return {"state": "QUEUE_LIMIT_EXCEEDED", "results": [], "publication_authorized": False}
    rows = []
    for job in jobs:
        try:
            rows.append({"slot": job.name, **process(job, claims, model, language)})
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            rows.append({"slot": job.name, **result("INPUT_REVIEW_REQUIRED")})
    return {"state": "TICK_COMPLETE", "results": rows, "publication_authorized": False}


def main():
    p = argparse.ArgumentParser()
    subs = p.add_subparsers(dest="command", required=True)
    q = subs.add_parser("prepare")
    q.add_argument("job")
    q.add_argument("profile", choices=render.thor.PROFILES)
    q.add_argument("script_file")
    q.add_argument("footage_file")
    q.add_argument("voiceover_file")
    t = subs.add_parser("tick")
    t.add_argument("incoming")
    t.add_argument("claims")
    t.add_argument("model")
    t.add_argument("--language")
    a = p.parse_args()
    if a.command == "prepare":
        prepare(a.job, a.profile, a.script_file, a.footage_file, a.voiceover_file)
        print(json.dumps(result("PRODUCER_READY")))
    else:
        print(json.dumps(tick(a.incoming, a.claims, a.model, a.language)))


if __name__ == "__main__":
    main()
