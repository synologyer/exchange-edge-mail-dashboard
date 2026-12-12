"""Optional access key for the whole site: open the link once, then a cookie is used."""
import hashlib
import hmac
from urllib.parse import parse_qsl, urlencode

COOKIE = 'edge_dashboard_access'
COOKIE_SECONDS = 30 * 86400
MIN_LENGTH = 32
DENIED_PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>需要访问链接</title>
<style>body{font:15px/1.8 system-ui,sans-serif;background:#f2f5f8;color:#293747;display:grid;place-items:center;min-height:90vh;margin:0}
main{background:#fff;border:1px solid #e3e8ee;border-radius:8px;padding:30px 36px;max-width:420px;margin:16px}h1{font-size:19px;margin:0 0 8px}p{margin:0;color:#66758a}</style></head>
<body><main><h1>需要访问链接</h1><p>请使用管理员提供的完整链接打开一次，之后此浏览器 30 天内可直接访问。</p></main></body></html>'''


class AccessKey:
    def __init__(self, key):
        self.key = key.strip()
        # A key that is set but too short locks the site instead of silently leaving it open.
        self.usable = len(self.key) >= MIN_LENGTH
        # The cookie holds a derived value, so it does not reveal the key itself.
        self.cookie_value = hmac.new(self.key.encode(), b'dashboard-cookie-v1', hashlib.sha256).hexdigest()

    @property
    def enabled(self):
        return bool(self.key)

    @staticmethod
    def same(left, right):
        return hmac.compare_digest(left.encode('utf-8', 'replace'), right.encode('utf-8', 'replace'))

    def has_cookie(self, header):
        if not self.usable:
            return False
        pairs = (part.strip().partition('=') for part in (header or '').split(';'))
        return any(name == COOKIE and self.same(value, self.cookie_value) for name, _, value in pairs)

    def redeem(self, query):
        """Return the query without the key when the key in it is right, otherwise None."""
        pairs = parse_qsl(query, keep_blank_values=True)
        if self.usable and any(name == 'token' and self.same(value, self.key) for name, value in pairs):
            return urlencode([(name, value) for name, value in pairs if name != 'token'])
        return None

    def cookie(self, secure):
        return (f'{COOKIE}={self.cookie_value}; Path=/; Max-Age={COOKIE_SECONDS}; HttpOnly; SameSite=Lax'
                + ('; Secure' if secure else ''))
