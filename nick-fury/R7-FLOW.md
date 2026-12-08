# R7 — Spider-Man consumer Flow handoff

This change is an operator-assisted bridge, not autonomous Flow access. It is independent of Gemini text generation and does not make paid video API calls. The existing daily content pipeline and LinkedIn publishing remain unchanged.

## Daily operation (after approved code deployment)

Using an authorized AWS CLI session in ap-south-1, request today's accepted research/strategy handoff:

```bash
DAY=$(TZ=Asia/Kolkata date +%F)
aws lambda invoke --region ap-south-1 --function-name launchlayer-spiderman \
  --cli-binary-format raw-in-base64-out \
  --payload "{\"action\":\"spiderman_flow_handoff\",\"day\":\"$DAY\"}" /tmp/flow-handoff.json
jq -r '.status, .prompt // .reason' /tmp/flow-handoff.json
```

Only proceed for AWAITING_FLOW_OPERATOR. Open the existing Launch layer project in your signed-in Google Flow browser (project URL kept out of this public repository). Copy the prompt, check displayed model cost and balance, generate within the existing included allowance, and export the MP4. No purchases, cookie export, undocumented API or automated browser access. Never upload private data. Save the packet fingerprint with the exported media privately.

Iron Man checks technical accuracy. THOR must review the exact exported audiovisual file, require at least 95/100, and reject critical defects regardless of score. The handoff never grants publication authorization. The owner must approve the exact asset. Instagram authorization is a separate requirement.

No deployment or autonomous Flow execution is proven by this code. A successful CI run and explicit existing code-release process are required before live use. R6 final-asset QA work is tracked separately; this bridge does not alter that gate, the existing renderer, or the publication path.
