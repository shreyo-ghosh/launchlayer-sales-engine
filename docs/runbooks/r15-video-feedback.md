# R15.0 — Video analytics feedback loop

Development only; CI and live verification required.

Captain America reuses existing YouTube OAuth and Instagram token. Read-only reports request per-video analytics and retention for up to ten public processed uploads and Reel watch time where supported. No new credential, Lambda, scheduler, paid API or IAM change.

Existing four IST checkpoints (07:00, 11:00, 15:00, 19:30) remain. The manager builds seven days of hash-verified Captain records and retains the earliest observed sample in each 24/48/72-hour window (existing six-hour late tolerance). Overnight gaps can cause missed observations. Delayed reports have requested date windows, not exact publication-age measurements. Studio-only CTR and stayed-to-watch remain unknown.

Pepper compares same-platform, provider-confirmed formats and age buckets. Titles are conservative topic hypotheses; one leading video is not proof of a winning topic. Opening and pacing thresholds are heuristic experiment triggers. Doctor Strange references available Pepper evidence, and Spider-Man receives the chosen brief and performance evidence. Existing technical, final-media and publication approval gates are unchanged.

Before release: run CI; verify real read-only provider access and report coverage; inspect timestamps, missing windows and actual Pepper/Spider-Man handoff; confirm no new publication authorization. Follow-up: join exact approved asset fingerprints and experiment IDs to Hawkeye receipts; enforce final-media experiment conformance; improve overnight checkpoint coverage and retries; import authorized Studio-only evidence; calculate matched pre/post experiment outcomes. These are not implemented in R15.0.
