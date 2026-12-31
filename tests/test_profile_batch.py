import unittest
from unittest.mock import patch
from fastapi import Response
from server import profiles as api


class ProfileBatchTests(unittest.TestCase):
    def setUp(self):
        self.profile = api.Profile(manufacturer='Example', model='TH', protocol='http', interval_s=60,
            metrics=[dict(code='temp', label='온도', unit='degC', path='temp'),
                     dict(code='rh', label='습도', unit='%', path='rh', register=1)])
        self.rows = [dict(prefix=f'farm.house{i}.env', name=f'{i}동') for i in (1, 2)]
        connection = patch.object(api, 'connect')
        self.addCleanup(connection.stop)
        self.db = connection.start().return_value.__enter__.return_value
        self.db.execute.return_value.fetchone.return_value = None
        loader = patch.object(api, 'profile_for_deploy', return_value=self.profile)
        loader.start()
        self.addCleanup(loader.stop)
        save = patch.object(api, 'record', return_value={})
        self.addCleanup(save.stop)
        self.record = save.start()

    def submit(self, commit=True):
        return api.batch(1, api.DeploymentList(revision=1, items=self.rows, commit=commit), Response(), 'admin')

    def test_preview_and_commit(self):
        preview=self.submit(False)
        self.assertEqual(preview, dict(count=4, errors=[], keys={}, registered=False))
        self.record.assert_not_called()
        saved=self.submit()
        self.assertTrue(saved['registered'])
        self.assertEqual(len(set(saved['keys'].values())), 2)
        self.assertEqual(self.record.call_count, 4)

    def test_duplicate_aborts_entire_batch(self):
        self.rows[1]['prefix']=self.rows[0]['prefix']
        result=self.submit()
        self.assertIn('2행',result['errors'][0])
        self.assertFalse(result['registered'])
        self.assertFalse(result['keys'])
        self.record.assert_not_called()

    def test_modbus_overlap(self):
        self.profile.protocol='modbus'
        self.assertIn('2행',self.submit()['errors'][0])
        self.record.assert_not_called()
        self.rows[1]['address']=16
        self.assertTrue(self.submit()['registered'])

    def test_mqtt_wildcard(self):
        self.profile.protocol='mqtt'
        for r in self.rows:
            r['topic']='demo/#'
        self.assertEqual(len(self.submit()['errors']),2)
        self.record.assert_not_called()

    def test_invalid_row(self):
        self.rows[0]['prefix']='bad'
        self.assertIn('1행',self.submit()['errors'][0])
        self.record.assert_not_called()
