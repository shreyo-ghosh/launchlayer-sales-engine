"""Operator-only live package verification. No updates, invocations or IAM changes."""
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path
from r5_operator import ROOT,connect,parser,run_private
sys.path.insert(0,str(ROOT/"bootstrap"))
from r43_activation import FILES
LIMIT=5_000_000
def verify_archive(raw, expected):
    if len(raw)>LIMIT: raise ValueError("package too large")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.namelist())!=len(expected) or set(z.namelist())!=set(expected):
            raise ValueError("unexpected package layout")
        matches={}
        for name,source in expected.items():
            info=z.getinfo(name)
            if info.file_size>LIMIT: raise ValueError("member too large")
            matches[name]=z.read(name)==source
    return {"state":"VERIFIED" if all(matches.values()) else "DRIFT","members":matches,"package_sha256":hashlib.sha256(raw).hexdigest(),"writes":0}
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        import base64
        session,_,_=connect(a.owner)
        fn=session.client("lambda").get_function(FunctionName="launchlayer-daredevil")
        c=fn["Configuration"]
        if c.get("State")!="Active" or c.get("LastUpdateStatus")!="Successful" or c.get("Handler")!="native_sales_tick.handler" or c.get("Environment",{}).get("Variables",{}).get("NATIVE_SEND_ENABLED")!="false" or c.get("Environment",{}).get("Variables",{}).get("NATIVE_CRM_OWNER")!=a.owner:
            raise ValueError("worker configuration mismatch")
        with urllib.request.urlopen(fn["Code"]["Location"],timeout=20) as response:raw=response.read(LIMIT+1)
        if base64.b64encode(hashlib.sha256(raw).digest()).decode()!=c["CodeSha256"]:raise ValueError("provider hash mismatch")
        return verify_archive(raw,{k:(ROOT/v).read_bytes() for k,v in FILES.items()})
    run_private(a.private_output,report)
if __name__=="__main__":main()
