#!/usr/bin/env python3
"""HA OS lifecycle: prepare explicit storage, drop privileges, supervise C Server."""
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from aiohttp import web
from ingress import Ingress, user_mapping

UID = GID = 10001


def private_directory(path):
    if path.is_symlink():
        raise ValueError('Private path must not be a symlink')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    if os.geteuid() == 0:
        os.chown(path, UID, GID)
    return path


def prepare(options, data=Path('/data/vava-home'), media_root=Path('/media'), require_mount=True, server_binary='/usr/bin/vava-server'):
    mode = options.get('mode', 'remote')
    if mode not in ('remote', 'local'):
        raise ValueError('mode must be remote or local')
    if mode == 'local':
        try:
            ipaddress.IPv4Address(str(options.get('camera_bind', '0.0.0.0')))
        except ipaddress.AddressValueError as error:
            raise ValueError('camera_bind must be an IPv4 address') from error
        ports = [int(options.get(name, default)) for name, default in
                 (('control_port', 16154), ('media_port', 18154), ('alive_port', 20154))]
        if any(port < 1024 or port > 65535 for port in ports) or len(set(ports)) != len(ports):
            raise ValueError('local camera ports must be distinct values between 1024 and 65535')
    users = user_mapping(options)
    root = private_directory(data)
    for directory in ('state', 'record-keys'):
        private_directory(root/directory)
    media = Path(options.get('media_directory', '/media/vava-home'))
    if not media.is_absolute() or media == media_root or media_root not in media.parents or '..' in media.parts:
        raise ValueError('media_directory must be a child of /media')
    if not media_root.is_dir() or (require_mount and not os.path.ismount(media_root)):
        raise ValueError('HA /media mount unavailable; refusing container storage fallback')
    current = media_root
    for part in media.relative_to(media_root).parts:
        current = current/part
        if current.is_symlink():
            raise ValueError('Media path must not contain symlinks')
    private_directory(media)
    for directory in ('event-clips', 'nvr'):
        private_directory(media/directory)
    free = os.statvfs(media)
    if free.f_bavail*free.f_frsize < 128*1024*1024:
        raise ValueError('Less than 128 MiB available for media')
    keys = root/'devices.keys'
    if mode == 'remote':
        if keys.is_symlink():
            raise ValueError('Device registry must not be a symlink')
        imported = options.get('device_keys_file', '')
        if imported:
            source = Path(imported)
            if not source.is_absolute() or Path('/share') not in source.parents or '..' in source.parts:
                raise ValueError('device_keys_file must be under /share')
            # A source may be root-owned, but cannot be a symlink or an unbounded stream.
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
                    raise ValueError('Invalid device registry import')
                contents = os.read(fd, 65537)
            finally:
                os.close(fd)
            if keys.exists() and keys.read_bytes() not in (b'', contents):
                raise ValueError('Device import differs from persistent registry; refusing overwrite')
        else:
            contents = keys.read_bytes() if keys.exists() else b''
        # Validate before atomic replacement: an invalid import never poisons an existing registry.
        fd, temporary = tempfile.mkstemp(prefix='.registry-', dir=root)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(contents); stream.flush(); os.fsync(stream.fileno())
                os.fchmod(stream.fileno(), 0o600)
                subprocess.run([server_binary, '--keys-check', temporary], check=True, stdout=subprocess.DEVNULL)
                if os.geteuid() == 0:
                    os.fchown(stream.fileno(), UID, GID)
            os.replace(temporary, keys)
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
    env = dict(os.environ, VAVA_MODE=mode, VAVA_DATA_DIR=str(root), VAVA_DEVICE_KEYS=str(keys),
               VAVA_NVR_DIR=str(media/'nvr'), VAVA_WEB_BIND='127.0.0.1', VAVA_WEB_PORT='8080',
               VAVA_WEB_ORIGIN='', VAVA_WEB_CERT='', VAVA_WEB_KEY='', VAVA_ADMIN_PASSWORD_FILE='',
               VAVA_FILE_QUOTA_MB=str(options.get('event_quota_mb', 10240)),
               VAVA_NVR_QUOTA_MB=str(options.get('nvr_quota_mb', 5120)),
               VAVA_LIVE_TRANSCODE='1' if options.get('live_transcode', True) else '0')
    if mode == 'local':
        env.update(VAVA_CAMERA_BIND=str(options.get('camera_bind', '0.0.0.0')),
                   VAVA_CONTROL_PORT=str(options.get('control_port', 16154)),
                   VAVA_MEDIA_PORT=str(options.get('media_port', 18154)),
                   VAVA_ALIVE_PORT=str(options.get('alive_port', 20154)))
    else:
        env['VAVA_MODE'] = 'remote'
    # Shared launcher supports a separate media directory; keys/database remain in /data.
    env['VAVA_FILE_DIR'] = str(media/'event-clips')
    return users, env


