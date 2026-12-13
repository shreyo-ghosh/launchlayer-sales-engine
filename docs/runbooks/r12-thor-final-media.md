# R12.7 THOR final-media review (offline)

A real MP4, not a script, must be inspected. This tool runs locally or in offline CI with ffmpeg and ffprobe. No AWS, uploads, AI subscriptions or publishing. It hashes the exact MP4 before/after decoding; measures resolution, duration, frame rate, H.264/AAC, stereo 48 kHz, integrated loudness (target -14 LUFS ±3), true peak <= -1 dBTP and audio/video coverage; flags detected black intervals for human inspection. Those thresholds are LaunchLayer house standards, not universal platform requirements.

```bash
python thor/final_media_review.py final.mp4 --profile short --output machine.json
python thor/final_media_review.py final.mp4 --profile short --review reviewer.json --output review-packet.json
```

Use `flagship` for landscape 1920x1080, 60–900 s. Short profile: portrait 1080x1920, 15–60 s. Both accept 24–60 fps. File limit 512 MiB; larger assets require a separately reviewed workflow, never silently transcode a file after approval. Output path must be new. A nonzero exit means stop/revise or fix input. Never publish a failed or unreviewed packet.

## Independent playback review

The reviewer must watch/listen to the exact final MP4, including the first three seconds, and check the actual terminal evidence and lab correctness against the selected lab. Use the template `thor/final-media-review-template.json`; replace the hash with the measured media SHA, fill the profile, explicit defect booleans, bounded integer scores, and concrete observations with timestamps. For title/thumbnail alignment, compare the proposed title and actual thumbnail; the video tool does not inspect those separately. Verify synthetic disclosures, rights and privacy. Machine audio energy is not proof of intelligibility. Black/static intervals need contextual review, not blanket automatic rejection.

Rubric: opening 20, technical accuracy 20, educational value 15, visual quality 15, audio/narration 10, audience relevance 10, title/thumbnail alignment 10. Opening sub-scores specificity, curiosity, visible proof, truthfulness, audience fit (0–4 each). Require >=95/100, >=18/20 opening, machine pass, no critical defects. A review packet is **not authenticated THOR approval**; reviewer name and checklist are supplied, not identity-verified. Verify independence and evidence before using existing exact-fingerprint THOR and owner approval flow. The tool emits no release token and no publication authorization. Do not set Hawkeye approval fields simply because CI passes. Existing publication gate unchanged. Any edited media requires fresh review.

Tests use a real low-resolution synthetic 3-second MP4 to exercise decode/loudness/hash and reject it, plus mocked rubric tests. CI proves the checker behaves, not that LaunchLayer has a finished approved video.
