import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from gateway.outbox import Outbox, utc
from gateway.http_sender import send_one


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"queue.db"
        self.rows=[dict(point_id="farm.zone.env.temp",ts=utc(),quality="good",value=21)]
        self.client=Mock()
        self.client.is_connected.return_value=True
        self.client.publish.return_value.rc=0

    def open(self,gid=None):
        box=Outbox(self.path,gid)
        self.addCleanup(box.db.close)
        return box

    def test_block_rollback(self):
        box=self.open("gw-02")
        with self.assertRaises(ValueError):
            box.add_individual(self.rows+[dict(self.rows[0],value=float("nan"))])
        self.assertEqual(box.count(),0)
        self.assertEqual(box.db.execute("SELECT count(*) FROM local_last").fetchone()[0],0)

    def test_upgrade_offline_restart(self):
        db=sqlite3.connect(self.path)
        db.execute("CREATE TABLE pending(id TEXT UNIQUE,body TEXT NOT NULL)")
        db.execute("INSERT INTO pending VALUES('old','{  \"message_id\":\"old\" }')")
        db.commit()
        db.close()
        box=self.open()
        self.client.is_connected.return_value=False
        self.assertFalse(box.deliver(self.client))
        self.client.publish.assert_not_called()
        box.db.close()
        again=self.open()
        self.assertEqual(again.next_due()[1],'{  "message_id":"old" }')

    def test_timeout_does_not_block_or_delete(self):
        box=self.open()
        first,second=box.add(self.rows),box.add(self.rows)
        original=box.next_due()[1]
        self.assertFalse(box.deliver(self.client,0))
        self.assertEqual(box.stats()["retrying"],1)
        box.db.close()
        box=self.open()
        self.assertEqual(box.next_due()[0],second)
        def ack(topic,body,qos):
            box.replies.put(json.dumps(dict(schema_version=1,message_id=json.loads(body)["message_id"])))
            return SimpleNamespace(rc=0)
        self.client.publish.side_effect=ack
        self.assertTrue(box.deliver(self.client))
        self.assertEqual(box.count(),1)
        with box.db:
            box.db.execute("UPDATE pending SET due=0")
        self.assertEqual(box.next_due()[:2],(first,original))
        self.assertTrue(box.deliver(self.client))
        self.assertEqual(box.count(),0)
        self.assertEqual(box.stats()["recovered"],1)

    def test_late_and_unexpected_acks(self):
        box=self.open()
        first=box.add(self.rows)
        box.deliver(self.client,0)
        other=box.add(self.rows)
        self.client.is_connected.return_value=False
        for mid in (other,first,first):
            box.replies.put(json.dumps(dict(schema_version=1,message_id=mid)))
        box.deliver(self.client)
        self.assertEqual(box.next_due()[0],other)
        self.assertEqual(box.stats()["recovered"],1)

    def test_publish_error(self):
        box=self.open()
        box.add(self.rows)
        self.client.publish.side_effect=OSError()
        self.assertFalse(box.deliver(self.client))
        self.assertEqual(box.count(),1)
        self.assertIsNone(box.next_due())

    def test_http_lost_ack_and_rejection(self):
        box=self.open("gw-02")
        first,second,third=[box.add(self.rows) for _ in range(3)]
        peer=Mock()
        peer.post.side_effect=[(200,dict(message_id=second)),(409,None),(200,dict(message_id=third))]
        for _ in range(3):
            send_one(box,peer)
        self.assertEqual(box.stats()["held"],1)
        self.assertEqual(box.stats()["retrying"],1)
        self.assertEqual(box.count(),2)
        self.assertEqual(json.loads(peer.post.call_args_list[0].args[1])["message_id"],first)
        with self.assertRaises(ValueError):
            self.open("gw-03")
