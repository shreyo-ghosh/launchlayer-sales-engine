# Hawkeye / Captain America — EP01 distribution package

Draft only. Publish only after actual media verification and existing exact-fingerprint approval.

## YouTube flagship
Title: Docker Container Running But App Unreachable? Debug It Step by Step
Thumbnail: RUNNING ≠ REACHABLE
Description: A running container does not prove that your app is reachable. In this local incident lab, we reproduce a broken Docker port mapping, inspect the container and verify the fix with an actual HTTP request. Follow the commands in the repository lab. What would you check first when the app is unreachable?
Suggested chapters (align to the final cut): symptom, request path, reproduce, inspect mapping, internal request, fix, verify.
Tags: docker, devops, container networking, troubleshooting, port mapping, incident response

## Shorts / Reels
A: "Docker says running. Curl says no." Show failed request and docker ps immediately, then inspect mapping.
B: "EXPOSE is not -p." Show Dockerfile versus runtime mapping.
C: "App or network?" Compare internal health against the host failure.
Caption: A running container isn't the same as a reachable app. Trace the request from host port to container port before changing the application. What would you check first?
Use actual terminal output, readable captions and native vertical crop. No unverified numerical outcomes. Experiment only on failure-first versus explanation-first hook; compare similar age and confirmed format.

## LinkedIn company page
A running Docker container does not mean your application is reachable. In our local lab, the process was healthy and the internal request returned HTTP 200, yet the host request failed. The cause was a mismatch between the published port and the listening application port. The useful lesson: check the request path before restarting a workload. What would be your first diagnostic check?

## Community engagement
Use the FRIDAY daily question sample to choose genuine relevant threads. Draft a specific answer from verified documentation and the exact context. Avoid link dropping, generic praise, unsolicited sales pitches, DMs and automated external replies. Check whether the question has already been answered. For an ambiguous port question, a useful follow-up is: "Is the application responding from inside the container, and what does docker port report? That helps distinguish a listener problem from host publication." This is a draft, not a posted comment.

## Measurement
Record actual publication identifiers, confirmed format, UTC timestamp and channel. At 24 and 72 hours capture source-backed counts and any eligible native retention/CTR. Missing values remain unknown. Do not compare lifetime views across dissimilar formats. No release timing is asserted as optimal without channel-specific evidence.
