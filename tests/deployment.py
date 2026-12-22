#!/usr/bin/env python3
"""Real launcher, private provisioning and one-time Web administrator setup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVER = Path(sys.argv[1]).resolve()
sys.argv = sys.argv[:1]
PASSWORD = 'Synthetic-Owner-Password-1'


def port(kind):
    with socket.socket(type=kind) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='vl-deploy-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.bundle = Path(self.temp.name)/'private bundle'
        self.command = [sys.executable, str(ROOT/'tools/provision_server.py'), str(self.bundle), '--device-id', 'TEST_BASE', '--server-binary', str(SERVER)]
        self.result = subprocess.run(self.command, capture_output=True, text=True, check=True)
        self.metadata = json.loads(self.result.stdout)
        self.web_port = port(socket.SOCK_STREAM)
        self.env = dict(os.environ, VAVA_SERVER_BIN=str(SERVER), VAVA_DATA_DIR=str(self.bundle/'data'),
                        VAVA_DEVICE_KEYS=str(self.bundle/'config/devices.keys'), VAVA_ADMIN_PASSWORD_FILE='',
                        VAVA_WEB_DIR=str(ROOT/'vava-server/web'), VAVA_WEB_BIND='127.0.0.1', VAVA_WEB_PORT=str(self.web_port),
                        VAVA_FFMPEG='/nonexistent-vava-test-ffmpeg', VAVA_UDP_BIND='127.0.0.1', VAVA_UDP_PORT=str(port(socket.SOCK_DGRAM)))

    def request(self, path='/api/v1/setup', body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.web_port, timeout=8)
        payload = raw if raw is not None else json.dumps(body) if body is not None else None
        conn.request('POST' if payload is not None else 'GET', path, payload,
                     {'Content-Type': 'application/json', **(headers or {})})
        response = conn.getresponse(); data = response.read(); conn.close()
        return response.status, json.loads(data) if path.startswith('/api/') else data

    @contextmanager
    def running(self):
        logfile = Path(self.temp.name)/'server.log'
        with logfile.open('ab') as log:
            process = subprocess.Popen([str(ROOT/'vava-server/deploy/run-server.sh')], env=self.env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic()+10
                while True:
                    try:
                        self.assertEqual(self.request('/')[0], 200)
                        break
                    except OSError:
                        self.assertIsNone(process.poll(), logfile.read_text())
                        if time.monotonic()>deadline:
                            raise
                        time.sleep(.05)
                yield process
            finally:
                process.terminate(); process.wait(timeout=10)

    def setup_owner(self, name='my-owner'):
        status, data = self.request(body={'username': name, 'password': PASSWORD})
        self.assertEqual(status, 200, data)
        return name

    def login(self, name='my-owner'):
        status, data = self.request('/api/v1/login', {'username': name, 'password': PASSWORD})
        self.assertEqual(status, 200, data)
        return data['token']

    def test_private_bundle_real_launcher_setup_and_no_overwrite(self):
        self.assertFalse(self.metadata['services_changed'])
        self.assertTrue(self.metadata['web_setup_required'])
        self.assertNotIn('initial_password_file', self.metadata)
        self.assertFalse((self.bundle/'config/initial-admin-password').exists())
        secret = (self.bundle/'agent/server-key').read_text().strip()
        self.assertNotIn(secret, self.result.stdout)
        for path in ('config/devices.keys', 'agent/server-key'):
            self.assertEqual((self.bundle/path).stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(subprocess.run(self.command, capture_output=True).returncode, 0)
        with self.running():
            self.assertIn(b'VAVA Home', self.request('/')[1])
            self.assertEqual(self.request()[1]['setup_required'], True)
            self.assertEqual(self.request('/api/v1/devices')[0], 401)
            self.setup_owner()
            self.assertEqual(self.request()[1]['setup_required'], False)
            token = self.login()
            self.assertEqual(self.request(body={'username': 'intruder', 'password': PASSWORD})[0], 409)
        with self.running():
            self.assertEqual(self.request()[1]['setup_required'], False)
            self.assertEqual(self.request('/api/v1/session', headers={'Authorization': 'Bearer '+token})[0], 200)
            self.login()
        self.assertNotIn(PASSWORD.encode(), (self.bundle/'data/state/web.sqlite3').read_bytes())
        self.env['VAVA_WEB_BIND'] = '0.0.0.0'
        denied = subprocess.run([str(ROOT/'vava-server/deploy/run-server.sh')], env=self.env, capture_output=True, timeout=3)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn(b'TLS', denied.stderr)

    def test_setup_strict_validation_origins_and_rate_limit(self):
        with self.running():
            self.assertEqual(self.request(headers={'Origin':'https://untrusted.test'})[0], 403)
            self.assertEqual(self.request(body={'username':'owner','password':PASSWORD}, headers={'Origin':'https://untrusted.test'})[0], 403)
            for raw in ['{"username":"x","username":"y","password":"long-password-here"}',
                        '{"username":"x","password":"long-password-here","role":"admin"}',
                        '{"username":"x","password":"\\u0000long-password"}', '{"username":null}']:
                self.assertEqual(self.request(raw=raw)[0], 400)
            self.assertEqual(self.request(body={'username':'owner','password':'short'})[0], 400)
            self.assertEqual(self.request(body={'username':'owner','password':PASSWORD})[0], 429)
            for name, password in [('invalid name', PASSWORD), ('o'*64, PASSWORD), ('owner', '非ASCII密码重复十二次')]:
                time.sleep(.52)
                self.assertEqual(self.request(body={'username':name,'password':password})[0], 400)
            self.assertTrue(self.request()[1]['setup_required'])
            time.sleep(.52); self.setup_owner()

    def test_concurrent_setup_only_one_winner(self):
        with self.running():
            with ThreadPoolExecutor(max_workers=6) as pool:
                replies = list(pool.map(lambda n: self.request(body={'username':f'owner-{n}', 'password':PASSWORD}), range(6)))
            self.assertEqual(sum(status==200 for status, _ in replies), 1, replies)
            self.assertTrue(all(status in (200, 409, 429) for status, _ in replies))
            with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
                users = db.execute('SELECT name,role,devices FROM users').fetchall()
                self.assertEqual(len(users), 1)
                self.assertEqual(users[0][1:], (3, '*'))
            self.login(users[0][0])

    def test_setup_never_reopens_after_user_deletion(self):
        with self.running():
            self.setup_owner()
        with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
            db.execute('DELETE FROM users')
        with self.running():
            self.assertFalse(self.request()[1]['setup_required'])
            self.assertEqual(self.request(body={'username':'takeover','password':PASSWORD})[0], 409)

    def test_failed_initialization_rolls_back_user_and_can_be_retried(self):
        with self.running():
            with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
                db.execute("CREATE TRIGGER deny_setup BEFORE UPDATE ON auth_state BEGIN SELECT RAISE(FAIL,'synthetic storage failure'); END")
            self.assertEqual(self.request(body={'username':'owner','password':PASSWORD})[0], 503)
            self.assertTrue(self.request()[1]['setup_required'])
            with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 0)
                db.execute('DROP TRIGGER deny_setup')
            time.sleep(.52); self.setup_owner()
            self.login()

    def test_old_accounts_migrate_without_active_admin_and_cannot_be_claimed(self):
        with self.running():
            self.setup_owner()
        with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
            db.execute('DROP TABLE auth_state')
            db.execute('UPDATE users SET role=1,disabled=1')
        # Even explicitly supplying an old bootstrap file must not reset these users.
        bootstrap = self.bundle/'config/compat-password'
        bootstrap.write_text(PASSWORD+'\n'); bootstrap.chmod(0o600)
        self.env['VAVA_ADMIN_PASSWORD_FILE'] = str(bootstrap)
        with self.running():
            self.assertFalse(self.request()[1]['setup_required'])
            self.assertEqual(self.request(body={'username':'takeover','password':PASSWORD})[0], 409)
        with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
            self.assertEqual(db.execute('SELECT name,role,disabled FROM users').fetchall(), [('my-owner',1,1)])

    def test_explicit_bootstrap_remains_compatible(self):
        bootstrap = self.bundle/'config/compat-password'
        bootstrap.write_text(PASSWORD+'\n'); bootstrap.chmod(0o600)
        self.env['VAVA_ADMIN_PASSWORD_FILE'] = str(bootstrap)
        with self.running():
            self.assertFalse(self.request()[1]['setup_required'])
            token = self.login('admin')
        bootstrap.unlink()
        with self.running():
            self.assertFalse(self.request()[1]['setup_required'])
            self.assertEqual(self.request('/api/v1/session', headers={'Authorization':'Bearer '+token})[0], 200)


    def test_explicit_bootstrap_rejects_embedded_nul(self):
        bootstrap = self.bundle/'config/compat-password'
        bootstrap.write_bytes(PASSWORD.encode()+b'\0ignored\n'); bootstrap.chmod(0o600)
        self.env['VAVA_ADMIN_PASSWORD_FILE'] = str(bootstrap)
        denied = subprocess.run([str(ROOT/'vava-server/deploy/run-server.sh')], env=self.env, capture_output=True, timeout=5)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn(b'management Web startup failed', denied.stderr)
        with sqlite3.connect(self.bundle/'data/state/web.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
