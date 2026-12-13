# Linux listener failure

Local teaching exercise. Linux or WSL with Python 3, curl, ss; bash verify.sh uses temporary loopback ports and kills only its child process.

## Reproduce
Run bash verify.sh. For the recording use free ports 8000 and 8001: LAB_PORT=8001 python3 -u app.py in a dedicated terminal; in another terminal run curl -i --max-time 2 http://127.0.0.1:8000/ (expected failure), ss -ltnp, then curl -i http://127.0.0.1:8001/. Stop the demo with Ctrl+C. If either port is occupied, choose unused ports; never stop another listener.

## Acceptance
Process alive does not prove expected port listening; actual request returns listener healthy. Capture actual output before recording. No employer or customer data; do not execute changes against production.
