# Spider-Man / Iron Man / Pepper — EP01 recording pack

Status: pilot proposal. No claims of market validation, actual Docker execution, final-media approval, agent completion or publication. This local lab is a low-risk choice from the approved production-troubleshooting theme. Pepper should revise topic choice if actual research contradicts it.

## Flagship (8–12 minutes, depth before duration)
Title: Your Docker Container Is Running. Why Can't You Reach the App?
Thumbnail: RUNNING ≠ REACHABLE; split-screen terminal, red broken route, green corrected route.
Hook (0–15s): Show the real failed curl beside docker ps. Say: "Docker says the container is running. But my application is unreachable. Before restarting anything, I want to prove which part of the request path is broken."
0:15–1:15 — draw browser/curl → host 8080 → Docker port mapping → application 8000. Explain process status versus request success.
1:15–2:30 — build and reproduce the deliberately incorrect 8080:8081 mapping. Show actual terminal, not simulated text.
2:30–4:30 — check docker ps, logs, docker port; pause on the conflicting ports. Explain what each command proves and what it does not.
4:30–6:00 — execute the internal health request; separate app health from host reachability. Explain host versus container loopback.
6:00–7:30 — correct only the disposable lab container. Explain why changing a published port generally requires recreation, and why production needs its own approved change process.
7:30–9:00 — verify actual HTTP response; show before/after route; recap symptoms → evidence → hypothesis → correction → verification. End with a learner question, not a service pitch.
If time permits, explain why EXPOSE doesn't publish a port and what a health check does and does not prove.

## Visual brief
Use camera for first 15 seconds and recap; show terminal full-screen for commands. Use diagram animation with labeled host and container boundaries. Do not generate fake log screenshots or synthetic command results. Capture 1080p, use a readable font size, crop personal path/account details, balance voice and terminal audio. Record the first pass with no intro animation. Exact final-media review is mandatory.

## Short-form derivatives (record after flagship)
1. "Container running, curl fails?" Show failed curl and docker ps within three seconds, then docker port and mismatched target.
2. "EXPOSE doesn't publish a port." Show Dockerfile EXPOSE and the actual -p mapping; demonstrate the corrected request.
3. "Is it the app or the network?" Show internal health check succeeding while host fails; explain the boundary.
For each: 15–25 seconds where the explanation permits; avoid compressing away the proof. One experimental variable: failure-first hook versus explanatory hook, compared only on similar formats and post ages. Do not claim a causal win from a tiny sample.

## Release handoff
Iron Man: run commands on disposable Docker and capture both outcomes; stop if port conflict or image pull fails. Spider-Man: deliver actual screen capture and synchronized narration; Pepper: validate educational value; THOR: review exact final media, audio, truthfulness, opening and fingerprints using existing gates; Hawkeye: prepare packaging only until exact approval; Vision: record publication-time baseline and 24h/72h observations. No automatic publishing.