def prepare_storage_keys(env, binary):
    """Only initialize encryption for a new store; a restore must carry its keys."""
    root = Path(env['VAVA_DATA_DIR'])
    keyring = root/'record-keys'
    # The key generator may leave its lock after an interrupted first creation.
    # Any other entry belongs to an existing keyring and is validated by Server.
    if any(entry.name != '.keyring-lock' for entry in keyring.iterdir()):
        return
    directories = (root/'state', Path(env['VAVA_FILE_DIR']), Path(env['VAVA_NVR_DIR']))
    if any(any(directory.iterdir()) for directory in directories):
        raise ValueError('Restore the original record-keys with the database and media; refusing to generate replacement storage keys')
    subprocess.run([binary, '--storage-key-create', str(keyring)], check=True, stdout=subprocess.DEVNULL)


async def shutdown_services(proxy, runners, child, child_wait, grace=25):
    proxy.ready = False
    try:
        # Each listener has a 10 s drain timeout. Drain together to leave room
        # for Server to commit the NVR tail within Supervisor's 45 s deadline.
        await asyncio.gather(*(runner.cleanup() for runner in runners), return_exceptions=True)
    finally:
        if child.returncode is None:
            try:
                child.terminate()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(asyncio.shield(child_wait), grace)
        except asyncio.TimeoutError:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child_wait


async def serve(users, env):
    secret = secrets.token_hex(32)
    secret_path = Path('/dev/shm/vava-ingress-secret')
    fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(secret)
        os.fchmod(stream.fileno(), 0o600)
        if os.geteuid() == 0:
            os.fchown(stream.fileno(), UID, GID)
    env['VAVA_INGRESS_SECRET_FILE'] = str(secret_path)
    if os.geteuid() == 0:
        os.setgroups([]); os.setgid(GID); os.setuid(UID)
    binary = env.get('VAVA_SERVER_BIN', '/usr/bin/vava-server')
    if env.get('VAVA_MODE', 'remote') == 'remote':
        subprocess.run([binary, '--keys-check', env['VAVA_DEVICE_KEYS']], check=True, stdout=subprocess.DEVNULL)
    prepare_storage_keys(env, binary)
    child = await asyncio.create_subprocess_exec('/usr/local/bin/vava-server-run', env=env)
    proxy = Ingress(users, secret)
    runner = web.AppRunner(proxy.app(), access_log=None, handler_cancellation=True, shutdown_timeout=10)
    api_runner = web.AppRunner(proxy.integration_app(), access_log=None, handler_cancellation=True, shutdown_timeout=10)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    child_wait = asyncio.create_task(child.wait())
    try:
        await runner.setup()
        for _ in range(100):
            if child_wait.done():
                raise RuntimeError('Server exited during startup')
            if await proxy.probe():
                break
            await asyncio.sleep(.1)
        else:
            raise RuntimeError('Server readiness timed out')
        proxy.ready = True
        await web.TCPSite(runner, '0.0.0.0', 8099).start()
        await api_runner.setup()
        await web.TCPSite(api_runner, '0.0.0.0', 8081).start()
        if env.get('VAVA_MODE', 'remote') == 'local':
            print('VAVA Home ready: Ingress 8099, direct camera ports 16154/18154/20154; media mount verified', flush=True)
        else:
            print('VAVA Home ready: Ingress 8099, Agent DTLS 3731; media mount verified', flush=True)
        if not users:
            print('No Ingress users authorized; configure ingress_users before opening Web UI.', flush=True)
        stopped = asyncio.create_task(stop.wait())
        await asyncio.wait((stopped, child_wait), return_when=asyncio.FIRST_COMPLETED)
        stopped.cancel()
        if child_wait.done():
            raise RuntimeError('Server stopped unexpectedly')
    finally:
        await shutdown_services(proxy, (api_runner, runner), child, child_wait)


def main():
    os.umask(0o077)
    options = json.loads(Path('/data/options.json').read_text())
    users, env = prepare(options, server_binary=os.environ.get('VAVA_SERVER_BIN', '/usr/bin/vava-server'))
    asyncio.run(serve(users, env))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # No options, credentials or HTTP headers in diagnostics.
        print('VAVA Home startup failed: '+str(error), file=sys.stderr)
        sys.exit(1)
