import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock
import hawkeye as h
import manager as m
import iron_man as i
from test_iron_man import setup,reviewer,SOURCE,START,END,DAY

NOW=datetime.fromisoformat(DAY+"T10:00:00+05:30")
GROUP="a"*24

def fixture():
    table,plan=setup()
    i.run(table,DAY,START,reviewer,lambda _:SOURCE,lambda:END)
    m.advance(plan,NOW,lambda day,stage:m.read_result(table,day,stage))
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    token,_,fp=h.channel_token(plan,DAY,"LinkedIn")
    plan["channel_approvals"]={"LinkedIn":{"fingerprint":token,"batch":fp,"approved_by":"admin@launchlayer.in","approved_at":NOW.isoformat()}}
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    return table,plan

def provider(copy,scheduled=0):
    def api(path,payload=None,idempotency=None):
        if path=="platform-connections":
            return {"connections":[{"platformId":target,"tokenStatus":"expired" if channel=="Instagram" else "valid","connectionStatus":"reconnect_required" if channel=="Instagram" else "active"} for channel,target in h.PAGES.items()]}
        if path=="account-context":
            return {"context":{"features":{"publishing":True},"quotas":{"monthlyPosts":{"scope":"account","remaining":8,"connections":[]},"scheduledPosts":{"used":scheduled,"remaining":3-scheduled}}}}
        if path==h.QUEUE_PATH:
            assert payload is None and idempotency is None
            posts=[{"postGroupId":f"{n+1:024x}","status":"scheduled",
                    "scheduledTime":(NOW+timedelta(days=n+1)).isoformat(),
                    "platforms":[{"platformId":h.LINKEDIN,"platform":"linkedin","status":"scheduled"}]}
                   for n in range(scheduled)]
            return {"posts":posts,"pagination":{"page":1,"totalItems":len(posts),"hasNextPage":False}}
        if path=="create-post":
            assert payload=={"content":copy,"platforms":[h.LINKEDIN],"publishNow":True}
            assert len(idempotency)==64
            return {"postGroupId":GROUP}
        if path=="get-post/"+GROUP:
            return {"postGroupId":GROUP,"status":"published","platforms":[h.LINKEDIN],"media":[],"posts":[{"platform":"linkedin","platformId":"143744064","content":copy,"status":"published","postedId":"urn:li:share:123"}]}
        raise AssertionError(path)
    return Mock(side_effect=api)

