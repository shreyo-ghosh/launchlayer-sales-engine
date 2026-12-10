import unittest
from datetime import datetime,timedelta
import native_sales_tick as t

NOW=datetime.fromisoformat("2026-12-10T11:00:00+05:30")

class CRM:
    def __init__(self,activities,rev=1):self.data={"activities":activities};self.rev=rev
    def read(self):return self.data,self.rev

def act(cid,direction,hours):
    return {"contact_id":cid,"direction":direction,"at":(NOW-timedelta(hours=hours)).isoformat(),"provider_id":cid+direction+str(hours),"thread_id":"t"}

class InboundReplyQueueTests(unittest.TestCase):
    def test_latest_inbound_reply_within_a_week_needs_review(self):
        a,b,c,d="a"*64,"b"*64,"c"*64,"d"*64
        crm=CRM({"1":act(a,"OUTBOUND",50),"2":act(a,"INBOUND",3),
                 "3":act(b,"INBOUND",10),"4":act(b,"OUTBOUND",2),
                 "5":act(c,"INBOUND",24*8),
                 "6":act(d,"INBOUND",30)})
        q=t.inbound_replies(crm,NOW)
        self.assertEqual([i["ref"] for i in q],[a,d])
        self.assertTrue(all(i["kind"]=="INBOUND_REPLY" and i["priority"]==0 and i["send_authorized"] is False for i in q))

    def test_unmigrated_or_unreadable_crm_yields_no_items(self):
        self.assertEqual(t.inbound_replies(CRM({},rev=0),NOW),[])
        class Broken:
            def read(self):raise RuntimeError("denied")
        self.assertEqual(t.inbound_replies(Broken(),NOW),[])
        bad=CRM({"1":{"contact_id":"x","direction":"INBOUND","at":"2026-12-10T10:00:00"},"2":{"direction":"INBOUND"}})
        self.assertEqual(t.inbound_replies(bad,NOW),[])

if __name__=="__main__":
    unittest.main()
