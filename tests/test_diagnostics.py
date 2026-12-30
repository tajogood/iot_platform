"""Run with python -m unittest discover -s tests -p test_diagnostics.py."""
import unittest
from unittest.mock import patch
from fastapi import HTTPException, Response
from server.monitor import diagnostics
from transport import SITE


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        db = patch('server.monitor.connect')
        self.addCleanup(db.stop)
        self.query = db.start().return_value.__enter__.return_value.execute
        self.response = Response()

    def test_requires_target(self):
        with self.assertRaises(HTTPException) as exc:
            diagnostics(self.response)
        self.assertEqual(exc.exception.status_code, 422)
        self.query.assert_not_called()

    def test_mismatched_gateway(self):
        self.query.return_value.fetchone.return_value = {'spec': {'gateway_id': 'gw-02'}}
        with self.assertRaises(HTTPException) as exc:
            diagnostics(self.response, 'farm.one.env.temp', 'gw-03')
        self.assertEqual(exc.exception.status_code, 404)
        self.assertEqual(self.query.call_count, 1)

    def test_direct_sensor_scope(self):
        pid = 'farm.one.env.temp'
        self.query.return_value.fetchone.return_value = {'spec': {'gateway_id': '_direct'}}
        self.query.return_value.fetchall.return_value = []
        data = diagnostics(self.response, pid)
        self.assertEqual(data['history'], [])
        self.assertEqual(self.response.headers['cache-control'], 'no-store')
        for call in self.query.call_args_list:
            self.assertEqual(call.args[1][0], SITE)
        self.assertEqual(self.query.call_args_list[2].args[1], (SITE, pid, ['direct']))
        self.assertEqual(self.query.call_args_list[-1].args[1], (SITE, [pid]))

    def test_empty_gateway(self):
        self.query.return_value.fetchone.return_value = {'ok': 1}
        self.query.return_value.fetchall.return_value = []
        data = diagnostics(self.response, gateway_id='gw-02')
        self.assertIsNone(data['point'])
        self.assertEqual(data['history'], [])
        self.assertEqual(self.query.call_args_list[-1].args[1], (SITE, ['gateway:gw-02']))
