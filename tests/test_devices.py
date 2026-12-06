import json
import sys
import unittest
from unittest.mock import MagicMock, patch
from src import friday_cloud as f


class Devices(unittest.TestCase):
    def test_lifecycle(self):
        key = 'a' * 43
        db = {}
        aws = MagicMock()
        table = aws.resource.return_value.Table.return_value
        table.put_item.side_effect = lambda Item: db.update({Item['pk']: Item})
        table.get_item.side_effect = lambda Key, ConsistentRead: {'Item': db.get(Key['pk'], {})}

        def call(token, action):
            return f.handler(dict(requestContext={}, headers={'authorization': 'Bearer '+token},
                                  body=json.dumps(dict(action=action))), None)

        with patch.dict(sys.modules, boto3=aws), patch.dict(
                f.os.environ, TABLE='mock', ACCESS_HASH=f.hashlib.sha256(key.encode()).hexdigest()):
            self.assertEqual(call('wrong', 'remember')['statusCode'], 401)
            def issue():
                return json.loads(call(key, 'remember')['body'])['token']
            first, second = issue(), issue()
            self.assertNotIn(first, str(db))
            self.assertEqual(call(first, 'status')['statusCode'], 200)
            self.assertEqual(call(first, 'remember')['statusCode'], 403)
            self.assertEqual(call(first, 'forget')['statusCode'], 200)
            self.assertEqual(call(first, 'status')['statusCode'], 401)
            self.assertEqual(call(second, 'status')['statusCode'], 200)
            with patch.dict(f.os.environ, ACCESS_HASH='0'*64):
                self.assertEqual(call(second, 'status')['statusCode'], 401)
            db[f.device_key(second)['pk']]['expires'] = 1
            self.assertEqual(call(second, 'status')['statusCode'], 401)
