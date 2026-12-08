"""Thor: independent engineering gate, not a live production certification.
Reads repository evidence only. No AWS credentials, provider requests or mutations.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def validate_register(data):
    rows=data["findings"]
    expected={f"THOR-{n:03d}" for n in range(1,35)}
    if data.get("schema")!=2 or not all(re.fullmatch(r"[0-9a-f]{40}",data.get(k,"")) for k in ("baseline_release","second_audit_release")) or len(rows)!=34 or {r["id"] for r in rows}!=expected:
        raise ValueError("audit baseline missing or altered")
    for r in rows:
        n=int(r["id"][-3:])
        severity="critical" if n<=5 or 18<=n<=22 else "medium" if n>=31 else "high"
        if r["severity"]!=severity or r["state"]!="OPEN" or r["closure_evidence"] is not None:
            raise ValueError("unaudited closure or severity alteration")
    packages=data["packages"]
    flat=[f for p in packages for f in p["findings"]]
    if len(packages)!=12 or {p["id"] for p in packages}!={f"FC{n:02d}" for n in range(1,13)} or len(flat)!=34 or set(flat)!=expected:
        raise ValueError("invalid remediation partition")
    for p in packages:
        if not p["acceptance"] or len(set(p["acceptance"]))!=len(p["acceptance"]) or not all(re.fullmatch(r"AT(?:0[1-9]|1[0-8])",x) for x in p["acceptance"]):
            raise ValueError("invalid acceptance mapping")
    return rows

def evaluate(root,release):
    if not re.fullmatch(r"[0-9a-f]{40}",release):raise ValueError("exact release required")
    data=json.loads((root/"thor/findings.json").read_text())
    rows=validate_register(data)
    cd=(root/".github/workflows/avengers-cd.yml").read_text()
    pages=(root/".github/workflows/pages.yml").read_text()
    if "needs: [ci, thor]" not in cd or "python thor/auditor.py --release" not in cd or "python thor/auditor.py --release" not in pages:
        raise ValueError("Thor release gate disconnected")
    sales=(root/"friday-next/chat.py").read_text()
    if '"sending_enabled":True' in sales or '"sending_enabled": True' in sales:
        raise ValueError("unreviewed sending enabled")
    return {"release":release,"engineering_gate":"PASS","production_gate":"UNVERIFIED","business_gate":"UNVERIFIED",
            "operational_approval":"WITHHELD","critical_open":sum(r["severity"]=="critical" for r in rows),
            "findings_open":len(rows),"scope":"Registry and release-gate checks only; live functionality and expenditure not verified."}

def main():
    p=argparse.ArgumentParser();p.add_argument("--release",required=True);a=p.parse_args()
    actual=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    if a.release!=actual:raise SystemExit("Thor: release does not match checkout")
    try:report=evaluate(ROOT,a.release)
    except (ValueError,KeyError,TypeError) as exc:raise SystemExit("Thor engineering gate rejected: "+str(exc))
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
