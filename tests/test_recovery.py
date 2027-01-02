import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gateway.edge import Edge
from gateway.http_sender import retry_after, run
from packaging_http import service


class RecoveryChecks(unittest.TestCase):
    def test_watch_only_managed(self):
        edge=Edge(None,"gw-02",{})
        edge.collected_at=edge.sent_at=0
        self.assertIsNone(edge.stalled(89))
        self.assertEqual(edge.stalled(90),75)
        edge.collected_at=170
        self.assertEqual(edge.stalled(180),76)
        with patch("gateway.edge.os._exit",side_effect=SystemExit) as stop, patch("gateway.edge.time.sleep"):
            edge.managed=False
            edge.watch()
            stop.assert_not_called()
            edge.managed=True
            edge.collected_at=-100
            with self.assertRaises(SystemExit):
                edge.watch()
            stop.assert_called_once_with(75)

    def test_restart_budget(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)
            (path/"active.json").write_text(json.dumps(dict(version="test")))
            child=Mock()
            child.wait.return_value=75
            child.poll.return_value=75
            with patch.multiple(service,ROOT=path,ACTIVE=path/"active.json",PENDING=path/"pending.json"), \
                    patch.object(service.subprocess,"Popen",side_effect=[child]*6+[KeyboardInterrupt]) as launch, \
                    patch.object(service,"time") as clock:
                clock.monotonic.side_effect=[0,1]*5+[1,601,602]
                with self.assertRaises(KeyboardInterrupt):
                    service.supervise()
                self.assertEqual([c.args[0] for c in clock.sleep.call_args_list],[10,30,60,120,300,10])
                self.assertEqual(launch.call_args.kwargs["env"]["LARIX_LAST_EXIT"],"collector")
                self.assertEqual(launch.call_args.kwargs["env"]["LARIX_RESTART_COUNT"],"1")

    def test_retry_and_auth_block(self):
        self.assertEqual([retry_after(0,i) for i in range(1,8)],[2,4,8,16,32,60,60])
        agent=Mock(period=60)
        agent.edge=Edge(None,"gw-02",{})
        agent.status.return_value={}
        endpoint=Mock()
        endpoint.post.side_effect=[(403,None),(0,None),(200,{})]
        box=Mock()
        box.stats.return_value={}
        with patch("gateway.http_sender.time") as clock, \
                patch("gateway.http_sender.send_one",side_effect=KeyboardInterrupt) as send:
            clock.monotonic.side_effect=lambda:sum(c.args[0] for c in clock.sleep.call_args_list)
            with self.assertRaises(KeyboardInterrupt):
                run(box,endpoint,agent)
            self.assertEqual(endpoint.post.call_count,3)
            self.assertEqual(clock.sleep.call_args_list[0].args[0],60)
            self.assertEqual(agent.edge.reconnections,1)
            send.assert_called_once()
