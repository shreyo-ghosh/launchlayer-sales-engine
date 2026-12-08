import unittest
from deal_review import queue,quote
class DealReviewTest(unittest.TestCase):
    def test_queue(self):
        data={"companies":{"c":{"name":"Example"}},"deals":{"d":{"company_id":"c","stage":"DISCOVERY","currency":"INR","amount":None}}}
        self.assertEqual(queue(data)[0]["next_action"],"REVIEW_SCOPE")
        with self.assertRaises(ValueError):quote(data,{})
