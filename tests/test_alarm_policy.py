import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock
from server.alarm_policy import Policy, decide, evaluate_policies

config = dict(name="온습도", level="경고", hold=30, repeat=5, mode="all",
              terms=[dict(pid="a",op="gt",value=20), dict(pid="b",op="lt",value=60)])


class AlarmPolicyTests(unittest.TestCase):
    def test_all(self):
        self.assertTrue(decide(config,dict(a=21,b=59)))
        self.assertFalse(decide(config,dict(a=20)))
        self.assertIsNone(decide(config,dict(a=21)))

    def test_any(self):
        rule = dict(config,mode="any")
        self.assertTrue(decide(rule,dict(b=59)))
        self.assertFalse(decide(rule,dict(a=20,b=60)))
        self.assertIsNone(decide(rule,dict(b=60)))

    def test_bounds(self):
        Policy(**config)
        for invalid in (dict(repeat=-1),dict(hold=86401),dict(terms=[]),dict(name="  ")):
            with self.assertRaises(ValueError):
                Policy(**{**config,**invalid})

    def test_hold_and_stale(self):
        now=datetime.now(timezone.utc)
        points={k:dict(state="operating",effective_at=now-timedelta(hours=1),spec=dict(interval_s=5)) for k in "ab"}
        for elapsed,age,expected in [(29,0,0),(30,0,1),(30,16,0)]:
            db,signal=MagicMock(),MagicMock()
            policy=dict(config=config,id=1,since_ts=now-timedelta(seconds=elapsed))
            rows=[dict(pid=k,ts=now-timedelta(seconds=age),value=40,quality="good") for k in points]
            db.execute.side_effect=[MagicMock(fetchall=lambda:[policy]),MagicMock(fetchall=lambda:rows),None]
            evaluate_policies(db,now,points,signal)
            self.assertEqual(signal.call_count,expected)
            if expected:
                self.assertIs(signal.call_args.args[3],True)
            if age:
                self.assertEqual(db.execute.call_args.args[1],(None,1))
