"""Bounded streaming Ingress bridge. No HA token, proxy password or vault key on disk."""
import asyncio
import json
import re
from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector, web

USER_ID = re.compile(r'[0-9a-f]{32}\Z')
INGRESS_PATH = re.compile(r'/api/hassio_ingress/[A-Za-z0-9_-]{16,256}\Z')
IDENTITY = re.compile(r'[A-Za-z0-9_-]{1,63}\Z')
ROLES = {'viewer': 1, 'operator': 2, 'admin': 3}


def user_mapping(options):
    users = {}
    entries = options.get('ingress_users', [])
    if not isinstance(entries, list) or len(entries) > 64:
        raise ValueError('ingress_users must contain at most 64 users')
    for entry in entries:
        uid, role, acl = entry['user_id'], entry['role'], entry['stations']
        if not USER_ID.fullmatch(uid) or uid in users or role not in ROLES:
            raise ValueError('Invalid or duplicate HA user mapping')
        if not isinstance(acl, str) or len(acl) >= 1024 or (acl != '*' and not all(IDENTITY.fullmatch(x) for x in acl.split(','))):
            raise ValueError('Invalid station ACL')
        if role == 'admin' and acl != '*':
            raise ValueError('An administrator must have stations: "*"')
        users[uid] = {'role': str(ROLES[role]), 'devices': acl}
    return users


