"""On-demand HA stream with cached-only still images. No stream preloading."""
import asyncio
import copy
import time
from homeassistant.components.camera import Camera,CameraEntityFeature
from homeassistant.components.camera.const import CAMERA_STREAM_SOURCE_TIMEOUT
from homeassistant.components.camera.prefs import get_dynamic_camera_stream_settings
from homeassistant.components.stream.const import ATTR_SETTINGS,ATTR_STREAMS,DOMAIN as STREAM_DOMAIN,SEGMENT_DURATION_ADJUSTER
from .entity import VavaEntity,async_add_dynamic
from .hls import VavaStream
from .media import MediaBridge


async def async_setup_entry(hass,entry,async_add_entities):
    c=entry.runtime_data
    def authorized(station,slot,serial):
        cam=c.cameras().get((station,serial))
        return bool(c.last_update_success and not c.data['stations'].get(station,{}).get('stale',True) and c.data.get('permissions',1)&2 and cam and cam.get('slot')==slot)
    c.media=MediaBridge(c.poller.client,authorized)
    entry.async_on_unload(async_add_dynamic(c,async_add_entities,
        lambda station,serial:[VavaCamera(c,station,serial)] if serial and c.data.get('permissions',1)&2 else []))


class VavaCamera(VavaEntity,Camera):
    _attr_supported_features=CameraEntityFeature.STREAM
    _attr_use_stream_for_stills=False

    def __init__(self,c,station,serial):
        Camera.__init__(self)
        VavaEntity.__init__(self,c,station,serial,'live')
        self._cover=None
        self._cover_at=0
        self._cover_lock=asyncio.Lock()
        self._stream_lock=asyncio.Lock()

    @property
    def available(self):
        return super().available and bool(self.coordinator.data.get('permissions',1)&2)

    async def stream_source(self):
        if not self.available:return None
        return await self.coordinator.media.source(self.station,self.camera['slot'],self.serial)

    async def _async_get_supported_webrtc_provider(self,fn):
        """Our authenticated fMP4 bridge is an HLS input, not a go2rtc input.

        Core resolves frontend capabilities from registered providers; the old
        _attr_frontend_stream_type flag no longer opts out. Do not let an HTTP
        scheme match advertise WebRTC for this non-seekable fMP4 source.
        """
        return None

    async def async_create_stream(self):
        """Use short, camera-scoped HLS segments for our known fMP4 source.

        Core's generic stream factory exposes no per-camera segment/probe
        options. Construct its public Stream with an independent settings copy,
        and register it for the same Core shutdown handling as create_stream().
        The Core 2026.10/2026.11 tests exercise this adapter and actual HLS output.
        """
        async with self._stream_lock:
            old=self.stream
            if old is not None and not old.dynamic_stream_settings.preload_stream and (
                    not old.outputs() or all(p.idle for p in old.outputs().values())):
                # Core's old worker schedules output cleanup after it exits.
                # Reusing that object while cleanup runs can erase the new HLS
                # provider. Retire it before reconnecting and bound the registry.
                await old.stop()
                streams=self.hass.data[STREAM_DOMAIN][ATTR_STREAMS]
                if old in streams:streams.remove(old)
                self.stream=None
            if self.stream is None:
                async with asyncio.timeout(CAMERA_STREAM_SOURCE_TIMEOUT):
                    source=await self.stream_source()
                if not source:return None
                settings=copy.copy(self.hass.data[STREAM_DOMAIN][ATTR_SETTINGS])
                # Camera GOPs can be just under two seconds. A two-second
                # minimum skips that first keyframe and doubles the wait.
                settings.min_segment_duration=min(settings.min_segment_duration,1-SEGMENT_DURATION_ADJUSTER)
                if settings.ll_hls:
                    settings.part_target_duration=min(settings.part_target_duration,.5)
                    settings.hls_advance_part_limit=max(int(3/settings.part_target_duration),3)
                    settings.hls_part_timeout=2*settings.part_target_duration
                # AAC profile discovery needs a packet, not only the MP4 INIT.
                # Allow delayed audio and enough video bytes before it arrives;
                # Core drops an audio stream whose profile is still unknown.
                self.stream=VavaStream(self.hass,source,
                    pyav_options={'analyzeduration':'1500000','probesize':'524288','seekable':'0'},
                    stream_settings=settings,
                    close_source=lambda:self.coordinator.media.close_source(source),
                    dynamic_stream_settings=await get_dynamic_camera_stream_settings(self.hass,self.entity_id),
                    stream_label=self.entity_id)
                self.hass.data[STREAM_DOMAIN][ATTR_STREAMS].append(self.stream)
                self.stream.set_update_callback(self.async_write_ha_state)
            return self.stream

    async def async_camera_image(self,width=None,height=None):
        if not self.available:return None
        async with self._cover_lock:
            if time.monotonic()-self._cover_at>=15:
                self._cover=await self.coordinator.poller.client.image(
                    f'/{self.station}/cameras/{self.camera["slot"]}/{self.serial}/snapshot')
                self._cover_at=time.monotonic()
            return self._cover

    async def async_will_remove_from_hass(self):
        if self.stream:
            self.stream.dynamic_stream_settings.preload_stream=False
            await self.stream.stop()
            streams=self.hass.data[STREAM_DOMAIN][ATTR_STREAMS]
            if self.stream in streams:streams.remove(self.stream)
        self._cover=None
        await super().async_will_remove_from_hass()
