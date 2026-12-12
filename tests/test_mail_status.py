import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import mail_status
from mail_status import MailStatus


def report(status='Normal', minutes_old=0, **extra):
    stamp = datetime.now(timezone.utc) - timedelta(minutes=minutes_old)
    return {'schemaVersion': 1, 'collectedAt': stamp.isoformat(), 'status': 'ok', 'error': '',
            'results': [{'name': 'mx', 'syncStatus': status, 'lastSynchronizedUtc': '2026-12-12T15:02:10.0000000Z',
                         'leaseHolder': 'MAIL', 'failureDetail': ''}], **extra}


class MailStatusTest(unittest.TestCase):
    def setUp(self):
        self.node = {'host': '192.0.2.10', 'port': 22, 'user': 'reader', 'fingerprint': '', 'statusPath': '/x.json'}
        self.mail = MailStatus(self.node, lambda node: 'secret', None, None)

    def collect(self, outcome):
        if isinstance(outcome, dict):
            outcome = json.dumps(outcome).encode()
        effect = {'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome}
        with mock.patch.object(mail_status, 'read_remote_file', **effect):
            self.mail.collect()
        result = self.mail.payload()
        return result['status'], result['edgeSync']['status']

    def test_normal_result(self):
        self.assertEqual(self.mail.payload()['status'], 'waiting')
        self.assertEqual(self.collect(b'\xef\xbb\xbf' + json.dumps(report()).encode()), ('online', 'ok'))
        self.assertEqual(self.mail.payload()['edgeSync']['results'][0]['lastSynchronizedUtc'],
                         '2026-12-12T15:02:10+00:00')

    def test_failed_sync_is_not_shown_as_normal(self):
        self.assertEqual(self.collect(report('Failed')), ('online', 'abnormal'))
        self.assertEqual(self.collect({**report(), 'status': 'error', 'error': 'denied', 'results': []}),
                         ('online', 'error'))
        self.assertEqual(self.mail.payload()['edgeSync']['error'], 'denied')

    def test_old_result_is_stale(self):
        self.assertEqual(self.collect(report(minutes_old=16)), ('online', 'stale'))

    def test_connection_failure_is_separate_from_sync_result(self):
        self.assertEqual(self.collect(OSError('connection refused')), ('offline', 'unknown'))
        self.collect(report())
        self.assertEqual(self.collect(OSError('connection refused')), ('offline', 'ok'))
        self.assertEqual(self.collect(report()), ('online', 'ok'))
        self.assertEqual(self.mail.payload()['error'], '')

    def test_reachable_mail_without_usable_file(self):
        for problem in (FileNotFoundError(), PermissionError(), b'{broken', b'[]', {**report(), 'results': []},
                        {**report(), 'collectedAt': ''}):
            self.assertEqual(self.collect(problem), ('online', 'error'))

    def test_missing_password_file_is_a_connection_problem(self):
        def missing(node):
            raise FileNotFoundError(2, 'No such file')
        self.mail.password = missing
        with mock.patch.object(mail_status, 'read_remote_file', lambda p, node, password, *rest: password(node)):
            self.mail.collect()
        self.assertEqual(self.mail.payload()['status'], 'offline')
        self.assertIn('密码文件', self.mail.payload()['error'])

    def test_unconfigured(self):
        self.node['host'] = ''
        self.assertEqual(self.mail.payload()['edgeSync']['status'], 'unconfigured')


if __name__ == '__main__':
    unittest.main()
