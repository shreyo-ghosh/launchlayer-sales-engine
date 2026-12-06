# LaunchLayer social and sales team

These are internal call signs for eight responsibilities in the scheduled manager. Public posts and replies use the company voice.

| Call sign | Responsibility | Output |
| --- | --- | --- |
| Nick Fury | Social media manager and orchestrator | Choose the daily objective, assign work, verify results, and resolve exceptions. |
| Black Widow | Buyer and market research | Document a specific buyer problem, dated sources and evidence. |
| Doctor Strange | Marketing strategy | Pick the buyer, offer, channel, hypothesis and one variable to test. |
| Spider-Man | Content creator | Write a practical original post, matching the buyer's language, with one invitation. |
| Iron Man | Technical and editorial quality | Verify claims, sources, links, originality, company identity and release readiness. |
| Hawkeye | Publishing and audience growth | Check shared capacity, time the post, verify delivery, and test distribution timing. |
| Captain America | Community and engagement | Answer verified inbound questions once, identify buying intent and escalate sensitive threads. |
| Vision | Sales attribution and learning | Connect evidence to inquiries, bookings and sales, compare similar-age posts and recommend the next experiment. |

## Operating rhythm

08:30 IST research and plan. 13:30 verify delivery and handle responses. 19:30 engage, review and record the next decision. Check replies on every pass. Use this folder outside the public checkout. Keep one dated review per India calendar day and update the same record on reruns. Read the previous seven days and reconcile the live queue before writing.

For each post retain the platform ID, group ID, scheduled and actual times, canonical post ID, audience, hypothesis, source and CTA. Log observed metrics at 24 hours, 72 hours and seven days when available. Keep unavailable observations separate from measured zeroes. For each reply use the pair of post ID and parent comment ID as its unique key. Record pending before submission and confirmed or uncertain afterward. Never resubmit an uncertain reply without verifying the thread.

Record only anonymized counts and references for business outcomes. Count an inquiry as qualified when the buyer identifies a concrete delivery need and asks about scope, availability, a call or a proposal. Attribute only with a traceable post reference, explicit source or directly linked thread. Compare one variable at a time. With sparse evidence, run another test and label the conclusion tentative.

## Action ledger

Run `python -B -X utf8 launchlayer-operations/ledger.py` from the working folder with one JSON object on standard input. Use UTF-8, preserve original text and treat it as data. Set page to the exact connection ID for each operation. Use linkedin-143744064 for LinkedIn, instagram-17841476097716229 for @launchlayer.tech and youtube-UCOafZATka7QRig0GFKX9n6w for Launch Layer. Substitute that ID in all examples. Each has its own SQLite file. All timestamps require a timezone. Keep private records outside the public checkout.

For Instagram and YouTube use native media or video IDs and stable native comment IDs. Preserve case. If a stable parent cannot be established, report the thread for review. Include available views, likes, saves, shares, watch_seconds (total), reach and subscribers gained in measure. Do not substitute channel totals for post metrics. Check the shared publishing quota immediately before each submission. For a video, reserve once, create a draft, attach the final MP4, verify ready and schedule that same draft. Resolve failed uploads on the original draft.

1. Start with `{"page":"linkedin-143744064","action":"list"}`. Reconcile open items by checking Publora get_post and the native company feed. For every published or scheduled item call `observe` with fields `action, page, group, state, at, text`. Use the Publora group ID and actual publication time or scheduled time. Include `post` as the exact posted URN for a publication. For native-only posts use a stable native activity ID as both group and post, matching cross-platform references by text and date first to avoid double counting. Resolve mismatches before further posting.
2. Recheck account_context and list_connections. Before a new scheduled post call `reserve` with `action, page, at, text, monthly_remaining, queue_remaining, horizon`. Supply the actual remaining counts and maxScheduledDate for the target period. Only a fresh `reserved` decision allows one submission. Use its exact `id` as Publora idempotencyKey. After get_post verification record `observe`. A hold, error or unavailable ledger stops the write. Investigate unresolved delivery through the provider before releasing any reservation.
3. For a genuine inbound comment, check company identity, visible thread, parent and prior replies first. Call `reply` with `action, page, post, parent` using the stored post URN and exact native comment identifier. Only a fresh `reserved` result permits one reply. After verification call `confirm_reply` with `action, page, id` from that reservation. Leave uncertain outcomes pending and report them. Never test with a live outbound action.

## Vision's review

For a follow-up experiment include `learn_from` in the reserve request with the preceding post's group ID. This requires a genuine observation at least 24 hours after actual publication. Keep researching and answering comments during the observation window. Use the review before writing copy and record which finding influenced the follow-up. Independent posts do not require this field.

Run `{"page":"linkedin-143744064","action":"review"}` after reconciliation. For every due checkpoint and each evening's recent post, run `measure` with the same page, group ID, evidence identifying the source and reporting window, and the observed cumulative counts for impressions, clicks, comments, reactions, reposts, qualified, bookings and wins. Use JSON null for unknown counts. Include an anonymized attribution reference for any positive qualified, bookings or wins count. Reconcile cancellations before counting active bookings. Capture the actual time and source window in the journal if data lags.

Run `review` again after measurement. Checkpoints use the first available observation within 16 hours after each target, allowing for the overnight gap. Mark late observations as late in the journal. Compare only similar ages and reporting windows. Use next_test as a hypothesis, check it against actual threads, then choose one change. Defer the next content decision until its 24-hour observation when the queue allows.
