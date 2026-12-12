"""Validates the Mail health checks and decides what needs attention."""
from datetime import datetime, timezone

CERT_WARN_DAYS = 30
DISK_WARN_PERCENT, DISK_BAD_PERCENT = 15, 5
MAX_ITEMS = 500
RANK = {'ok': 0, 'warn': 1, 'error': 2, 'bad': 3}
# Field kinds: text, time, flag, number, list.
FIELDS = {
    'services': {'role': 'text', 'running': 'flag', 'notRunning': 'list'},
    'databases': {'name': 'text', 'server': 'text', 'mounted': 'flag', 'recovery': 'flag', 'size': 'text',
                  'lastFullBackup': 'time', 'lastIncrementalBackup': 'time'},
    'disks': {'name': 'text', 'label': 'text', 'freeBytes': 'number', 'sizeBytes': 'number'},
    'queues': {'identity': 'text', 'status': 'text', 'deliveryType': 'text', 'nextHopDomain': 'text',
               'messageCount': 'number', 'lastError': 'text'},
    'certificates': {'subject': 'text', 'friendlyName': 'text', 'services': 'text', 'notAfter': 'time'},
}


def clean_text(value, limit=2000):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('字段必须是文本')
    return value.strip()[:limit]


def clean_time(value, required=False):
    value = clean_text(value, 64)
    if not value and not required:
        return ''
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('时间必须包含时区')
    return stamp.astimezone(timezone.utc).isoformat()


def clean_field(kind, value):
    if kind == 'text':
        return clean_text(value)
    if kind == 'time':
        return clean_time(value)
    if kind == 'flag' and type(value) is bool:
        return value
    if kind == 'number' and type(value) is int and value >= 0:
        return value
    if kind == 'list' and isinstance(value, list) and len(value) <= 200:
        return [clean_text(entry, 200) for entry in value]
    raise ValueError('字段类型错误')


def validate_health(value):
    """Return clean sections, or None when the collector on Mail predates these checks."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('健康检查格式错误')
    sections = {}
    for name, fields in FIELDS.items():
        try:
            section = value[name]
            if section['status'] not in ('ok', 'error') or len(section['items']) > MAX_ITEMS:
                raise ValueError('状态或数量错误')
            sections[name] = {'error': clean_text(section.get('error')) or
                              ('检查失败' if section['status'] == 'error' else ''),
                              'items': [{key: clean_field(kind, row[key]) for key, kind in fields.items()}
                                        for row in section['items']]}
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            # A bad section must not hide the other checks or the EdgeSync result.
            sections[name] = {'error': f'结果格式错误：{exc}', 'items': []}
    return sections


def days_until(stamp, now):
    return (datetime.fromisoformat(stamp) - now).total_seconds() / 86400


def judge(name, row, now, backup_days):
    if name == 'services':
        return ('ok', '') if row['running'] else ('bad', '未运行：' + ('、'.join(row['notRunning']) or '未知服务'))
    if name == 'databases':
        if row['recovery']:
            return 'ok', '恢复数据库，不检查'
        if not row['mounted']:
            return 'bad', '数据库未挂载'
        if backup_days:
            if not row['lastFullBackup']:
                return 'warn', '没有完整备份记录'
            age = -days_until(row['lastFullBackup'], now)
            if age > backup_days:
                return 'warn', f'已 {int(age)} 天没有完整备份'
        return 'ok', ''
    if name == 'disks':
        percent = row['freeBytes'] * 100 / row['sizeBytes'] if row['sizeBytes'] else 0
        row['freePercent'] = round(percent, 1)
        return (('bad', '空间严重不足') if percent < DISK_BAD_PERCENT else
                ('warn', '剩余空间偏少') if percent < DISK_WARN_PERCENT else ('ok', ''))
    if name == 'queues':
        # Shadow queues keep copies of delivered mail by design.
        if row['messageCount'] and row['deliveryType'] != 'ShadowRedundancy':
            if row['status'] == 'Retry':
                return 'warn', row['lastError'] or '正在等待重试'
            if row['status'] == 'Suspended':
                return 'warn', '队列已暂停'
        return 'ok', ''
    if not row['services'] or row['services'] == 'None':
        return 'ok', '未分配给 Exchange 服务'
    if not row['notAfter']:
        return 'error', '无法读取到期时间'
    left = days_until(row['notAfter'], now)
    row['daysLeft'] = int(left)
    return (('bad', '已过期') if left < 0 else
            ('warn', f'还有 {int(left)} 天到期') if left <= CERT_WARN_DAYS else ('ok', ''))


def assess(sections, stale, backup_days, now=None):
    """Add a status to every row and section. Old data is never presented as healthy."""
    now = now or datetime.now(timezone.utc)
    result, problems = {}, 0
    for name, section in sections.items():
        rows = []
        for source in section['items']:
            row = dict(source)
            row['level'], row['note'] = judge(name, row, now, backup_days)
            problems += row['level'] != 'ok'
            if stale:
                row['level'] = 'stale'
            rows.append(row)
        # Every Mailbox server has services, disks, a database and certificates; nothing listed means no answer.
        error = section['error'] or ('没有返回任何结果' if not rows and name != 'queues' else '')
        problems += bool(error)
        level = 'stale' if stale else max(['error' if error else 'ok'] + [r['level'] for r in rows], key=RANK.get)
        result[name] = {'level': level, 'error': error, 'items': rows}
    level = 'stale' if stale else max((s['level'] for s in result.values()), key=RANK.get)
    return {'status': level, 'problems': problems, 'sections': result}
