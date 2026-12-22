#!/usr/bin/env python3
"""Load the integration in real HA Core. Run in an environment with the target HA version."""
import asyncio
import copy
import json
from pathlib import Path
import secrets
import struct
import re
import subprocess
import socket
import shutil
import tempfile
import time
import unittest
import sys
from unittest.mock import patch
from aiohttp import ThreadedResolver

from aiohttp import ClientSession,web
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant import loader,auth
from homeassistant.bootstrap import async_load_base_functionality

ROOT = Path(__file__).resolve().parents[1]
class TestResolver(ThreadedResolver):
    async def real_close(self):
        await super().close()


INSTANCE = 'a'*32
SERIAL = 'SIM-CAMERA-001'


class NativeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for name in list(sys.modules):
            if name == 'custom_components' or name.startswith('custom_components.'):
                del sys.modules[name]
        dns = patch('homeassistant.helpers.aiohttp_client._async_make_resolver', side_effect=lambda hass:TestResolver())
        dns.start(); self.addCleanup(dns.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix='vava-ha-core-')
        component = Path(self.tmp.name)/'custom_components/vava_home'
        shutil.copytree(ROOT/'home-assistant/integration/custom_components/vava_home', component)
        self.token = secrets.token_hex(32)
        self.tip = 1
        self.rows = []
        self.requests = []
        self.gap = False
        self.reject = False
        self.permissions=1
        self.fail_settings=False
        self.busy_settings=0
        self.busy_writes=False
        self.command_result=None
        self.writes=[]
        self.settings={'ok':True,'desired':{'revision':7,'values':{'mirror':0,'pir-mode':{
            'mode':0,'sensitivity':2,'wait_seconds':20,'record_seconds':10}}},'settings':{'reports':{}}}
        self.snapshot = {'ok':True, 'station':'BASE_A', 'online':True, 'cache_age_ms':0, 'stale':False,
                         'cursor':'0000000000000001', 'status':{'ok':True, 'clock_valid':True, 'unix_seconds':time.time(),
                         'storage':{'available':True, 'bytes':1024, 'records':2}, 'devices':[
                          {'serial':SERIAL, 'paired':True, 'slot':0, 'state':'sleeping', 'connections':[False,False,True],
                           'battery_raw':70, 'power_raw':1, 'heartbeat_age_ms':3000, 'profile':{'name':'Test camera'}}]}}
        app = web.Application()
        app.router.add_route('*','/{path:.*}', self.source)
        self.runner = web.AppRunner(app, access_log=None,handler_cancellation=True)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        self.url = 'http://127.0.0.1:'+str(site._server.sockets[0].getsockname()[1])
        self.hass = HomeAssistant(self.tmp.name)
        self.addAsyncCleanup(self.close)
        loader.async_setup(self.hass)
        self.hass.config.skip_pip = True
        self.hass.config_entries = ConfigEntries(self.hass, {})
        await async_load_base_functionality(self.hass)
        self.hass.auth = await auth.auth_manager_from_config(self.hass, [{'type':'homeassistant'}], [])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));http_port=sock.getsockname()[1]
        self.assertTrue(await async_setup_component(self.hass,'http',{'http':{'server_host':'127.0.0.1','server_port':http_port}}))
        self.http_url='http://127.0.0.1:'+str(http_port)
        self.assertTrue(await async_setup_component(self.hass, 'vava_home', {}))

    async def close(self):
        await self.hass.async_stop(force=True)
        await self.runner.cleanup()
        self.tmp.cleanup()

    async def source(self, request):
        self.requests.append(request.path)
        if self.reject or request.headers.get('Authorization') != 'Bearer '+self.token:
            return web.json_response({'ok':False}, status=401)
        if request.path == '/api/v1/integration':
            return web.json_response({'ok':True, 'api':1, 'instance':INSTANCE, 'permissions':self.permissions,'epoch':'c'*32,'request_prefix':'d'*16,'devices':[{'id':'BASE_A','boot':'b'*32}]})
        if request.path.endswith('/commands'):
            envelope=(await request.json())['command'];self.writes.append(envelope)
            name=envelope['command']
            if name=='configure' and self.busy_writes:return web.json_response({'ok':False,'error':'device_busy'})
            if name=='settings' and self.busy_settings:
                self.busy_settings-=1
                return web.json_response({'ok':False,'error':'device_busy'})
            if name=='settings' and self.fail_settings:return web.json_response({'ok':False,'error':'temporarily_busy'},status=503)
            if name=='configure':
                if envelope.get('expected_revision')!=self.settings['desired']['revision']:
                    self.command_result={'ok':False,'error':'revision_conflict'}
                else:
                    self.settings['desired']['values'][envelope['args'][1]]=int(envelope['args'][2])
                    self.settings['desired']['revision']+=1;self.command_result={'ok':True,'station_saved':True,'camera_applied':None}
            elif name=='configure-pir':
                args=envelope['args'];mode=['battery','monitor','custom'].index(args[1])
                self.settings['desired']['values']['pir-mode']={'mode':mode,'sensitivity':int(args[2]) if mode==2 else 2,
                    'wait_seconds':int(args[3]) if mode==2 else 20,'record_seconds':int(args[4]) if mode==2 else 10}
                self.settings['desired']['revision']+=1;self.command_result={'ok':True}
            else:self.command_result=copy.deepcopy(self.settings)
            return web.json_response({'ok':True,'epoch':'c'*32,'id':'0000000000000001'})
        if '/tasks/' in request.path:
            return web.json_response({'ok':True,'state':'completed','result':json.dumps(self.command_result)})
        if request.path.endswith('/snapshot'):
            return web.Response(body=b'\xff\xd8test-cover',content_type='image/jpeg')
        if request.path.endswith('/live'):
            response=web.StreamResponse(headers={'Content-Type':'video/mp4'})
            await response.prepare(request)
            try:
                if hasattr(self,'paced_fragments'):
                    await response.write(self.paced_init)
                    for fragment in self.paced_fragments:
                        await response.write(fragment);await asyncio.sleep(.2)
                else:
                    for chunk in [self.fixture[i:i+16384] for i in range(0,len(self.fixture),16384)]:
                        await response.write(chunk);await asyncio.sleep(.03)
                # Keep an open source until the HA stream is explicitly stopped.
                while True:await response.write(b'');await asyncio.sleep(.1)
            except (ConnectionError,asyncio.CancelledError):pass
            return response
        if request.path.endswith('/state'):
            state = copy.deepcopy(self.snapshot); state['cursor'] = f'{self.tip:016x}'
            state['status_json'] = json.dumps(state.pop('status'))
            return web.json_response(state)
        after = int(request.path.rsplit('/', 1)[1], 16)
        rows = [] if self.gap else [r for r in self.rows if int(r['id'],16) > after]
        return web.json_response({'ok':True,'cursor':f'{self.tip:016x}' if self.gap else rows[-1]['id'] if rows else f'{after:016x}',
                                  'tip':f'{self.tip:016x}','more':False,'gap':self.gap,'events':rows})

    async def setup_entry(self):
        result = await self.hass.config_entries.flow.async_init('vava_home', context={'source':'user'},
                                                               data={'url':self.url, 'token':self.token})
        self.assertEqual(result['type'], 'create_entry', result)
        await self.hass.async_block_till_done()
        entry = self.hass.config_entries.async_entries('vava_home')[0]
        if not getattr(entry, 'runtime_data', None):
            self.assertTrue(await self.hass.config_entries.async_setup(entry.entry_id))
        await self.hass.async_block_till_done()
        return entry

    def matching(self, suffix):
        return next(s for s in self.hass.states.async_all() if s.entity_id.endswith(suffix))

    def detect(self, kind=5, age=0):
        self.tip += 1
        row = {'id':f'{self.tip:016x}', 'received_at':int(time.time()), 'sequence_gap':0,
               'event':{'kind':'camera_report_200', 'serial':SERIAL, 'origin':'b'*32, 'sequence':f'{self.tip:016x}',
                        'result_raw':1,'type_raw':kind,'clock_valid':True,'unix_ms':int((time.time()-age)*1000)}}
        self.rows.append(row)
        return row

    async def test_config_entities_events_dedup_freshness_and_unload(self):
        entry = await self.setup_entry()
        states = {s.entity_id:s.state for s in self.hass.states.async_all()}
        self.assertIn('70', states.values(), states)
        self.assertEqual(self.matching('_charging').state, 'on')
        self.assertEqual(self.matching('test_camera_connected').state, 'on')
        coordinator = entry.runtime_data
        self.detect()
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        event = self.matching('_detection')
        self.assertEqual(event.attributes['event_type'], 'human')
        first = event.state
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        self.assertEqual(self.matching('_detection').state, first)
        self.detect(age=120)
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        self.assertEqual(self.matching('_detection').state, first)
        self.gap = True
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        self.assertEqual(self.matching('_event_journal_gap').state, 'on')
        self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertFalse(coordinator._listeners)
        self.assertFalse(any('commands' in path or 'live' in path for path in self.requests))

    async def test_config_auth_duplicate_server_and_reauthentication(self):
        invalid = await self.hass.config_entries.flow.async_init('vava_home', context={'source':'user'},
                                data={'url':self.url, 'token':secrets.token_hex(32)})
        self.assertEqual(invalid['errors']['base'], 'invalid_auth')
        entry = await self.setup_entry()
        duplicate = await self.hass.config_entries.flow.async_init('vava_home', context={'source':'user'},
                                data={'url':self.url, 'token':self.token})
        self.assertEqual(duplicate['reason'], 'already_configured')
        self.token = secrets.token_hex(32)
        flow = await self.hass.config_entries.flow.async_init('vava_home', context={'source':'reauth','entry_id':entry.entry_id}, data=dict(entry.data))
        self.assertEqual(flow['step_id'], 'reauth_confirm')
        done = await self.hass.config_entries.flow.async_configure(flow['flow_id'], {'url':self.url, 'token':self.token})
        self.assertEqual(done['reason'], 'reauth_successful')
        await self.hass.async_block_till_done()
        self.assertEqual(entry.data['token'], self.token)

    async def test_native_camera_settings_revision_and_cleanup(self):
        self.permissions=7
        # Real encoded source for the HA Core stream worker, not a placeholder URL.
        fixture=Path(self.tmp.name)/'fixture.mp4'
        await asyncio.to_thread(subprocess.run,['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10',
            '-f','lavfi','-i','sine=frequency=500:sample_rate=48000','-t','12','-c:v','libx264','-preset','ultrafast',
            '-g','10','-c:a','aac','-movflags','frag_keyframe+empty_moov+default_base_moof','-y',str(fixture)],check=True)
        self.fixture=fixture.read_bytes()
        self.busy_settings=2
        entry=await self.setup_entry();c=entry.runtime_data
        self.assertEqual(self.busy_settings,0)
        self.assertEqual(self.matching('_working_mode').state,'battery')
        self.assertEqual(self.matching('_clip_length').state,'unavailable')
        self.assertFalse(any('/live' in path for path in self.requests))
        mirror=self.matching('_image_orientation').entity_id
        await self.hass.services.async_call('select','select_option',{'entity_id':mirror,'option':'horizontal'},blocking=True)
        self.assertEqual(self.hass.states.get(mirror).state,'horizontal')
        self.assertEqual(self.writes[-2]['expected_revision'],7)
        mode=self.matching('_working_mode').entity_id
        await self.hass.services.async_call('select','select_option',{'entity_id':mode,'option':'custom'},blocking=True)
        clip=self.matching('_clip_length').entity_id
        await self.hass.services.async_call('number','set_value',{'entity_id':clip,'value':25},blocking=True)
        self.assertEqual(float(self.hass.states.get(clip).state),25)
        self.assertEqual(self.writes[-2]['args'][1:],["custom","2","20","25"])
        self.busy_writes=True
        before_writes=len([x for x in self.writes if x['command']=='configure'])
        from homeassistant.exceptions import HomeAssistantError
        with self.assertRaises(HomeAssistantError):
            await self.hass.services.async_call('select','select_option',{'entity_id':mirror,'option':'normal'},blocking=True)
        self.assertEqual(len([x for x in self.writes if x['command']=='configure']),before_writes+1)
        self.busy_writes=False;c.settings_at.clear();await c.async_refresh();await self.hass.async_block_till_done()
        # A transient read failure retains the bounded cache; stale data expires
        # and a subsequent successful read restores availability.
        self.fail_settings=True
        c.settings_at.clear();await c.async_refresh();await self.hass.async_block_till_done()
        self.assertEqual(float(self.hass.states.get(clip).state),25)
        self.assertIsNotNone(self.hass.states.get(clip).attributes['settings_refresh_error'])
        c.settings_success_at={key:time.monotonic()-91 for key in c.settings}
        c.async_set_updated_data(c.data);await self.hass.async_block_till_done()
        self.assertEqual(self.hass.states.get(clip).state,'unavailable')
        self.fail_settings=False;c.settings_at.clear();await c.async_refresh();await self.hass.async_block_till_done()
        self.assertEqual(float(self.hass.states.get(clip).state),25)
        from homeassistant.components.camera import DATA_COMPONENT
        camera=next(iter(self.hass.data[DATA_COMPONENT].entities))
        self.assertEqual(await camera.async_camera_image(),b'\xff\xd8test-cover')
        self.assertFalse(any('/live' in path for path in self.requests))
        stream=await camera.async_create_stream();source=stream.source
        self.assertIn('127.0.0.1',source);self.assertNotIn(self.token,source)
        # A temporary source outage must not invalidate the URL HA cached.
        c.last_update_success=False
        await c.media.source('BASE_A',1,'OTHER-SERIAL')
        c.last_update_success=True
        self.assertEqual(await camera.stream_source(),source)
        output=stream.add_provider('hls');await stream.start()
        for _ in range(150):
            if output.last_segment:break
            await asyncio.sleep(.1)
        self.assertIsNotNone(output.last_segment,stream.get_diagnostics())
        await stream.stop()
        self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))
        self.assertFalse(c.media.tasks);self.assertIsNone(c.media.runner)

    async def test_bad_snapshot_does_not_advance_cursor_or_emit_detection(self):
        entry = await self.setup_entry()
        coordinator = entry.runtime_data
        before = dict(coordinator.poller.cursors)
        self.detect()
        self.snapshot['status']['devices'][0]['heartbeat_age_ms'] = None
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        self.assertFalse(coordinator.last_update_success)
        self.assertEqual(coordinator.poller.cursors, before)
        self.snapshot['status']['devices'][0]['heartbeat_age_ms'] = 3000
        await coordinator.async_refresh(); await self.hass.async_block_till_done()
        self.assertTrue(coordinator.last_update_success)
        self.assertEqual(self.matching('_detection').attributes['event_type'], 'human')

    async def test_native_frontend_stays_hls_with_global_webrtc_provider(self):
        """Exercise Core capability resolution with a go2rtc-like HTTP provider."""
        from homeassistant.components.camera import Camera,CameraEntityFeature,DATA_COMPONENT
        from homeassistant.components.camera.const import StreamType
        from homeassistant.components.camera.webrtc import CameraWebRTCProvider,async_register_webrtc_provider
        from homeassistant.auth.const import GROUP_ID_ADMIN
        supported=[];registered=[]
        class HttpProvider(CameraWebRTCProvider):
            domain='test_http_provider'
            def async_is_supported(self,source):
                supported.append(source)
                return source.startswith('http://')
            async def async_register_camera(self,camera):registered.append(camera.entity_id)
            async def async_handle_async_webrtc_offer(self,*args):raise AssertionError('VAVA must not send a WebRTC offer')
            async def async_on_webrtc_candidate(self,*args):raise AssertionError('VAVA must not send a WebRTC candidate')
        class OtherCamera(Camera):
            _attr_supported_features=CameraEntityFeature.STREAM
            _attr_name='Other HTTP camera'
            async def stream_source(self):return 'http://127.0.0.1/other-camera'
        await async_setup_component(self.hass,'camera',{})
        provider=HttpProvider()
        remove=async_register_webrtc_provider(self.hass,provider)
        self.permissions=3
        entry=await self.setup_entry()
        component=self.hass.data[DATA_COMPONENT]
        camera=next(iter(component.entities))
        other=OtherCamera()
        await component.async_add_entities([other])
        await self.hass.async_block_till_done()
        self.assertEqual(camera.camera_capabilities.frontend_stream_types,{StreamType.HLS})
        self.assertIsNone(camera.webrtc_provider)
        self.assertIs(other.webrtc_provider,provider)
        self.assertIn(StreamType.WEB_RTC,other.camera_capabilities.frontend_stream_types)
        self.assertEqual(set(supported),{'http://127.0.0.1/other-camera'})
        self.assertNotIn(camera.entity_id,registered)
        self.assertFalse(any('/live' in path for path in self.requests))
        # This is the WS capability reply the real more-info dialog consumes.
        self.assertTrue(await async_setup_component(self.hass,'websocket_api',{}))
        await self.hass.async_start()
        user=await self.hass.auth.async_create_user('Native UI test',group_ids=[GROUP_ID_ADMIN])
        refresh=await self.hass.auth.async_create_refresh_token(user,client_id=self.http_url)
        token=self.hass.auth.async_create_access_token(refresh)
        async with ClientSession() as session:
            async with session.ws_connect(self.http_url+'/api/websocket') as ws:
                await ws.receive_json();await ws.send_json({'type':'auth','access_token':token})
                self.assertEqual((await ws.receive_json())['type'],'auth_ok')
                await ws.send_json({'id':1,'type':'camera/capabilities','entity_id':camera.entity_id})
                result=await ws.receive_json()
                self.assertTrue(result['success'],result)
                self.assertEqual(result['result']['frontend_stream_types'],['hls'])
                await ws.send_json({'id':2,'type':'camera/webrtc/offer','entity_id':camera.entity_id,'offer':'v=0'})
                result=await ws.receive_json()
                self.assertFalse(result['success'],result)
                self.assertEqual(result['error']['code'],'webrtc_offer_failed')
        # Re-registering a provider after the entity exists must not change it.
        remove();await self.hass.async_block_till_done()
        remove=async_register_webrtc_provider(self.hass,provider)
        await self.hass.async_block_till_done()
        self.assertIsNone(camera.webrtc_provider)
        self.assertEqual(camera.camera_capabilities.frontend_stream_types,{StreamType.HLS})
        self.assertFalse(entry.runtime_data.media.tasks)
        remove();await self.hass.async_block_till_done()
        self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))

    async def test_paced_native_hls_startup(self):
        """Fetch real Core HLS using a live-paced source, not a fast file dump."""
        from urllib.parse import urljoin
        from homeassistant.components.camera import DATA_COMPONENT
        from homeassistant.components.stream.const import ATTR_SETTINGS,DOMAIN
        self.permissions=3
        fixture=Path(self.tmp.name)/'paced.mp4'
        await asyncio.to_thread(subprocess.run,['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10',
            '-itsoffset',str(getattr(self,'audio_delay',0)),'-f','lavfi','-i','sine=frequency=500:sample_rate=48000','-t','16','-c:v','libx264','-preset','ultrafast',
            '-g','10','-c:a','aac','-movflags','frag_keyframe+empty_moov+default_base_moof',
            '-frag_duration','200000','-y',str(fixture)],check=True)
        data=fixture.read_bytes();at=0;init=bytearray();pending=bytearray();self.paced_fragments=[]
        while at<len(data):
            size=struct.unpack_from('>I',data,at)[0];kind=data[at+4:at+8];box=data[at:at+size];at+=size
            if kind in (b'ftyp',b'moov'):init+=box
            elif kind in (b'moof',b'mdat'):
                pending+=box
                if kind==b'mdat':self.paced_fragments.append(bytes(pending));pending.clear()
        self.paced_init=bytes(init)
        entry=await self.setup_entry()
        await self.hass.async_start()
        camera=next(iter(self.hass.data[DATA_COMPONENT].entities))
        global_settings=copy.copy(self.hass.data[DOMAIN][ATTR_SETTINGS])
        stream=await camera.async_create_stream()
        self.assertEqual(self.hass.data[DOMAIN][ATTR_SETTINGS],global_settings)
        self.assertFalse(stream.dynamic_stream_settings.preload_stream)
        stream.add_provider('hls')
        self.assertFalse(any('/live' in path for path in self.requests))
        start=time.monotonic();await stream.start()
        master_url=self.http_url+stream.endpoint_url('hls')
        async with ClientSession() as session:
            async with session.get(master_url) as response:
                master=await response.text();self.assertEqual(response.status,200)
            master_seconds=time.monotonic()-start
            # The native HA player reports hasVideo from the master's CODECS,
            # then otherwise hides the live player and shows the cached poster.
            self.assertIn('#EXT-X-STREAM-INF:',master)
            self.assertRegex(master,r'CODECS="avc1\.[^,]+,mp4a\.[^"]+"')
            media_url=master_url;playlist=master
            if '#EXT-X-STREAM-INF:' in master:
                media_url=urljoin(master_url,next(line for line in master.splitlines() if line and not line.startswith('#')))
                async with session.get(media_url) as response:
                    playlist=await response.text();self.assertEqual(response.status,200)
            self.assertIn('#EXT-X-PART:',playlist)
            segment_url=re.search(r'#EXT-X-PART:[^\n]*URI="([^"]+)"[^\n]*INDEPENDENT=YES',playlist)[1]
            async with session.get(urljoin(media_url,'init.mp4')) as response:init=await response.read()
            async with session.get(urljoin(media_url,segment_url)) as response:segment=await response.read()
            # Follow LL-HLS beyond the first image and across a segment change.
            later_url=media_url.rsplit('?',1)[0]+'?_HLS_msn=1&_HLS_part=1'
            async with session.get(later_url) as response:
                later=await response.text();self.assertEqual(response.status,200)
            self.assertIn('./segment/1.1.m4s',later)
            self.assertNotEqual(later,playlist)
        sample=Path(self.tmp.name)/'hls-sample.mp4';sample.write_bytes(init+segment)
        probe=await asyncio.to_thread(subprocess.run,['ffprobe','-v','error','-show_streams','-of','json',str(sample)],
                                      check=True,capture_output=True,text=True)
        self.assertEqual({s['codec_name'] for s in json.loads(probe.stdout)['streams']},{'h264','aac'})
        await asyncio.to_thread(subprocess.run,['ffmpeg','-v','error','-i',str(sample),'-f','null','-'],check=True)
        print(json.dumps({'paced_hls_first_part_seconds':round(master_seconds,3)}),flush=True)
        self.assertLess(master_seconds,2+getattr(self,'audio_delay',0))
        await stream.stop()
        bridge=entry.runtime_data.media
        for _ in range(60):
            if not bridge.tasks:break
            await asyncio.sleep(.05)
        self.assertFalse(bridge.tasks,'Stopping a stream must release its upstream without unloading the integration')
        self.assertEqual(sum(path.endswith('/live') for path in self.requests),1)
        async with ClientSession() as session:
            async with session.get(master_url) as response:self.assertEqual(response.status,404)
        # Respect a user's explicit non-LL configuration. This also exercises
        # reconnecting the same source after stopping, without bridge leaks.
        from homeassistant.components.stream.core import STREAM_SETTINGS_NON_LL_HLS
        self.hass.data[DOMAIN][ATTR_SETTINGS]=copy.copy(STREAM_SETTINGS_NON_LL_HLS)
        camera.stream=None
        stream=await camera.async_create_stream();stream.add_provider('hls')
        self.assertTrue(stream.endpoint_url('hls').endswith('/master_playlist.m3u8'))
        async with ClientSession() as session:
            async with session.get(self.http_url+stream.endpoint_url('hls')) as response:
                master=await response.text();self.assertEqual(response.status,200)
                self.assertIn('#EXT-X-STREAM-INF:',master)
        self.assertEqual(self.hass.data[DOMAIN][ATTR_SETTINGS],STREAM_SETTINGS_NON_LL_HLS)
        await stream.stop()
        for _ in range(60):
            if not bridge.tasks:break
            await asyncio.sleep(.05)
        self.assertFalse(bridge.tasks)
        self.assertEqual(sum(path.endswith('/live') for path in self.requests),2)
        self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))
        self.assertFalse(bridge.tasks)

    async def test_delayed_audio_keeps_native_hls_audio_track(self):
        # A 32 KiB / 250 ms probe used to discard AAC permanently in Core when
        # video arrived before the first audio packet. Exercise the full stream
        # worker, master metadata and actual audio decoding, not just a header.
        self.audio_delay=1.2
        await self.test_paced_native_hls_startup()

    async def test_native_dialog_idle_release_and_reopen(self):
        from urllib.parse import urljoin
        from homeassistant.components.camera import DATA_COMPONENT
        from homeassistant.components.camera.helper import async_stream_endpoint_url
        from homeassistant.components.stream.const import ATTR_STREAMS,DOMAIN
        self.permissions=3
        fixture=Path(self.tmp.name)/'idle.mp4'
        await asyncio.to_thread(subprocess.run,['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10',
            '-f','lavfi','-i','sine=frequency=500:sample_rate=48000','-t','8','-c:v','libx264','-preset','ultrafast',
            '-g','10','-c:a','aac','-movflags','frag_keyframe+empty_moov+default_base_moof','-y',str(fixture)],check=True)
        self.fixture=fixture.read_bytes()
        entry=await self.setup_entry();await self.hass.async_start()
        camera=next(iter(self.hass.data[DATA_COMPONENT].entities))
        bridge=entry.runtime_data.media
        async with ClientSession() as session:
            first=await async_stream_endpoint_url(self.hass,camera,'hls')
            old=camera.stream
            async with session.get(urljoin(self.http_url,first)) as response:
                self.assertEqual(response.status,200);self.assertIn('CODECS=',await response.text())
            # Closing a native dialog stops fetching HLS. With no more requests,
            # its upstream must disappear within the five-second idle budget.
            for _ in range(140):
                if not bridge.tasks and not old.outputs():break
                await asyncio.sleep(.05)
            self.assertFalse(bridge.tasks)
            self.assertFalse(old.outputs())
            async with session.get(urljoin(self.http_url,first)) as response:self.assertEqual(response.status,404)
            second=await async_stream_endpoint_url(self.hass,camera,'hls')
            self.assertIsNot(camera.stream,old)
            self.assertNotEqual(first,second)
            self.assertEqual(len(self.hass.data[DOMAIN][ATTR_STREAMS]),1)
            async with session.get(urljoin(self.http_url,second)) as response:
                self.assertEqual(response.status,200)
                self.assertRegex(await response.text(),r'CODECS="avc1\.[^,]+,mp4a\.[^"]+"')
            self.assertEqual(sum(path.endswith('/live') for path in self.requests),2)
        await camera.stream.stop()
        self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))
        self.assertFalse(bridge.tasks)
        self.assertFalse(self.hass.data[DOMAIN][ATTR_STREAMS])


if __name__ == '__main__':
    unittest.main(verbosity=2)
