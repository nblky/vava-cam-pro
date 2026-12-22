"""RAM-only loopback bridge: PyAV never receives the long-lived bearer credential."""
import asyncio
import secrets
from aiohttp import web,ClientError,ClientTimeout


class MediaBridge:
    def __init__(self,client,authorized):
        self.client,self.authorized=client,authorized
        self.runner=None
        self.port=None
        self.paths={}
        self.tasks=set()
        self.task_paths={}
        self.lock=asyncio.Lock()

    async def source(self,station,slot,serial):
        async with self.lock:
            if self.runner is None:
                app=web.Application(client_max_size=1)
                app.router.add_get('/{key}',self.handle)
                self.runner=web.AppRunner(app,access_log=None,handler_cancellation=True,shutdown_timeout=5)
                await self.runner.setup()
                site=web.TCPSite(self.runner,'127.0.0.1',0)
                await site.start()
                self.port=site._server.sockets[0].getsockname()[1]
            for key,old in list(self.paths.items()):
                # HA caches stream_source URLs across temporary disconnects.
                # Retire a URL only when a different serial reuses this slot.
                if old[0]==station and old[1]==slot and old[2]!=serial:self.paths.pop(key,None)
            identity=(station,slot,serial)
            for key,value in self.paths.items():
                if value==identity:break
            else:
                if len(self.paths)>=64:raise RuntimeError('Camera capacity exceeded')
                key=secrets.token_urlsafe(32);self.paths[key]=identity
            return f'http://127.0.0.1:{self.port}/{key}'

    async def handle(self,request):
        identity=self.paths.get(request.match_info['key'])
        if not identity or not self.authorized(*identity):raise web.HTTPNotFound()
        if len(self.tasks)>=4:raise web.HTTPTooManyRequests()
        task=asyncio.current_task();self.tasks.add(task)
        self.task_paths[task]=request.match_info['key']
        station,slot,serial=identity
        route=f'/{station}/cameras/{slot}/{serial}/live'
        try:
            async with self.client.session.get(self.client.url+'/api/v1/integration'+route,
                    headers={'Authorization':'Bearer '+self.client._token},allow_redirects=False,
                    timeout=ClientTimeout(total=None,sock_connect=5,sock_read=35)) as source:
                if source.status!=200:raise web.HTTPBadGateway()
                response=web.StreamResponse(headers={'Content-Type':'video/mp4','Cache-Control':'no-store'})
                await response.prepare(request)
                async for chunk in source.content.iter_chunked(65536):
                    if not self.authorized(*identity):break
                    await response.write(chunk)
                return response
        except (ClientError,OSError,asyncio.TimeoutError):
            raise web.HTTPBadGateway() from None
        finally:
            self.tasks.discard(task)
            self.task_paths.pop(task,None)

    async def close_source(self,url):
        # URLs are owned by one Stream lifetime. Revoking only that URL keeps
        # a retired worker's late cleanup from closing a newly opened stream.
        key=url.rsplit('/',1)[-1]
        self.paths.pop(key,None)
        tasks=[task for task,path in self.task_paths.items() if path==key]
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)

    async def close(self):
        self.paths.clear()
        tasks=list(self.tasks)
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        if self.runner:await self.runner.cleanup()
        self.runner=None
