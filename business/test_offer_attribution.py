import json
import shutil
import subprocess
import unittest
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit
from offer_attribution import classify
ROOT=Path(__file__).resolve().parents[1]
class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[];self.forms=[];self.scripts=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="a":self.links.append(a.get("href",""))
        if tag=="form":self.forms.append({"action":a.get("action",""),"method":a.get("method"),"forward":"data-utm-forward" in a,"fields":{}})
        if tag=="input" and self.forms and a.get("type")=="hidden" and "disabled" not in a:self.forms[-1]["fields"][a["name"]]=a.get("value","")
        if tag=="script":self.scripts.append(a)
def booking(name):
    p=Links();p.feed((ROOT/"docs"/name/"index.html").read_text())
    return p
class OfferAttributionTest(unittest.TestCase):
    def test_pages(self):
        for name,offer in (("partners","agency_partnership"),("cloud-cost-audit","cloud_cost_assessment")):
            p=booking(name)
            self.assertEqual([x for x in p.links if x.startswith("https://calendly.com/")],[])
            self.assertEqual(len(p.forms),1)
            form=p.forms[0];u=urlsplit(form["action"])
            self.assertEqual((u.scheme,u.netloc,u.path,u.query,form["method"],form["forward"]),("https","calendly.com","/launchlayer-techh/30min","","get",True))
            # No-JS default submission is the website offer booking.
            self.assertEqual(classify(form["fields"],"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"),offer)
            self.assertEqual(p.scripts,[{"src":"../offer-utm.js","defer":None}])
            self.assertIn("mailto:admin@launchlayer.in",p.links)
    def test_social_offer_utms(self):
        for source,medium in (("youtube","shorts"),("instagram","reels"),("linkedin","carousel"),("linkedin","social")):
            tags={"utm_source":source,"utm_medium":medium,"utm_campaign":"r5_offer","utm_content":"r5-cost-assessment"}
            self.assertEqual(classify(tags,"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"),"cloud_cost_assessment")
        self.assertIsNone(classify({"utm_source":"youtube","utm_medium":"cpc","utm_campaign":"r5_offer","utm_content":"r5-cost-assessment"},"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"))
        self.assertIsNone(classify({"utm_source":"tiktok","utm_medium":"social","utm_campaign":"r5_offer","utm_content":"r5-cost-assessment"},"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"))
    def test_unrelated_booking(self):
        self.assertIsNone(classify({"utm_campaign":"delivery_review"},"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"))
    @unittest.skipUnless(shutil.which("node"),"node not installed")
    def test_forwarder_allowlists_incoming_values(self):
        harness=r"""
const vm=require('vm');const fs=require('fs');
function run(search){
  const make=(name,value,disabled)=>({name,value,disabled,type:'hidden'});
  const fields={utm_source:make('utm_source','website',false),utm_medium:make('utm_medium','website',false),utm_campaign:make('utm_campaign','r5_offer',false),
    utm_content:make('utm_content','r5-cost-assessment',false),utm_term:make('utm_term','',true)};
  const form={elements:{namedItem:n=>fields[n]||null}};
  const ctx={URLSearchParams,window:{location:{search}},document:{querySelectorAll:()=>[form]}};
  vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),ctx);
  return Object.fromEntries(Object.values(fields).filter(f=>!f.disabled).map(f=>[f.name,f.value]));
}
console.log(JSON.stringify([
  run(''),
  run('?utm_source=youtube&utm_medium=shorts&utm_term=nat-gw'),
  run('?utm_source=%3Cscript%3E&utm_medium=a%22b&utm_campaign=x%20y&utm_content='+'a'.repeat(65)+'&gclid=1'),
]));
"""
        out=subprocess.run(["node","-e",harness,str(ROOT/"docs"/"offer-utm.js")],capture_output=True,text=True,timeout=20,check=True).stdout
        default,social,hostile=json.loads(out)
        base={"utm_source":"website","utm_medium":"website","utm_campaign":"r5_offer","utm_content":"r5-cost-assessment"}
        self.assertEqual(default,base)
        self.assertEqual(social,dict(base,utm_source="youtube",utm_medium="shorts",utm_term="nat-gw"))
        self.assertEqual(hostile,base)
