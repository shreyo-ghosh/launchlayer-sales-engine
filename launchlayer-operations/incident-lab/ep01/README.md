# Incident Lab EP01 — Running container, unreachable application

Local teaching demo only. No production infrastructure, employer data, credentials, cloud resources, privileged containers or host-wide changes. Requires Docker, internet to pull the base image once, curl and a free host TCP port 8080. Use a disposable lab machine if possible. Commands below are intended for Bash; on Windows PowerShell use curl.exe.

## Reproduce and diagnose

From this directory:

    docker build -t launchlayer-incident-lab:ep01 .
    docker run -d --name ll-incident-ep01 -p 127.0.0.1:8080:8081 launchlayer-incident-lab:ep01
    curl -i --max-time 3 http://127.0.0.1:8080/health
    docker ps --filter name=ll-incident-ep01
    docker logs ll-incident-ep01
    docker port ll-incident-ep01
    docker exec ll-incident-ep01 python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3).read().decode())"

Expected observations, not captured output: host curl fails (exact symptom varies by Docker platform); the container is running; logs show the application listening on 8000; published mapping targets 8081; the in-container request returns the health response. This establishes a port mapping mismatch in this lab. Container process status alone does not prove application health or reachability. EXPOSE is documentation, not host publication. Loopback publication is intentionally local.

## Correct and verify

Only recreate the named disposable demo container, not an unrelated workload:

    docker stop ll-incident-ep01
    docker rm ll-incident-ep01
    docker run -d --name ll-incident-ep01 -p 127.0.0.1:8080:8000 launchlayer-incident-lab:ep01
    curl -i --max-time 3 http://127.0.0.1:8080/health
    docker port ll-incident-ep01

Expected: HTTP 200 and the health response; mapping now targets 8000. Capture actual output before narration or release. In real production, use approved IaC/configuration and rollback procedures; do not recreate production containers blindly.

Cleanup: docker rm -f ll-incident-ep01 (only the disposable lab container you created). No image or volume pruning.
