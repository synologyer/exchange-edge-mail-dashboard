import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import mail_status
from mail_health import assess, validate_health
from mail_status import MailStatus

NOW = datetime.now(timezone.utc)


def ago(**delta):
    return (NOW - timedelta(**delta)).isoformat()


def healthy():
    return {
        'services': [{'role': '邮箱服务器角色', 'running': True, 'notRunning': []}],
        'databases': [{'name': 'DB01', 'server': 'MAIL', 'mounted': True, 'recovery': False, 'size': '10 GB',
                       'lastFullBackup': ago(days=1), 'lastIncrementalBackup': ''}],
        'disks': [{'name': 'C:', 'label': '', 'freeBytes': 50, 'sizeBytes': 100}],
        'queues': [{'identity': 'MAIL\\1', 'status': 'Ready', 'deliveryType': 'SmtpDeliveryToMailbox',
                    'nextHopDomain': 'db01', 'messageCount': 0, 'lastError': ''}],
        'certificates': [{'subject': 'CN=mail.company.example', 'friendlyName': '', 'services': 'IIS, SMTP',
                          'notAfter': ago(days=-90)}],
    }


def raw(**sections):
    return {name: {'status': 'ok', 'error': '', 'items': items} for name, items in {**healthy(), **sections}.items()}


class MailHealthTest(unittest.TestCase):
    def level(self, name, stale=False, backup_days=7, **changes):
        row = {**healthy()[name][0], **changes}
        result = assess(validate_health(raw(**{name: [row]})), stale, backup_days, NOW)
        self.assertEqual(result['status'], result['sections'][name]['level'])
        return result['status']

    def test_healthy_server(self):
        result = assess(validate_health(raw()), False, 7, NOW)
        self.assertEqual((result['status'], result['problems']), ('ok', 0))
        self.assertEqual(assess(validate_health(raw(queues=[])), False, 7, NOW)['status'], 'ok')

    def test_rules(self):
        for expected, name, changes in (
                ('bad', 'services', {'running': False, 'notRunning': ['MSExchangeTransport']}),
                ('bad', 'databases', {'mounted': False}),
                ('ok', 'databases', {'mounted': False, 'recovery': True}),
                ('warn', 'databases', {'lastFullBackup': ''}),
                ('warn', 'databases', {'lastFullBackup': ago(days=8)}),
                ('warn', 'disks', {'freeBytes': 14}), ('bad', 'disks', {'freeBytes': 4}),
                ('warn', 'queues', {'status': 'Retry', 'messageCount': 3}),
                ('ok', 'queues', {'status': 'Retry', 'messageCount': 0}),
                ('ok', 'queues', {'status': 'Retry', 'messageCount': 3, 'deliveryType': 'ShadowRedundancy'}),
                ('warn', 'certificates', {'notAfter': ago(days=-29)}),
                ('bad', 'certificates', {'notAfter': ago(days=1)}),
                ('ok', 'certificates', {'notAfter': ago(days=1), 'services': 'None'}),
                ('error', 'certificates', {'notAfter': ''})):
            with self.subTest(name=name, changes=changes):
                self.assertEqual(self.level(name, **changes), expected)
        self.assertEqual(self.level('databases', backup_days=0, lastFullBackup=''), 'ok')

    def test_failed_or_empty_check_is_not_healthy(self):
        value = raw()
        value['disks'] = {'status': 'error', 'error': 'access denied', 'items': []}
        result = assess(validate_health(value), False, 7, NOW)
        self.assertEqual((result['status'], result['sections']['disks']['error']), ('error', 'access denied'))
        self.assertEqual(result['sections']['services']['level'], 'ok')
        self.assertEqual(assess(validate_health(raw(databases=[])), False, 7, NOW)['status'], 'error')

    def test_malformed_section_does_not_hide_others(self):
        for broken in (None, [], {'status': 'ok', 'items': 'x'}, {'status': 'ok', 'items': [{'name': 'C:'}]},
                       {'status': 'ok', 'items': [None]}):
            value = raw()
            value['disks'] = broken
            result = assess(validate_health(value), False, 7, NOW)
            self.assertEqual(result['sections']['disks']['level'], 'error')
            self.assertEqual(result['sections']['databases']['level'], 'ok')

    def test_stale_result_is_never_healthy(self):
        result = assess(validate_health(raw()), True, 7, NOW)
        self.assertEqual({result['status']} | {s['level'] for s in result['sections'].values()}, {'stale'})

    def test_old_collector_still_reports_edge_sync(self):
        node = {'host': '192.0.2.10', 'port': 22, 'user': 'reader', 'fingerprint': '', 'statusPath': '/x.json'}
        mail = MailStatus(node, lambda n: 'secret', None, None)
        report = {'schemaVersion': 1, 'collectedAt': NOW.isoformat(), 'status': 'ok', 'error': '',
                  'results': [{'name': 'mx', 'syncStatus': 'Normal'}]}
        for health, expected in ((None, 'outdated'), (raw(), 'ok')):
            if health:
                report['health'] = health
            with mock.patch.object(mail_status, 'read_remote_file', return_value=json.dumps(report).encode()):
                mail.collect()
            payload = mail.payload()
            self.assertEqual((payload['edgeSync']['status'], payload['health']['status']), ('ok', expected))


if __name__ == '__main__':
    unittest.main()
