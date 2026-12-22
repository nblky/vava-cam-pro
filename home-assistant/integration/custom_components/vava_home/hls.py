"""HA-compatible master metadata as soon as the first LL-HLS part is ready."""
import asyncio
from aiohttp import web
from homeassistant.components.stream import Stream
from homeassistant.components.stream.core import IdleTimer,StreamView
from homeassistant.components.stream.fmp4utils import get_codec_string


class VavaStream(Stream):
    def __init__(self,*args,stream_settings,close_source=None,**kwargs):
        super().__init__(*args,stream_settings=stream_settings,**kwargs)
        self.vava_ll_hls=stream_settings.ll_hls
        self.vava_close_source=close_source

    async def stop(self):
        if not self.dynamic_stream_settings.preload_stream and self.vava_close_source:
            # Core joins the demux thread, which may be blocked waiting for its
            # next packet. Close this stream's RAM bridge to unblock that read.
            self._thread_quit.set()
            await self.vava_close_source()
        await super().stop()

    def add_provider(self,fmt,timeout=None):
        existing=self.outputs().get(fmt)
        provider=super().add_provider(fmt,timeout)
        if fmt=='hls' and timeout is None and existing is None:
            # A native dialog has no explicit close RPC. Its media requests
            # stop, so release this battery camera after a short idle period.
            # Keep a separate startup budget for a sleeping camera to wake.
            provider.idle_timer.clear()
            async def idle():
                if self.outputs().get(fmt) is not provider:return
                if not self.dynamic_stream_settings.preload_stream:
                    await self.remove_provider(provider)
                self.check_idle()
            provider.idle_timer=IdleTimer(self.hass,5,idle,startup_timeout=40)
        return provider

    def endpoint_url(self,fmt):
        url=super().endpoint_url(fmt)
        if fmt=='hls' and self.vava_ll_hls and url.endswith('/master_playlist.m3u8'):
            return url.replace('/api/hls/','/api/vava_home/hls/',1)
        return url


class VavaHlsMasterView(StreamView):
    """Use Core's existing stream-token validation and media endpoints."""
    url=r'/api/vava_home/hls/{token:[a-f0-9]+}/master_playlist.m3u8'
    name='api:vava_home:hls:master'
    cors_allowed=True

    async def handle(self,request,stream,sequence,part_num):
        if not isinstance(stream,VavaStream) or not stream.vava_ll_hls:
            raise web.HTTPNotFound()
        token=request.match_info['token']
        track=stream.add_provider('hls')
        try:
            async with asyncio.timeout(35):
                if track.last_segment is None and not await track.recv():
                    raise web.HTTPNotFound()
                while not ((segment:=track.last_segment) and segment.parts):
                    await track.part_recv(timeout=5)
                    if stream.access_token!=token:raise web.HTTPNotFound()
        except TimeoutError:
            raise web.HTTPGatewayTimeout() from None
        if stream.access_token!=token:raise web.HTTPNotFound()
        part=segment.parts[0]
        bandwidth=max(1,round((len(segment.init)+len(part.data))*8/max(part.duration,.001)*1.2))
        codecs=get_codec_string(segment.init)
        track.idle_timer.awake()
        # HA's native player needs CODECS in a master to report hasVideo.
        # Passing it a bare media playlist makes it fall back to the poster.
        media=f'/api/hls/{token}/playlist.m3u8?_HLS_msn={segment.sequence}&_HLS_part=0'
        body=f'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},CODECS="{codecs}"\n{media}\n'
        return web.Response(text=body,content_type='application/vnd.apple.mpegurl',headers={'Cache-Control':'no-store'})
