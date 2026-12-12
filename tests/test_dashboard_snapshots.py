import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault('COMPANY_DOMAIN', 'company.example')
os.environ.setdefault('TRUSTED_EXCHANGE_IP', '192.0.2.10')

import app

FIELDS = ('date-time,client-ip,event-id,message-id,network-message-id,recipient-address,'
          'message-subject,sender-address,directionality')


class DashboardSnapshotTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'logs'
        self.log = self.root / 'MessageTracking' / 'MSGTRK-test.log'
        self.log.parent.mkdir(parents=True)
        self.database = Path(temp.name) / 'dashboard.db'
        self.node = {'name': 'mx1', 'host': '192.0.2.11', 'localRoot': self.root}
        for name, value in (('DATABASE_PATH', self.database), ('EDGE_NODES', [self.node]),
                            ('LOG_ROOTS', [self.root]), ('CACHE_SECONDS', 0)):
            patcher = mock.patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        mock.patch.object(app, 'sync_sftp_logs', self.sync_ok).start()
        self.addCleanup(mock.patch.stopall)
        app._cache.clear()
        app._sync_state.clear()

    def sync_ok(self):
        app._sync_state['mx1'].update(lastSuccess=time.time(), lastError='')

    def sync_failed(self):
        app._sync_state['mx1']['lastError'] = 'connection refused'
        raise RuntimeError('connection refused')

    def write_mail(self, stamp):
        self.log.write_text(f'#Fields: {FIELDS}\n{stamp.isoformat()},198.51.100.20,RECEIVE,<in@example>,net-in,'
                            'user@company.example,Hello,user@example.org,Incoming\n', encoding='utf-8')

    def age_snapshots(self, seconds):
        stamp = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        with sqlite3.connect(self.database) as connection:
            connection.execute('UPDATE dashboard_snapshots SET generated_at=?', (stamp,))

    def expire_mail(self):
        """Index one mail inside the 24h window, then let it slide out with no log change."""
        self.write_mail(datetime.now(timezone.utc) - timedelta(hours=24) + timedelta(seconds=2))
        app.background_index_once()
        self.assertEqual(app.dashboard(1)['counts']['inbound'], 1)
        time.sleep(2.1)
        self.age_snapshots(app.SNAPSHOT_MAX_AGE_SECONDS + 1)

    def test_window_slides_without_new_logs(self):
        self.expire_mail()
        app.background_index_once()
        self.assertEqual(app._index_state['changed'], 0)
        self.assertEqual(app.dashboard(1)['counts']['inbound'], 0)
        self.assertEqual(app.dashboard(7)['counts']['inbound'], 1)

    def test_window_slides_while_sync_fails(self):
        self.expire_mail()
        with mock.patch.object(app, 'sync_sftp_logs', self.sync_failed):
            app.background_index_once()
        result = app.dashboard(1)
        self.assertEqual(result['counts']['inbound'], 0)
        self.assertEqual(result['index']['lastError'], 'connection refused')

    def test_sync_status_is_live_between_rebuilds(self):
        self.write_mail(datetime.now(timezone.utc) - timedelta(hours=1))
        app.background_index_once()
        self.assertTrue(app.dashboard(1)['sync']['nodes'][0]['online'])
        later = int(time.time()) + 60
        app._sync_state['mx1']['lastSuccess'] = later
        sync = app.dashboard(1)['sync']
        self.assertEqual(datetime.fromisoformat(sync['lastSuccess']).timestamp(), later)
        self.assertTrue(sync['newestRecord'])
        app._sync_state['mx1']['lastError'] = 'connection refused'
        self.assertFalse(app.dashboard(1)['sync']['nodes'][0]['online'])

    def test_refused_connection_marks_node_offline(self):
        self.write_mail(datetime.now(timezone.utc) - timedelta(hours=1))
        app.background_index_once()
        self.assertTrue(app.dashboard(1)['sync']['nodes'][0]['online'])
        app._sync_state['mx1']['lastSuccess'] = time.time() - 3600
        self.node.update(port=22, user='reader', password='x', passwordFile='', fingerprint='', root='/logs')
        fake = mock.Mock()
        fake.Transport.side_effect = OSError('connection refused')
        with mock.patch.object(app, 'paramiko', fake), self.assertRaises(OSError):
            app.sync_sftp_node(self.node)
        node = app.dashboard(1)['sync']['nodes'][0]
        self.assertFalse(node['online'])
        self.assertEqual(node['lastError'], 'connection refused')

    def test_fresh_snapshot_is_not_rebuilt(self):
        self.write_mail(datetime.now(timezone.utc) - timedelta(hours=1))
        app.background_index_once()
        with mock.patch.object(app, 'analyze_dashboard') as analyze:
            app.background_index_once()
        analyze.assert_not_called()


if __name__ == '__main__':
    unittest.main()
