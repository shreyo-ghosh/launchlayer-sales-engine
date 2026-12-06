import io
import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from src import gemini_week as g


class Batch(unittest.TestCase):
    def test_private_batch(self):
        db, aws = MagicMock(), MagicMock()
        db.get_item.return_value = {}
        aws.client.return_value.get_parameter.return_value = dict(Parameter=dict(Type='SecureString', Value='dummy'))
        drafts = [dict(title='Hook', copy='Caption', cards=['Line']*n) for n in [0,4,4,0]]
        response = dict(candidates=[dict(content=dict(parts=[dict(text=json.dumps(drafts))]))])
        with patch.object(g.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as send:
            self.assertEqual(g.prepare(db,datetime(2026,12,10),aws)[0],200)
            row = db.put_item.call_args.kwargs['Item']
            self.assertEqual(row['pk'],g.KEY['pk'])
            self.assertNotIn('dummy',str(row))
            self.assertNotIn('dummy',send.call_args.args[0].full_url)
            db.get_item.return_value = dict(Item=row)
            self.assertEqual(g.prepare(db,datetime(2026,12,11),aws)[1]['status'],'already prepared')
            self.assertEqual(g.prepare(db,datetime(2026,12,14),aws)[0],403)
            send.assert_called_once()

    def test_refuse_invalid(self):
        for raw in ['[]', json.dumps([dict(title='Hook',copy='https://example.org',cards=[])]*4)]:
            with self.assertRaises(ValueError):
                g.validate(raw)
        db, aws = MagicMock(), MagicMock()
        for old in [dict(attempts=3),dict(pending=True)]:
            db.get_item.return_value = dict(Item=old)
            self.assertEqual(g.prepare(db,datetime(2026,12,10),aws)[0],409)
        aws.client.assert_not_called()
