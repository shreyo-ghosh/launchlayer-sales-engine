"""Verify a private, independently signed finding-event ledger.
Trust anchor and expected ledger head MUST come from an independently controlled store.
No signature, artifact or event is created automatically by the implementation pipeline.
This verifies integrity and reviewer attestation, not provider truth by itself.
"""
import argparse
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from datetime import datetime,timezone,timedelta
from pathlib import Path
from auditor import validate_register,ROOT
HEX=re.compile(r"[0-9a-f]{64}")
SHA=re.compile(r"[0-9a-f]{40}")
ZERO="0"*64

def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
def digest(x):return hashlib.sha256(x).hexdigest()
def timestamp(x):
    t=datetime.fromisoformat(x)
    if t.utcoffset() is None:raise ValueError("timezone required")
    return t

def read_bounded(path,limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:raise ValueError("invalid private evidence file")
    return path.read_bytes()

def verify_signature(pub,payload,sig):
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"payload";s=Path(d)/"signature"
        p.write_bytes(canonical(payload));s.write_bytes(base64.b64decode(sig,validate=True))
        result=subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",str(pub),"-rawin","-in",str(p),"-sigfile",str(s)],capture_output=True,timeout=10)
        if result.returncode:raise ValueError("invalid independent signature")

def verify(register,events,evidence_dir,pub,trust_fingerprint,expected_head,now):
    rows=validate_register(register)
    if not HEX.fullmatch(trust_fingerprint) or digest(read_bounded(pub,16384))!=trust_fingerprint or not HEX.fullmatch(expected_head):
        raise ValueError("independent trust anchor/checkpoint mismatch")
    if not isinstance(events,list) or len(events)>1000:raise ValueError("ledger size")
    states={r["id"]:"OPEN" for r in rows}
    requirements={f:set(p["acceptance"]) for p in register["packages"] for f in p["findings"]}
    registry_sha=digest(canonical(register))
    head=ZERO;last=None
    for n,event in enumerate(events,1):
        if set(event)!={"payload","signature"}:raise ValueError("event fields")
        p=event["payload"]
        if set(p)!={"sequence","previous","registry_sha256","finding","release","decision","reviewed_at","reviewer","evidence"} or type(p["sequence"]) is not int or p["sequence"]!=n or p["previous"]!=head or p["registry_sha256"]!=registry_sha or p["finding"] not in states or not SHA.fullmatch(p["release"]):
            raise ValueError("event chain or release mismatch")
        at=timestamp(p["reviewed_at"])
        if at>now or last and at<last or not isinstance(p["reviewer"],str) or not 3<=len(p["reviewer"])<=128:raise ValueError("review time or identity")
        verify_signature(pub,p,event["signature"])
        evidence=p["evidence"]
        if not isinstance(evidence,list) or not 1<=len(evidence)<=22:raise ValueError("evidence required")
        accepted=set()
        for ref in evidence:
            if set(ref)!={"test","sha256"} or not HEX.fullmatch(ref["sha256"]) or ref["test"] in accepted:raise ValueError("duplicate or invalid evidence")
            raw=read_bounded(evidence_dir/(ref["sha256"]+".json"),65536)
            if digest(raw)!=ref["sha256"]:raise ValueError("evidence altered")
            e=json.loads(raw)
            if set(e)!={"finding","release","test","kind","outcome","observed_at","source_ref"} or (e["finding"],e["release"],e["test"])!=(p["finding"],p["release"],ref["test"]) or not isinstance(e["source_ref"],str) or not 8<=len(e["source_ref"])<=512:
                raise ValueError("unbound evidence")
            seen=timestamp(e["observed_at"])
            if not at-timedelta(days=7)<=seen<=at:raise ValueError("stale evidence")
            if p["decision"]=="APPROVE":
                expected_kind={"G2":"AUTOMATED","G3":"DEPLOYMENT"}.get(ref["test"],"LIVE")
                if e["outcome"]!="PASS" or e["kind"]!=expected_kind:raise ValueError("live acceptance missing")
            elif p["decision"]=="REOPEN":
                if e["outcome"]!="FAIL" or e["kind"] not in ("AUTOMATED","DEPLOYMENT","LIVE"):raise ValueError("regression evidence required")
            else:raise ValueError("unknown decision")
            accepted.add(ref["test"])
        if p["decision"]=="APPROVE":
            if states[p["finding"]] not in ("OPEN","REOPENED") or accepted!=requirements[p["finding"]]|{"G2","G3"}:raise ValueError("mandatory gates missing")
            states[p["finding"]]="APPROVED"
        else:
            if states[p["finding"]]!="APPROVED" or not accepted<=requirements[p["finding"]]|{"G2","G3"}:raise ValueError("invalid reopening")
            states[p["finding"]]="REOPENED"
        head=digest(canonical(event));last=at
    if head!=expected_head:raise ValueError("ledger truncated or not checkpointed")
    return {"registry_sha256":registry_sha,"head":head,"findings":states,"approved":sum(x=="APPROVED" for x in states.values()),"operational_approval":"SEPARATE_CERTIFICATION_REQUIRED","scope":"Independently signed attestation; underlying source truth must be reviewed by the trusted signer."}

def main():
    p=argparse.ArgumentParser();p.add_argument("--ledger",required=True,type=Path);p.add_argument("--evidence-dir",required=True,type=Path);p.add_argument("--public-key",required=True,type=Path);p.add_argument("--trusted-key-sha256",required=True);p.add_argument("--expected-head",required=True);a=p.parse_args()
    try:result=verify(json.loads((ROOT/"thor/findings.json").read_text()),json.loads(read_bounded(a.ledger,2_000_000)),a.evidence_dir,a.public_key,a.trusted_key_sha256,a.expected_head,datetime.now(timezone.utc))
    except Exception as exc:raise SystemExit("Closure verification rejected: "+type(exc).__name__)
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