class Ingress:
    def __init__(self, users, secret, upstream='http://127.0.0.1:8080', trusted='172.30.32.2'):
        self.users, self.secret, self.upstream, self.trusted = users, secret, upstream, trusted
        self.client = None
        self.active = 0
        self.ready = False
        self.integration_active = 0
        self.integration_streams = 0

    def integration_app(self):
        app = web.Application(client_max_size=2047)
        app.router.add_route('*', '/{path:.*}', self.integration)
        return app

    async def integration(self, request):
        """Explicit native API allowlist; bounded control, images and streaming."""
        route = r'/api/v1/integration/[A-Za-z0-9_-]{1,63}/'
        live = bool(re.fullmatch(route+r'cameras/[0-3]/[A-Za-z0-9_.:-]{1,31}/live', request.path))
        image = bool(re.fullmatch(route+r'cameras/[0-3]/[A-Za-z0-9_.:-]{1,31}/snapshot', request.path))
        command = bool(re.fullmatch(route+r'commands', request.path))
        read = bool(re.fullmatch(r'/api/v1/integration|'+route+r'(?:state|events/[0-7][0-9a-f]{15}|tasks/[0-9a-f]{32}/[0-9a-f]{16})', request.path))
        if request.query_string or not (live or image or command or read):
            raise web.HTTPNotFound()
        if request.method != ('POST' if command else 'GET') or (not command and request.can_read_body):
            raise web.HTTPBadRequest()
        authorization = request.headers.get('Authorization', '')
        if not re.fullmatch(r'Bearer [0-9a-f]{64}', authorization):
            raise web.HTTPUnauthorized()
        if request.headers.get('Origin') is not None:
            raise web.HTTPForbidden()
        streaming = live or image
        if self.integration_active >= 8 or (streaming and self.integration_streams >= 4):
            raise web.HTTPTooManyRequests()
        self.integration_active += 1
        self.integration_streams += int(streaming)
        try:
            body = await request.read() if command else None
            async with self.client.request(request.method, self.upstream+request.path, data=body,
                    headers={'Authorization':authorization, 'Content-Type':'application/json'},
                    allow_redirects=False, timeout=ClientTimeout(total=None if live else 15, sock_connect=3, sock_read=35 if live else 15)) as upstream:
                if live and upstream.status == 200:
                    response = web.StreamResponse(headers={'Content-Type':'video/mp4', 'Cache-Control':'no-store'})
                    await response.prepare(request)
                    async for chunk in upstream.content.iter_chunked(65536):
                        await response.write(chunk)
                    return response
                data = bytearray()
                async for chunk in upstream.content.iter_chunked(8192):
                    data.extend(chunk)
                    if len(data) > (1048576 if image else 65536):
                        raise web.HTTPBadGateway()
                return web.Response(status=upstream.status, body=data,
                    content_type='image/jpeg' if image and upstream.status == 200 else 'application/json',
                    headers={'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff'})
        except (ClientError, OSError, asyncio.TimeoutError):
            raise web.HTTPServiceUnavailable() from None
        finally:
            self.integration_active -= 1
            self.integration_streams -= int(streaming)

    async def start(self, app):
        self.client = ClientSession(timeout=ClientTimeout(total=None, sock_connect=3, sock_read=70),
                                    connector=TCPConnector(limit=24), auto_decompress=False)

    async def stop(self, app):
        self.ready = False
        await self.client.close()

    def app(self):
        app = web.Application(client_max_size=2047)
        app.on_startup.append(self.start)
        app.on_cleanup.append(self.stop)
        app.router.add_route('*', '/{path:.*}', self.handle)
        return app

    async def probe(self):
        headers = {'X-Vava-Ingress-Key': self.secret, 'X-Vava-Ingress-User': 'ha_'+'0'*32}
        try:
            async with self.client.get(self.upstream+'/', headers=headers, timeout=ClientTimeout(total=3)) as r:
                return r.status == 200
        except (ClientError, OSError, asyncio.TimeoutError):
            return False

    async def handle(self, request):
        # Do not trust X-Forwarded-For or user-supplied identity headers from a LAN peer.
        if request.remote != self.trusted:
            raise web.HTTPForbidden(text='Only Home Assistant Supervisor may access Ingress.')
        if request.path == '/health':
            healthy = self.ready and await self.probe()
            return web.json_response({'ok': healthy}, status=200 if healthy else 503)
        uid = request.headers.get('X-Remote-User-Id', '')
        prefix = request.headers.get('X-Ingress-Path', '').rstrip('/')
        if not USER_ID.fullmatch(uid) or uid not in self.users:
            raise web.HTTPForbidden(text='此 HA 用户尚未获准访问 VAVA Home。请在应用配置的 ingress_users 中设置用户 ID、角色和基站权限。')
        if not INGRESS_PATH.fullmatch(prefix):
            raise web.HTTPBadRequest(text='Invalid Ingress path')
        if request.method not in ('GET', 'POST', 'OPTIONS'):
            raise web.HTTPMethodNotAllowed(request.method, ['GET', 'POST', 'OPTIONS'])
        if request.headers.get('Origin') not in (None, 'http://'+request.host, 'https://'+request.host):
            raise web.HTTPForbidden(text='Origin forbidden')
        if self.active >= 24:
            raise web.HTTPTooManyRequests()
        if request.path == '/config.js':
            return web.Response(text='globalThis.VAVA_CONFIG = '+json.dumps({'apiBase': prefix, 'haIngress': True})+';',
                                content_type='text/javascript', headers={'Cache-Control': 'no-store'})
        # Forward an explicit header allowlist, never incoming bridge credentials or cookies.
        headers = {name: request.headers[name] for name in ('Host', 'Origin', 'Authorization', 'Content-Type') if name in request.headers}
        headers.update({'X-Vava-Ingress-Key': self.secret, 'X-Vava-Ingress-User': 'ha_'+uid})
        self.active += 1
        try:
            body = await request.read()
        except BaseException:
            self.active -= 1
            raise
        if request.path == '/api/v1/ingress':
            if request.method != 'POST':
                self.active -= 1
                raise web.HTTPMethodNotAllowed(request.method, ['POST'])
            body = json.dumps(self.users[uid]).encode('ascii')
            headers['Content-Type'] = 'application/json'
            headers.pop('Authorization', None)
        try:
            async with self.client.request(request.method, self.upstream+request.raw_path, data=body,
                                           headers=headers, allow_redirects=False) as upstream:
                response_headers = {k: v for k, v in upstream.headers.items() if k.lower() in {
                    'content-type', 'content-length', 'cache-control', 'x-content-type-options',
                    'referrer-policy', 'content-disposition', 'x-content-sha256', 'x-myvava-lease'}}
                response_headers['Content-Security-Policy'] = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'")
                response_headers['X-Accel-Buffering'] = 'no'
                response = web.StreamResponse(status=upstream.status, headers=response_headers)
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    await response.write(chunk)
                await response.write_eof()
                return response
        finally:
            # Handler cancellation closes the upstream context and releases live leases.
            self.active -= 1
