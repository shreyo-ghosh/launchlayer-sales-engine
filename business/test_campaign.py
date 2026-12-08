import unittest
from campaign import booking_link
class CampaignTest(unittest.TestCase):
    def test_link(self):
        self.assertIn("utm_content=agency-pilot",booking_link("linkedin","agency-pilot"))
        with self.assertRaises(ValueError): booking_link("personal","agency-pilot")
        with self.assertRaises(ValueError): booking_link("linkedin","a&b")
