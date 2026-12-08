import base64
import copy
import json
import subprocess
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
import closure as c
class ClosureTests(unittest.TestCase):
    def test_signed_approval_reopen_and_tamper(self):
        reg=json.loads((c.ROOT/"thor/findings.json").read_text())
        now=datetime(2026,12,8,12,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);private=d/"private.pem";pub=d/"public.pem"
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(private)],check=True,capture_output=True)
            subprocess.run(["openssl","pkey","-in",str(private),"-pubout","-out",str(pub)],check=True,capture_output=True)
            fp=c.digest(pub.read_bytes());release="a"*40
            def event(seq,prev,decision,tests):
                refs=[]
                for test in tests:
                    raw=c.canonical({"finding":"THOR-019","release":release,"test":test,"kind":{"G2":"AUTOMATED","G3":"DEPLOYMENT"}.get(test,"LIVE"),"outcome":"PASS" if decision=="APPROVE" else "FAIL","observed_at":now.isoformat(),"source_ref":"synthetic-test-fixture"})
                    sha=c.digest(raw);(d/(sha+".json")).write_bytes(raw);refs.append({"test":test,"sha256":sha})
                payload={"sequence":seq,"previous":prev,"registry_sha256":c.digest(c.canonical(reg)),"finding":"THOR-019","release":release,"decision":decision,"reviewed_at":now.isoformat(),"reviewer":"synthetic-reviewer","evidence":refs}
                msg=d/"message";msg.write_bytes(c.canonical(payload))
                sig=subprocess.check_output(["openssl","pkeyutl","-sign","-inkey",str(private),"-rawin","-in",str(msg)])
                return {"payload":payload,"signature":base64.b64encode(sig).decode()}
            first=event(1,c.ZERO,"APPROVE",["G2","G3","AT01","AT16"])
            head=c.digest(c.canonical(first))
            self.assertEqual(c.verify(reg,[first],d,pub,fp,head,now)["approved"],1)
            second=event(2,head,"REOPEN",["AT01"]);head2=c.digest(c.canonical(second))
            self.assertEqual(c.verify(reg,[first,second],d,pub,fp,head2,now)["findings"]["THOR-019"],"REOPENED")
            with self.assertRaises(ValueError):c.verify(reg,[first],d,pub,fp,head2,now)
            bad=copy.deepcopy(first);bad["payload"]["release"]="b"*40
            with self.assertRaises(ValueError):c.verify(reg,[bad],d,pub,fp,c.digest(c.canonical(bad)),now)
            incomplete=event(1,c.ZERO,"APPROVE",["G2","G3","AT01"])
            with self.assertRaises(ValueError):c.verify(reg,[incomplete],d,pub,fp,c.digest(c.canonical(incomplete)),now)
            with self.assertRaises(ValueError):c.verify(reg,[first],d,pub,"b"*64,head,now)
