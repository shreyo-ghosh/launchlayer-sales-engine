import unittest
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit,parse_qs
from offer_attribution import classify
class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=="a":self.links.append(dict(attrs).get("href",""))
class OfferAttributionTest(unittest.TestCase):
    def test_pages(self):
        root=Path(__file__).resolve().parents[1]
        for name,offer in (("partners","agency_partnership"),("cloud-cost-audit","cloud_cost_assessment")):
            p=Links();p.feed((root/"docs"/name/"index.html").read_text())
            links=[x for x in p.links if x.startswith("https://calendly.com/")]
            self.assertEqual(len(links),1)
            u=urlsplit(links[0]);self.assertEqual(u.netloc,"calendly.com");self.assertEqual(u.path,"/launchlayer-techh/30min")
            tags={k:v[0] for k,v in parse_qs(u.query).items()}
            self.assertEqual(classify(tags,"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"),offer)
            self.assertIn("mailto:admin@launchlayer.in",p.links)
    def test_unrelated_booking(self):
        self.assertIsNone(classify({"utm_campaign":"delivery_review"},"2026-12-08T10:00:00Z","2026-12-08T11:00:00Z"))
