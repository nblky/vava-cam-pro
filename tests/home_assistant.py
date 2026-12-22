#!/usr/bin/env python3
"""Real Server + trusted Ingress: authentication boundaries, vault isolation and streaming cleanup."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from aiohttp import ClientSession, ClientTimeout, web

ROOT = Path(__file__).resolve().parents[1]
SERVER = Path(sys.argv[1]).resolve()
sys.argv = sys.argv[:1]
sys.path.insert(0, str(ROOT/'home-assistant/app'))
from ingress import Ingress, user_mapping
from run import prepare, prepare_storage_keys, shutdown_services

OWNER, VIEWER = 'a'*32, 'b'*32
PREFIX = '/api/hassio_ingress/'+'c'*32
OPTIONS = {'ingress_users': [{'user_id': OWNER, 'role': 'admin', 'stations': '*'},
                             {'user_id': VIEWER, 'role': 'viewer', 'stations': 'BASE_A'}]}


def port(kind=socket.SOCK_STREAM):
    with socket.socket(type=kind) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class IngressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='vava-ha-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        state = root/'state'; state.mkdir(mode=0o700)
        self.secret = secrets.token_hex(32)
        key = root/'bridge'; key.write_text(self.secret); key.chmod(0o600)
        registry = root/'devices.keys'; registry.touch(mode=0o600)
        self.upstream_port = port()
        self.log = (root/'server.log').open('wb')
        self.process = subprocess.Popen([str(SERVER), '--keys', str(registry), '--state-dir', str(state),
            '--port', str(port(socket.SOCK_DGRAM)), '--web-port', str(self.upstream_port),
            '--web-dir', str(ROOT/'vava-server/web'), '--web-ingress-secret', str(key)],
            stdout=self.log, stderr=self.log)
        self.proxy = Ingress(user_mapping(OPTIONS), self.secret, f'http://127.0.0.1:{self.upstream_port}', trusted='127.0.0.1')
        self.runner = web.AppRunner(self.proxy.app(), access_log=None, handler_cancellation=True)
        await self.runner.setup()
        self.proxy_port = port()
        await web.TCPSite(self.runner, '127.0.0.1', self.proxy_port).start()
        self.client = ClientSession(timeout=ClientTimeout(total=10))
        for _ in range(100):
            if await self.proxy.probe():
                self.proxy.ready = True
                return
            self.assertIsNone(self.process.poll())
            await asyncio.sleep(.03)
        self.fail('Server not ready')

    async def asyncTearDown(self):
        await self.client.close(); await self.runner.cleanup()
        self.process.terminate(); await asyncio.to_thread(self.process.wait, 10)
        self.log.close()

    async def request(self, path, body=None, user=OWNER, token=None, headers=None, direct=False):
        hdr = {'X-Remote-User-Id': user, 'X-Ingress-Path': PREFIX}
        if token:
            hdr['Authorization'] = 'Bearer '+token
        hdr.update(headers or {})
        address = self.upstream_port if direct else self.proxy_port
        async with self.client.request('GET' if body is None else 'POST', f'http://127.0.0.1:{address}'+path,
                                       json=body, headers=hdr) as response:
            raw = await response.read()
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeError):
                data = raw.decode()
            return response.status, data, response.headers

    async def login(self, user=OWNER):
        status, data, _ = await self.request('/api/v1/ingress', {}, user=user)
        self.assertEqual(status, 200, data)
        return data['token']

    async def test_prefix_empty_registry_auth_and_spoofing(self):
        status, data, headers = await self.request('/')
        self.assertEqual(status, 200); self.assertIn('VAVA Home', data)
        self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
        status, data, _ = await self.request('/config.js')
        self.assertEqual(status, 200); self.assertIn(PREFIX, data); self.assertIn('"haIngress": true', data)
        self.assertEqual((await self.request('/health'))[0], 200)
        self.assertEqual((await self.request('/', user=''))[0], 403)
        self.assertEqual((await self.request('/', user='d'*32))[0], 403)
        self.assertEqual((await self.request('/', headers={'X-Ingress-Path': '/wrong'}))[0], 400)
        self.assertEqual((await self.request('/api/v1/ingress', {}, headers={'Origin': 'https://attacker.test'}))[0], 403)
        self.assertEqual((await self.request('/', direct=True))[0], 403)
        self.assertEqual((await self.request('/api/v1/ingress', {}, direct=True,
                                             headers={'X-Vava-Ingress-Key':'0'*64,'X-Vava-Ingress-User':'ha_'+OWNER}))[0], 403)
        owner = await self.login()
        status, data, _ = await self.request('/api/v1/devices', token=owner)
        self.assertEqual(status, 200); self.assertEqual(data['devices'], [])
        viewer = await self.login(VIEWER)
        # The incoming body cannot self-assign administrator privileges.
        status, data, _ = await self.request('/api/v1/ingress', {'role':'3','devices':'*'}, user=VIEWER)
        self.assertEqual(status, 200); self.assertEqual(data['user']['role'], 1)
        self.assertEqual((await self.request('/api/v1/session', user=VIEWER, token=owner))[0], 403)
        self.assertEqual((await self.request('/api/v1/archive-policy', token=viewer, user=VIEWER))[0], 403)
        self.assertEqual((await self.request('/api/v1/setup', {}))[0], 403)
        self.assertEqual((await self.request('/api/v1/login', {'username':'ha_'+OWNER,'password':'synthetic-not-valid'}))[0], 403)
        # A forged bridge key is overwritten with the local secret, never forwarded from the browser.
        self.assertEqual((await self.request('/api/v1/session', token=owner, headers={'X-Vava-Ingress-Key':'0'*64}))[0], 200)
        self.proxy.trusted = '192.0.2.10'
        self.assertEqual((await self.request('/', headers={'X-Forwarded-For':'172.30.32.2'}))[0], 403)

    async def test_recording_unlock_is_per_user_session(self):
        owner = await self.login(); viewer = await self.login(VIEWER)
        password = 'Synthetic-Vault-Password-2026'
        self.assertEqual((await self.request('/api/v1/recording-vault/setup', {'password':password}, token=owner))[0], 200)
        self.assertEqual((await self.request('/api/v1/recording-vault/unlock', {'password':password}, token=owner))[0], 200)
        self.assertTrue((await self.request('/api/v1/recording-vault', token=owner))[1]['unlocked'])
        self.assertFalse((await self.request('/api/v1/recording-vault', token=viewer, user=VIEWER))[1]['unlocked'])
        self.assertEqual((await self.request('/api/v1/logout', {}, token=owner))[0], 200)
        self.assertEqual((await self.request('/api/v1/session', token=owner))[0], 401)
        renewed = await self.login()
        self.assertFalse((await self.request('/api/v1/recording-vault', token=renewed))[1]['unlocked'])

    async def test_integration_listener_only_accepts_scoped_service_credentials(self):
        owner = await self.login()
        status, data, _ = await self.request('/api/v1/integration-credentials', {'name':'ha-core', 'stations':'BASE_A'}, token=owner)
        self.assertEqual(status, 200, data)
        token = data['token']
        runner = web.AppRunner(self.proxy.integration_app(), access_log=None, handler_cancellation=True)
        await runner.setup(); address = port()
        await web.TCPSite(runner, '127.0.0.1', address).start()
        try:
            async def query(path, credential=token, headers=None):
                async with self.client.get(f'http://127.0.0.1:{address}'+path,
                        headers={'Authorization':'Bearer '+credential, **(headers or {})}) as response:
                    return response.status, await response.text()
            status, body = await query('/api/v1/integration')
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)['devices'], [])
            self.assertEqual((await query('/api/v1/integration', owner))[0], 401)
            self.assertEqual((await query('/api/v1/integration', headers={'Origin':'http://attacker.test'}))[0], 403)
            self.assertEqual((await query('/api/v1/recording-vault'))[0], 404)
            self.assertEqual((await query('/api/v1/integration/BASE_B/state'))[0], 403)
            viewer = await self.login(VIEWER)
            self.assertEqual((await self.request('/api/v1/integration-credentials', {'name':'forged','stations':'*'}, token=viewer, user=VIEWER))[0], 403)
            self.assertEqual((await self.request('/api/v1/integration-credentials/revoke', {'id':data['id']}, token=owner))[0], 200)
            self.assertEqual((await query('/api/v1/integration'))[0], 401)
        finally:
            await runner.cleanup()

    async def test_disconnect_cancels_upstream_stream(self):
        released = asyncio.Event()
        async def source(request):
            response = web.StreamResponse(headers={'Content-Type':'application/octet-stream', 'X-Myvava-Lease':'1234567890abcdef'})
            await response.prepare(request)
            try:
                while True:
                    await response.write(b'x'*4096); await asyncio.sleep(.02)
            finally:
                released.set()
        source_app = web.Application(); source_app.router.add_get('/live', source)
        runner = web.AppRunner(source_app, access_log=None, handler_cancellation=True)
        await runner.setup(); source_port = port()
        await web.TCPSite(runner, '127.0.0.1', source_port).start()
        try:
            self.proxy.upstream = f'http://127.0.0.1:{source_port}'
            response = await self.client.get(f'http://127.0.0.1:{self.proxy_port}/live', headers={'X-Remote-User-Id':OWNER,'X-Ingress-Path':PREFIX})
            self.assertEqual(response.headers['X-Myvava-Lease'], '1234567890abcdef')
            self.assertEqual(len(await response.content.readexactly(4096)), 4096)
            response.close()
            await asyncio.wait_for(released.wait(), 2)
            await asyncio.sleep(.03)
            self.assertEqual(self.proxy.active, 0)
        finally:
            await runner.cleanup()


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_drains_both_listeners_then_waits_for_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp)/'checkpoint'
            script = ('import signal,sys,time\n'
                      'def stop(*args):\n'
                      '    open(sys.argv[1], "w").write("committed")\n'
                      '    sys.exit(0)\n'
                      'signal.signal(signal.SIGTERM, stop)\n'
                      'print("ready", flush=True)\n'
                      'while True: time.sleep(.1)\n')
            child = await asyncio.create_subprocess_exec(sys.executable, '-c', script, str(checkpoint), stdout=asyncio.subprocess.PIPE)
            self.addAsyncCleanup(self.kill_child, child)
            await child.stdout.readline()
            both = asyncio.Event(); started = []; drained = []
            class Runner:
                async def cleanup(inner):
                    started.append(inner)
                    if len(started) == 2:
                        both.set()
                    await asyncio.wait_for(both.wait(), .5)
                    self.assertFalse(checkpoint.exists())
                    drained.append(inner)
            proxy = type('Proxy', (), {'ready':True})()
            waiting = asyncio.create_task(child.wait())
            await shutdown_services(proxy, (Runner(), Runner()), child, waiting)
            self.assertTrue(both.is_set()); self.assertFalse(proxy.ready)
            self.assertEqual(len(drained), 2)
            self.assertEqual(child.returncode, 0)
            self.assertEqual(checkpoint.read_text(), 'committed')

    async def test_shutdown_reaps_a_child_which_ignores_term(self):
        script = 'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print("ready",flush=True); time.sleep(60)'
        child = await asyncio.create_subprocess_exec(sys.executable, '-c', script, stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.kill_child, child)
        await child.stdout.readline()
        waiting = asyncio.create_task(child.wait())
        await shutdown_services(type('Proxy', (), {'ready':True})(), (), child, waiting, grace=.05)
        self.assertEqual(child.returncode, -9)
        self.assertTrue(waiting.done()); self.assertFalse(waiting.cancelled())

    async def kill_child(self, child):
        if child.returncode is None:
            child.kill()
        await child.wait()


class PackageTests(unittest.TestCase):
    def test_local_mode_prepares_direct_camera_environment_without_agent_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); media = root/'media'; media.mkdir()
            options = {**OPTIONS, 'mode':'local', 'media_directory': str(media/'vava-home')}
            _, env = prepare(options, root/'data', media, require_mount=False, server_binary=str(SERVER))
            self.assertEqual(env['VAVA_MODE'], 'local')
            self.assertEqual(env['VAVA_CAMERA_BIND'], '0.0.0.0')
            self.assertEqual((env['VAVA_CONTROL_PORT'], env['VAVA_MEDIA_PORT'], env['VAVA_ALIVE_PORT']),
                             ('16154', '18154', '20154'))

    def test_missing_storage_keys_preserves_existing_state_and_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); media = root/'media'; media.mkdir()
            options = {**OPTIONS, 'media_directory': str(media/'vava-home')}
            _, env = prepare(options, root/'data', media, require_mount=False, server_binary=str(SERVER))
            keyring = Path(env['VAVA_DATA_DIR'])/'record-keys'
            # A database restored without its keys must never initialize a new keyring.
            state = Path(env['VAVA_DATA_DIR'])/'state'/'web.sqlite3'
            state.write_bytes(b'synthetic restored database')
            with self.assertRaisesRegex(ValueError, 'Restore.*record-keys'):
                prepare_storage_keys(env, str(SERVER))
            self.assertEqual(list(keyring.iterdir()), [])
            self.assertEqual(state.read_bytes(), b'synthetic restored database')
            state.unlink()
            clip = Path(env['VAVA_FILE_DIR'])/'existing.sealed'
            clip.write_bytes(b'synthetic encrypted recording')
            with self.assertRaisesRegex(ValueError, 'Restore.*record-keys'):
                prepare_storage_keys(env, str(SERVER))
            self.assertEqual(clip.read_bytes(), b'synthetic encrypted recording')
            self.assertEqual(list(keyring.iterdir()), [])
            clip.unlink()
            nvr = Path(env['VAVA_NVR_DIR'])/'nvr.sqlite3'
            nvr.touch()
            with self.assertRaisesRegex(ValueError, 'Restore.*record-keys'):
                prepare_storage_keys(env, str(SERVER))

    def test_new_storage_initialization_and_restored_keyring_are_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); media = root/'media'; media.mkdir()
            options = {**OPTIONS, 'media_directory': str(media/'vava-home')}
            _, env = prepare(options, root/'data', media, require_mount=False, server_binary=str(SERVER))
            keyring = Path(env['VAVA_DATA_DIR'])/'record-keys'
            # Interrupted creation before a key was written leaves this harmless lock.
            (keyring/'.keyring-lock').touch(mode=0o600)
            prepare_storage_keys(env, str(SERVER))
            snapshot = {p.name:p.read_bytes() for p in keyring.iterdir()}
            self.assertIn('active', snapshot)
            self.assertEqual(len(list(keyring.glob('*.key'))), 1)
            (Path(env['VAVA_DATA_DIR'])/'state'/'web.sqlite3').touch()
            prepare_storage_keys(env, str(SERVER))
            self.assertEqual({p.name:p.read_bytes() for p in keyring.iterdir()}, snapshot)
            backup = root/'backup'
            shutil.copytree(keyring, backup)
            shutil.rmtree(keyring)
            shutil.copytree(backup, keyring)
            prepare_storage_keys(env, str(SERVER))
            self.assertEqual({p.name:p.read_bytes() for p in keyring.iterdir()}, snapshot)

    def test_storage_refuses_fallback_symlinks_and_export_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); media = root/'media'; media.mkdir()
            options = {**OPTIONS, 'media_directory': str(media/'vava-home')}
            with self.assertRaisesRegex(ValueError, 'mount unavailable'):
                prepare(options, root/'data', media, require_mount=True, server_binary=str(SERVER))
            users, env = prepare(options, root/'data', media, require_mount=False, server_binary=str(SERVER))
            self.assertEqual(len(users), 2)
            self.assertEqual(Path(env['VAVA_DEVICE_KEYS']).read_bytes(), b'')
            self.assertEqual(Path(env['VAVA_DEVICE_KEYS']).stat().st_mode&0o777, 0o600)
            (media/'escape').symlink_to(root/'data', target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'symlinks'):
                prepare({**options, 'media_directory': str(media/'escape'/'clips')}, root/'data', media, require_mount=False, server_binary=str(SERVER))
            result = subprocess.run([sys.executable, str(ROOT/'tools/export_home_assistant.py'), str(root/'export')], capture_output=True, text=True, check=True)
            manifest = json.loads((root/'export/SOURCE_MANIFEST.json').read_text())
            self.assertIn('vava-home/source/vava-server/src/server.c', manifest)
            self.assertIn('vava-home/source/vava-station/src/stationd.c', manifest)
            self.assertIn('vava-home/source/myvava-sdk/patch-libcoap.cmake', manifest)
            self.assertFalse(any('devices.keys' in name or 'private/' in name or name.endswith('.sqlite3') for name in manifest))
            self.assertEqual(json.loads(result.stdout)['secrets_exported'], False)
            self.assertNotEqual(subprocess.run([sys.executable, str(ROOT/'tools/export_home_assistant.py'), str(root/'export')], capture_output=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
