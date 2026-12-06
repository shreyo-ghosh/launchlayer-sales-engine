from datetime import datetime
import json
import unittest
from unittest.mock import MagicMock
from src import friday_voice as voice


class Voice(unittest.TestCase):
    def test_cost_gate(self):
        for actual, forecast, expected in [('0','0',True), ('2','0',False), ('1','2.01',False)]:
            spend = {'ActualSpend': dict(Unit='USD', Amount=actual),
                     'ForecastedSpend': dict(Unit='USD', Amount=forecast)}
            self.assertEqual(voice.allowed({'CalculatedSpend': spend}), expected)
        with self.assertRaises(KeyError):
            voice.allowed({'CalculatedSpend': {}})

    def test_quota(self):
        db = MagicMock()
        now = datetime(2026,12,7)
        for n, today, day, ok in [(300,0,6,False),(24,20,7,False),(299,20,6,True)]:
            db.get_item.return_value = dict(Item=dict(calls=n, today=today, day=f'2026-12-{day:02}'))
            result = voice.reserve(db, now)
            self.assertEqual(result is not None, ok)
        db.put_item.assert_called_once()
        self.assertEqual(result, {'daily':19,'monthly':0})
        self.assertIn('ConditionExpression', db.put_item.call_args.kwargs)

    def test_model_cannot_authorize_writes(self):
        obj = dict(agent='Vision',channel='LinkedIn',focus='cloud cost',answer='Review',action='publish')
        result = voice.parse(json.dumps(obj), ['Vision'])
        self.assertEqual(result['proposal']['message'],'focus cloud cost')
        self.assertNotIn('action',result)
        for key, value in [('agent','Unknown'),('focus','publish'),('channel','personal')]:
            self.assertEqual(voice.parse(json.dumps({**obj,key:value}),['Vision']),{'answer':'Review'})
