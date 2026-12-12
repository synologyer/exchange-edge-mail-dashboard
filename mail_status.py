"""Reads the Mailbox server's EdgeSync and health results over SFTP; runs no remote command."""
import json
import threading
import time
from datetime import datetime, timezone

from mail_health import assess, clean_text, clean_time, validate_health
from queue_snapshots import read_remote_file

MAX_BYTES = 1024 * 1024
TEXT_FIELDS = ('name', 'syncStatus', 'leaseHolder', 'failureDetail')


def validate_report(raw):
    value = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(value, dict) or value.get('schemaVersion') != 1 or value.get('status') not in ('ok', 'error'):
        raise ValueError('不支持的同步结果格式')
    results = value.get('results')
    if not isinstance(results, list) or len(results) > 50 or any(not isinstance(r, dict) for r in results):
        raise ValueError('同步结果列表格式错误')
    rows = [{**{key: clean_text(r.get(key)) for key in TEXT_FIELDS},
             'lastSynchronizedUtc': clean_time(r.get('lastSynchronizedUtc'))} for r in results]
    if any(not r['name'] or not r['syncStatus'] for r in rows) or (value['status'] == 'ok' and not rows):
        raise ValueError('同步结果缺少名称或状态')
    return {'status': value['status'], 'error': clean_text(value.get('error')),
            'collectedAt': clean_time(value.get('collectedAt'), required=True), 'results': rows,
            'health': validate_health(value.get('health'))}


class MailStatus:
    """Keeps two facts apart: can we reach Mail, and what did Exchange say about EdgeSync."""

    def __init__(self, node, password, verify, paramiko, interval=60, stale=900, backup_days=7):
        self.node, self.password, self.verify, self.paramiko = node, password, verify, paramiko
        self.interval, self.stale = max(10, interval), max(60, stale)
        self.backup_days = max(0, backup_days)
        self.lock = threading.Lock()
        self.state = {'connected': None, 'connectionError': '', 'lastConnected': '', 'fileError': '', 'report': None}

    def read_password(self, node):
        try:
            value = self.password(node)
        except OSError as exc:
            # Must not look like a missing status file on the Mail server.
            raise RuntimeError(f'无法读取 Mail 密码文件：{exc.strerror}') from exc
        if not node['user'] or not value:
            raise RuntimeError('缺少 MAIL_USERNAME 或 Mail 密码')
        return value

    def collect(self):
        file_error, report = '', None
        try:
            raw = read_remote_file(self.paramiko, self.node, self.read_password, self.verify,
                                   self.node['statusPath'], MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError('同步结果文件过大')
            report = validate_report(raw)
        except FileNotFoundError:
            file_error = '尚未找到同步结果，请在 Mail 服务器安装采集任务'
        except PermissionError:
            file_error = 'Mail 账号没有读取同步结果文件的权限'
        except (ValueError, KeyError) as exc:
            file_error = f'同步结果无法读取：{exc}'
        except Exception as exc:
            with self.lock:
                self.state.update(connected=False, connectionError=str(exc) or type(exc).__name__)
            return
        with self.lock:
            self.state.update(connected=True, connectionError='', fileError=file_error,
                              lastConnected=datetime.now(timezone.utc).isoformat())
            if report:
                self.state['report'] = report

    def start(self):
        def run():
            while True:
                self.collect()
                time.sleep(self.interval)
        if self.node['host']:
            threading.Thread(target=run, name='mail-status', daemon=True).start()

    def payload(self):
        if not self.node['host']:
            return {'status': 'unconfigured', 'host': '', 'error': '', 'lastConnected': '',
                    'health': {'status': 'unconfigured', 'problems': 0, 'collectedAt': '', 'sections': {}},
                    'edgeSync': {'status': 'unconfigured', 'error': '', 'collectedAt': '', 'results': []}}
        with self.lock:
            state = dict(self.state)
        report = state['report']
        sync = {'status': 'unknown', 'error': state['fileError'], 'collectedAt': '', 'results': []}
        health = {'status': 'unknown', 'problems': 0, 'collectedAt': '', 'sections': {}}
        if report:
            sync.update(collectedAt=report['collectedAt'], results=report['results'],
                        error=state['fileError'] or report['error'])
            age = time.time() - datetime.fromisoformat(report['collectedAt']).timestamp()
            old = age > self.stale or age < -60
            if report['health'] is None:
                health['status'] = 'outdated'
            else:
                health.update(assess(report['health'], old, self.backup_days), collectedAt=report['collectedAt'])
            if old:
                sync['status'] = 'stale'
            elif state['fileError'] or report['status'] == 'error':
                sync['status'] = 'error'
            elif all(r['syncStatus'] == 'Normal' for r in report['results']):
                sync['status'] = 'ok'
            else:
                sync['status'] = 'abnormal'
        elif state['fileError']:
            sync['status'] = 'error'
        return {'status': 'waiting' if state['connected'] is None else 'online' if state['connected'] else 'offline',
                'host': self.node['host'], 'error': state['connectionError'],
                'lastConnected': state['lastConnected'], 'edgeSync': sync, 'health': health}
