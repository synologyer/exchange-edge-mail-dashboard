import contextlib
import http.client
import io
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

os.environ.setdefault('COMPANY_DOMAIN', 'company.example')
os.environ.setdefault('TRUSTED_EXCHANGE_IP', '192.0.2.10')

import app
from access import AccessKey

KEY = '0123456789abcdef' * 4
PATHS = ('/', '/index.html', '/console.js', '/api/dashboard?days=1', '/api/logs?days=1', '/api/log-detail?id=1',
         '/api/events?days=1', '/api/queues', '//api/queues', '/api/health/../queues', '/%61pi/queues', '/missing')


class AccessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(app, 'DATABASE_PATH', Path(temp.name) / 'dashboard.db').start()
        node = {'name': 'mx1', 'host': '', 'localRoot': Path(temp.name)}
        mock.patch.object(app, 'EDGE_NODES', [node]).start()
        app._cache.clear()
        self.use(KEY)
        self.log = io.StringIO()
        redirect = contextlib.redirect_stdout(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.port = server.server_port
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def use(self, key):
        mock.patch.object(app, 'access_key', AccessKey(key)).start()

    def get(self, path, method='GET', **headers):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, headers={name.replace('_', '-'): value for name, value in headers.items()})
        response = connection.getresponse()
        return response.status, response.headers, response.read().decode()

    def test_nothing_is_served_without_the_key(self):
        for path in PATHS:
            for method in ('GET', 'HEAD'):
                for cookie in ('', 'edge_dashboard_access=', f'edge_dashboard_access={KEY}', 'other=1'):
                    with self.subTest(path=path, method=method, cookie=cookie):
                        status, _, body = self.get(path, method, Cookie=cookie)
                        self.assertEqual(status, 401)
                        self.assertNotIn('company.example', body)

    def test_link_sets_cookie_and_removes_key_from_address(self):
        status, headers, _ = self.get(f'/?token={KEY}&days=7', X_Forwarded_Proto='https')
        self.assertEqual((status, headers['Location']), (303, '/?days=7'))
        cookie = headers['Set-Cookie']
        self.assertNotIn(KEY, cookie)
        for flag in ('HttpOnly', 'SameSite=Lax', 'Secure'):
            self.assertIn(flag, cookie)
        session = 'sl-session=abc; ' + cookie.split(';')[0]
        self.assertEqual(self.get('/', Cookie=session)[0], 200)
        self.assertEqual(self.get('/api/dashboard?days=1', Cookie=session)[0], 200)
        self.use('f' * 64)
        self.assertEqual(self.get('/', Cookie=session)[0], 401)

    def test_wrong_key_and_open_redirect(self):
        for query in ('token=', 'token=wrong', f'token={KEY}x', f'Token={KEY}'):
            self.assertEqual(self.get('/?' + query)[0], 401)
        for path in (f'//evil.example/a?token={KEY}', f'/\\evil.example?token={KEY}', f'///evil.example?token={KEY}'):
            location = self.get(path)[1]['Location']
            self.assertTrue(location.startswith('/') and location[1:2] not in ('/', '\\'), location)

    def test_health_check_works_without_details(self):
        status, _, body = self.get('/api/health')
        self.assertEqual((status, body), (200, '{"status": "ok"}'))

    def test_key_is_not_logged(self):
        self.get(f'/?token={KEY}')
        self.get(f'/?days=1&token={KEY}')
        self.assertIn('token=***', self.log.getvalue())
        self.assertNotIn(KEY, self.log.getvalue())

    def test_short_key_locks_and_empty_key_keeps_site_open(self):
        self.use('short')
        self.assertEqual(self.get('/?token=short')[0], 401)
        self.assertEqual(self.get('/api/queues')[0], 401)
        self.use('')
        self.assertEqual(self.get('/')[0], 200)


if __name__ == '__main__':
    unittest.main()
