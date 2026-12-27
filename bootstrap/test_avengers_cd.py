import io
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import avengers_cd as c
import bootstrap_avengers_cd as b

class ReleaseTests(unittest.TestCase):
    def test_allowlist_and_no_privileged_control_actions(self):
        self.assertEqual(len(c.MAPPING),9)
        self.assertEqual(len(c.FUNCTIONS),10)
        self.assertNotIn(c.WORKER,b.AGENTS)
        self.assertIn(c.WORKER,c.FUNCTIONS)
        self.assertEqual({n.split(":")[-1] for n in b.FUNCTIONS},set(c.MAPPING))
        self.assertNotIn("launchlayer-friday-next-signup",c.MAPPING)
        actions={a for statement in b.POL["Statement"] for a in statement["Action"]}
        self.assertFalse(any(a.startswith(("iam:","ssm:","dynamodb:","events:","cognito-")) or a in ("lambda:InvokeFunction","lambda:UpdateFunctionConfiguration") for a in actions))
        self.assertEqual(b.SUB.rsplit(":ref:",1)[-1],"refs/heads/main")
    def test_worker_archive_and_no_send(self):
        files={n:b"pass\n" for n in c.WORKER_FILES}
        raw=c.build_package(c.WORKER,files)
        self.assertEqual(raw,c.build_package(c.WORKER,files))
        self.assertEqual(c.package_sources(raw,c.WORKER),files)
        with self.assertRaises(ValueError):c.package_sources(c.package("chat.py",b"pass"),c.WORKER)
        config={"Role":f"arn:aws:iam::{c.ACCOUNT}:role/{c.WORKER}","Environment":{"Variables":{"NATIVE_SEND_ENABLED":"false","NATIVE_CRM_OWNER":"user#synthetic"}}}
        c.worker_review_only(config)
        config["Environment"]["Variables"]["NATIVE_SEND_ENABLED"]="true"
        with self.assertRaises(ValueError):c.worker_review_only(config)
    def test_worker_history_requires_one_matching_revision(self):
        files={n:b"pass" for n in c.WORKER_FILES}
        with patch.object(c,"git",side_effect=[b"commit\n"]+[b"pass"]*len(files)):
            self.assertTrue(c.known_package(c.WORKER,files))
    @patch.object(c,"hawkeye_runtime",return_value={"runtime.py":b"pass"})
    def test_worker_permission_failure_prevents_any_release_write(self,runtime):
        from unittest.mock import MagicMock
        from contextlib import redirect_stdout
        session=MagicMock()
        sts=MagicMock();sts.get_caller_identity.return_value={"Account":c.ACCOUNT}
        fn=MagicMock();s3=MagicMock()
        session.client.side_effect=lambda name,**kw:{"sts":sts,"lambda":fn,"s3":s3}[name]
        s3.get_bucket_versioning.return_value={"Status":"Enabled"}
        s3.get_public_access_block.return_value={"PublicAccessBlockConfiguration":{k:True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")}}
        def download(client,name):
            if name==c.WORKER:raise PermissionError("worker denied")
            contents={n:b"pass" for n in c.paths(name)}
            return {"RevisionId":"synthetic"},c.build_package(name,contents)
        with patch.object(sys,"argv",["avengers_cd.py","--operation","deploy"]),patch.object(c,"git",side_effect=[b"mainsha",b""]),patch.object(c,"current_main",return_value="mainsha"),patch.object(c.boto3,"Session",return_value=session),patch.object(c,"download",side_effect=download),patch.object(c,"candidate_sources",side_effect=lambda name:{n:b"pass # changed" for n in c.paths(name)}),patch.object(c,"known_package",return_value=True),patch.object(c,"save") as save,patch.object(c,"update") as update,redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):c.main()
            save.assert_not_called()
            update.assert_not_called()
    def test_hawkeye_bundle_rejects_dependency_tamper_and_extra_files(self):
        files={"hawkeye.py":b"pass"}
        with patch.object(c,"hawkeye_runtime",return_value={"runtime.py":b"pass"}):
            raw=c.build_package(c.HAWKEYE,files)
            self.assertEqual(c.package_sources(raw,c.HAWKEYE),files)
            self.assertEqual(raw,c.build_package(c.HAWKEYE,files))
        for changed in ({"runtime.py":b"exit"},{"runtime.py":b"pass","extra":b""}):
            with patch.object(c,"hawkeye_runtime",return_value=changed),self.assertRaises(ValueError):
                c.package_sources(raw,c.HAWKEYE)

    def test_deterministic_package(self):
        raw=c.package("manager.py",b"pass\n")
        self.assertEqual(raw,c.package("manager.py",b"pass\n"))
        self.assertEqual(c.source(raw,"manager.py"),b"pass\n")
        with self.assertRaises(ValueError):c.source(raw,"wrong.py")
        f=io.BytesIO()
        with zipfile.ZipFile(f,"w") as z:
            z.writestr("manager.py","pass");z.writestr("unexpected.py","pass")
        with self.assertRaises(ValueError):c.source(f.getvalue(),"manager.py")
    def test_verified_versioned_backup(self):
        s3=Mock();raw=b"example"
        s3.put_object.return_value={"VersionId":"version1"}
        s3.get_object.return_value={"Body":io.BytesIO(raw)}
        self.assertEqual(c.save(s3,"launchlayer-nick-fury",raw),{"sha256":c.sha(raw),"version_id":"version1"})
        self.assertEqual(s3.get_object.call_args.kwargs["VersionId"],"version1")
        self.assertEqual(s3.put_object.call_args.kwargs["ServerSideEncryption"],"AES256")
        s3.get_object.return_value={"Body":io.BytesIO(b"wrong")}
        with self.assertRaises(ValueError):c.save(s3,"launchlayer-nick-fury",raw)
    def test_cas_and_runtime_integrity(self):
        f=Mock();raw=c.package("manager.py",b"pass")
        before={"RevisionId":"rev","Runtime":"python3.12","Handler":"manager.handler","Environment":{"Variables":{"TEST":"x"}}}
        f.update_function_code.return_value={"CodeSha256":c.b64(raw)}
        f.get_function_configuration.return_value={**before,"State":"Active","LastUpdateStatus":"Successful","CodeSha256":c.b64(raw)}
        c.update(f,"launchlayer-nick-fury",before,raw)
        self.assertEqual(f.update_function_code.call_args.kwargs["RevisionId"],"rev")
        self.assertFalse(f.update_function_code.call_args.kwargs["Publish"])
        f.get_function_configuration.return_value["Handler"]="wrong.handler"
        with self.assertRaises(ValueError):c.update(f,"launchlayer-nick-fury",before,raw)
    def test_unknown_source_refused(self):
        with patch.object(c,"git",side_effect=[b"commit\n",b"old source"]):
            self.assertFalse(c.known_source("nick-fury/manager.py",b"unknown"))
        with patch.object(c,"git",side_effect=[b"commit\n",b"old source"]):
            self.assertTrue(c.known_source("nick-fury/manager.py",b"old source"))

if __name__=="__main__":unittest.main()
