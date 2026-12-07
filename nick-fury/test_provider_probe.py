import io
import json
import unittest
from datetime import datetime
from unittest.mock import Mock,MagicMock,patch
import vision as v
import spiderman as s
import manager as m

NOW=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
class ProbeTests(unittest.TestCase):
    def test_commercial_probe_no_record_payload(self):
        ssm=Mock()
        ssm.get_parameter.return_value={"Parameter":{"Type":"SecureString","Value":"mock"}}
        def read(service,path,token,body=None,timeout=5):
            if path=="account-info/v3/details":return {"portalId":"test"}
            if path.endswith("/deals/search"):return {"total":1,"results":[{"id":"private"}]}
            if path=="users/me":return {"resource":{"scheduling_url":v.CAL,"uri":"https://api.calendly.com/users/test"}}
            return {"collection":[{"name":"private"}],"pagination":{}}
        with patch.object(v,"CRM_ID_HASH",v.hashlib.sha256(b"test").hexdigest()):
            r=v.connection_probe(ssm,NOW,read)
        self.assertEqual(r["checks"]["HubSpot"]["deal_count"],1)
        self.assertTrue(r["checks"]["Calendly"]["active_events_present"])
        self.assertNotIn("private",json.dumps(r))
    def test_gemini_metadata_no_generation(self):
        ssm=Mock()
        ssm.get_parameter.return_value={"Parameter":{"Type":"SecureString","Value":"mock"}}
        opener=MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value=json.dumps({"name":"models/"+s.MODEL,"supportedGenerationMethods":["generateContent"]}).encode()
        r=s.connection_probe(ssm,False,NOW,opener)
        self.assertEqual(r["checks"]["Gemini"]["state"],"VERIFIED_METADATA")
        self.assertFalse(r["checks"]["Gemini"]["free_tier_guard"])
        req=opener.open.call_args.args[0]
        self.assertEqual(req.get_method(),"GET")
        self.assertNotIn(":generateContent",req.full_url)
    def test_fixed_route_no_provider_secret_or_mutation(self):
        client=Mock()
        self.assertEqual(m.provider_probe(client,{"action":"nick_fury_provider_probe","group":"bad"},NOW)["statusCode"],400)
        client.invoke.assert_not_called()
        client.invoke.return_value={"StatusCode":200,"Payload":io.BytesIO(json.dumps({"status":"PROBE","checks":{"Gemini":{"state":"VERIFIED_METADATA","free_tier_guard":True,"secret":"should-not-appear"}}}).encode())}
        with patch.dict(m.os.environ,{"SPIDERMAN_FUNCTION":"mock-spiderman"}):
            r=m.provider_probe(client,{"action":"nick_fury_provider_probe","group":"content"},NOW)
        self.assertEqual(r["statusCode"],200)
        self.assertNotIn("should-not-appear",r["body"])
        self.assertEqual(json.loads(client.invoke.call_args.kwargs["Payload"])["action"],"spiderman_connection_probe")