class HawkeyeTests(unittest.TestCase):
    def test_readiness_no_write(self):
        table,plan=fixture();copy,fp=h.reviewed_copy(plan,DAY);api=provider(copy,3)
        r=h.preflight(table,DAY,NOW,api,False)
        self.assertTrue(r["channels"]["LinkedIn"]["ready"])
        self.assertFalse(r["channels"]["Instagram"]["ready"])
        self.assertEqual(r["channels"]["YouTube"]["media_status"],"RENDERED_VIDEO_REQUIRED")
        self.assertEqual(r["reviewed_draft_fingerprint"],fp)
        self.assertEqual(r["queue"]["state"],"OBSERVED")
        self.assertEqual(r["queue"]["channels"]["LinkedIn"]["scheduled_7d"],3)
        self.assertEqual(r["queue"]["channels"]["Instagram"]["scheduled_7d"],0)
        self.assertEqual([x.args for x in api.call_args_list],
                         [("platform-connections",),("account-context",),(h.QUEUE_PATH,)])
        self.assertTrue(all(not x.kwargs for x in api.call_args_list))
    def test_inventory_failure_preserves_readiness_without_write(self):
        table,plan=fixture();copy,fp=h.reviewed_copy(plan,DAY);api=provider(copy)
        original=api.side_effect
        def fail(path,*args):
            if path==h.QUEUE_PATH:raise TimeoutError()
            return original(path,*args)
        api.side_effect=fail
        r=h.preflight(table,DAY,NOW,api,False)
        self.assertEqual(r["status"],"CHECKED")
        self.assertTrue(r["channels"]["LinkedIn"]["ready"])
        self.assertEqual(r["queue"]["state"],"UNAVAILABLE")
        self.assertEqual([x.args for x in api.call_args_list],
                         [("platform-connections",),("account-context",),(h.QUEUE_PATH,)])
        self.assertTrue(all(not x.kwargs for x in api.call_args_list))
    def test_publication_exact_approval_and_no_duplicate(self):
        table,plan=fixture();copy,fp=h.reviewed_copy(plan,DAY);api=provider(copy)
        result=h.publish(table,DAY,NOW,api,True,plan['channel_approvals']['LinkedIn']['fingerprint'])
        self.assertEqual(result["status"],"PUBLISHED")
        self.assertEqual(result["campaign"],"ll-li-"+DAY)
        self.assertIn("utm_content=ll-li-"+DAY,copy)
        self.assertEqual(result["published_observed_at"],NOW.isoformat())
        self.assertEqual(h.publish(table,DAY,NOW,api,True,plan['channel_approvals']['LinkedIn']['fingerprint'])["status"],"ALREADY_RESERVED")
        self.assertEqual(sum(x.args[0]=="create-post" for x in api.call_args_list),1)
    def test_approval_and_legacy_block(self):
        for disabled,hash_ok,scheduled in [(False,True,0),(True,False,0),(True,True,3)]:
            table,plan=fixture();copy,fp=h.reviewed_copy(plan,DAY);api=provider(copy,scheduled)
            self.assertEqual(h.publish(table,DAY,NOW,api,disabled,plan['channel_approvals']['LinkedIn']['fingerprint'] if hash_ok else "wrong")["status"],"BLOCKED")
            self.assertFalse(any(x.args[0]=="create-post" for x in api.call_args_list))
    def test_uncertain_never_resubmits(self):
        table,plan=fixture();copy,fp=h.reviewed_copy(plan,DAY);api=provider(copy)
        original=api.side_effect
        def fail(path,*args):
            if path=="create-post": raise TimeoutError()
            return original(path,*args)
        api.side_effect=fail
        self.assertEqual(h.publish(table,DAY,NOW,api,True,plan['channel_approvals']['LinkedIn']['fingerprint'])["status"],"UNCERTAIN")
        self.assertEqual(h.publish(table,DAY,NOW,api,True,plan['channel_approvals']['LinkedIn']['fingerprint'])["status"],"ALREADY_RESERVED")
        self.assertEqual(sum(x.args[0]=="create-post" for x in api.call_args_list),1)
    def test_independent_pass_and_exact_owner_action(self):
        table,plan=setup()
        def partial(b,d,s):
            out=reviewer(b,d,s)
            out["channels"][1].update(outcome="REVISE",issues=["Clarify technical advice"],checks=[])
            return out
        i.run(table,DAY,START,partial,lambda _:SOURCE,lambda:END)
        m.advance(plan,NOW,lambda day,stage:m.read_result(table,day,stage))
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        token,copy,fp=m.channel_token(plan,DAY,"LinkedIn")
        self.assertEqual(h.channel_token(plan,DAY,"LinkedIn")[0],token)
        api=provider(copy);client=Mock()
        self.assertEqual(h.publish(table,DAY,NOW,api,True,token)["status"],"BLOCKED")
        body={"action":"nick_fury_approve_channel","day":DAY,"channel":"LinkedIn","fingerprint":token,"confirm":True}
        self.assertEqual(m.owner_channel_action(table,client,body,NOW)["statusCode"],200)
        client.invoke.assert_not_called()
        self.assertEqual(h.publish(table,DAY,NOW,api,True,token)["status"],"PUBLISHED")
        self.assertEqual(h.publish(table,DAY,NOW,api,True,token)["status"],"ALREADY_RESERVED")
    def test_wrong_provider_payload_not_delivered(self):
        api=provider("different")
        self.assertEqual(h.inspect(api,GROUP,"approved")["status"],"UNCERTAIN")
    def test_unreviewed_content_rejected(self):
        table,plan=fixture()
        plan["tasks"][3]["status"]="BLOCKED"
        with self.assertRaises(ValueError):
            h.reviewed_copy(plan,DAY)

if __name__=="__main__":
    unittest.main()
