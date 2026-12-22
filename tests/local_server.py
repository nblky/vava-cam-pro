#!/usr/bin/env python3
"""Single-process L5 service with no PSK, upstream listener or real camera."""
import http.client
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
# Reuse the A/V fixture, which takes Agent and Server paths at import time.
# The standalone suite uses no Agent binary.
if len(sys.argv)==2:
    sys.argv.insert(1,sys.argv[1])
from sdk_clips import ClipTests, sdk
from sdk_web import WebTests


class LocalServerTests(ClipTests):
    web = WebTests.web
    login = WebTests.login
    submit_web = WebTests.submit_web
    serial = 'SIM-EVENT-0001'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='hs03-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.camera = None
        self.server_socket = self.root/'server.sock'
        self.station_socket = self.root/'cameras/control.sock'
        self.password = 'Synthetic-Local-Password'
        self.private('admin.password', self.password+'\n')
        self.private('arp', 'IP address HW type Flags HW address Mask Device\n127.0.0.1 0x1 0x2 02:00:00:00:00:01 * lo\n')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            self.web_port = listener.getsockname()[1]
        self.args = [sdk.SERVER, '--local', '--state-dir', str(self.root), '--camera-bind', '127.0.0.1',
                     '--control-port', '0', '--media-port', '0', '--alive-port', '0', '--rtsp-port', '0',
                     '--neighbor-file', str(self.root/'arp'), '--web-port', str(self.web_port),
                     '--web-admin-password-file', str(self.root/'admin.password'), '--media-ffmpeg', shutil.which('ffmpeg'),
                     '--web-dir', str(Path(sdk.SERVER).parent.parent/'server-web')]
        self.start()

    def start(self):
        self.server = subprocess.Popen(self.args, cwd=self.root)
        self.addCleanup(self.stop)
        self.wait(lambda: self.server_socket.exists() and self.station_socket.exists())
        self.token = self.login()
        self.api = '/api/v1/devices/local'
        directory = self.web('/api/v1/devices', token=self.token)[1]
        self.assertEqual(directory['transport'], 'local')
        self.assertEqual([d['id'] for d in directory['devices']], ['local'])
        self.boot = directory['devices'][0]['boot']
        self.assertFalse(self.local_status()['server_connection']['enabled'])

    def stop(self):
        if self.camera:
            self.camera.close()
            self.camera = None
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.assertEqual(self.server.wait(timeout=8), 0)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
                self.fail('local server failed to shut down')

    def wait(self, check, seconds=8):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            self.assertIsNone(self.server.poll())
            if self.camera:
                self.camera.step(.005)
                for cmd, data in self.camera.received_control[self.handled:]:
                    if cmd in (11, 17):
                        self.camera.ctrl.sendall(sdk.camera_sim.control(cmd, data))
                self.handled = len(self.camera.received_control)
            value = check()
            if value:
                return value
            time.sleep(.015)
        self.fail('timeout: '+str(check.__code__.co_firstlineno))

    def command(self, name, *args, guarded=False, revision=None):
        command = {'command':name, 'args':list(args)}
        if guarded:
            command['camera_serial'] = self.serial
        if revision is not None:
            command['expected_revision'] = revision
        code, task, body = self.submit_web(self.token, command, 'local')
        self.assertEqual(code, 200, task)
        self.assertTrue(task['ok'], task)
        path = self.api+'/tasks/'+task['epoch']+'/'+task['id']
        result = self.wait(lambda: (r:=self.web(path, token=self.token)[1]).get('state')=='completed' and r)
        self.last_task = (task['id'], body)
        return json.loads(result['result'])

    def enroll(self):
        offer = self.command('pair-open','60')
        self.assertTrue(offer['local_pairing'])
        self.assertNotIn('pair_password', offer)
        self.handled = 0
        self.camera = sdk.camera_sim.Camera('127.0.0.1',self.local_status()['ports'],self.serial,b'',True)
        self.camera.auto_media = False
        self.wait(lambda:self.device()['paired'] and all(self.device()['connections']))

    def device(self):
        return self.local_status()['devices'][0]

    def test_enroll_configure_and_restore(self):
        self.enroll()
        status=self.command('status')
        self.assertTrue(status['network']['local_pairing'])
        self.assertEqual(status['devices'][0]['battery_raw'],80)
        settings=self.command('settings','0',guarded=True)
        reply=self.command('configure','0','mirror','1',guarded=True,revision=settings['desired']['revision'])
        self.assertTrue(reply['ok'],reply)
        ident,body=self.last_task
        repeated=self.web(self.api+'/commands',body,self.token)[1]
        self.assertTrue(repeated['duplicate'])
        self.assertEqual(repeated['id'],ident)
        self.wait(lambda:any(cmd==11 for cmd,_ in self.camera.received_control))
        self.assertEqual(sum(cmd==11 for cmd,_ in self.camera.received_control),1)
        self.assertFalse(self.command('configure','0','mirror','2',guarded=True,revision=settings['desired']['revision'])['ok'])
        self.stop()
        self.start()
        self.assertEqual(self.device()['serial'],self.serial)
        self.assertEqual(self.command('settings','0',guarded=True)['desired']['values']['mirror'],1)
        self.assertFalse(self.local_status()['pairing']['active'])

    def test_admin_can_forget_locally_without_reset_and_enroll_again(self):
        self.enroll()
        self.assertTrue(self.command('name','0','56617661',guarded=True)['ok'])
        self.assertTrue(self.command('arm','0','diagnostic',guarded=True)['ok'])
        self.assertEqual(self.command('arm','0','retry',guarded=True)['error'],'managed_policy_required')
        WebTests.user(self,self.token,'operator','operator','local')
        operator=self.login('operator','Synthetic-User-Password')
        cmd={'command':'forget','args':['0'],'camera_serial':self.serial}
        self.assertEqual(self.submit_web(operator,cmd,'local')[0],403)
        self.assertEqual(sdk.request(self.station_socket,'forget 0')['error'],'camera_identity_required')
        self.assertEqual(sdk.request(self.station_socket,'if-serial OTHER forget 0')['error'],'camera_identity_changed')
        self.assertTrue(self.command('pair-open','60')['ok'])
        self.assertEqual(self.command('forget','0',guarded=True)['error'],'pair_operation_active')
        self.assertTrue(self.command('pair-close')['ok'])
        cam,self.camera=self.camera,None
        self.addCleanup(cam.close)
        result=self.command('forget','0',guarded=True)
        self.assertTrue(result['ok'],result)
        self.assertFalse(result['camera_reset_sent'])
        self.assertTrue(result['recordings_preserved'])
        self.assertEqual(self.local_status()['removal']['action'],'forget')
        # The daemon terminates the sockets. No factory reset or pairing clear
        # is allowed in queued data, including after the last simulated step.
        inbound=bytes(cam.control_buffer)
        while part:=cam.ctrl.recv(4096):
            inbound+=part
        self.assertEqual(len(inbound)%128,0)
        for i in range(0,len(inbound),128):
            cam.received_control.append(sdk.camera_sim.decode(inbound[i:i+128]))
        self.assertFalse({4,22}.intersection(n for n,_ in cam.received_control))
        cam.close()
        self.stop()
        self.start()
        self.assertEqual(self.local_status()['devices'],[])
        self.enroll()
        self.assertTrue(self.device()['policy']['managed'])
        self.assertNotIn('Vava',str(self.device()))

    def test_preview_import_is_explicit_and_never_arms_on_restart(self):
        self.enroll()
        self.stop()
        old=self.root/'preview'
        new=self.root/'imported'
        old.mkdir(mode=0o700)
        source=self.root/'cameras/registry.bin'
        self.assertTrue((self.root/'cameras/policies.bin').is_file())
        shutil.copy2(source,old/'registry.bin')
        before=(old/'registry.bin').read_bytes()
        bad=subprocess.run(self.args+['--camera-state-dir',str(old)],timeout=5,capture_output=True)
        self.assertNotEqual(bad.returncode,0)
        self.assertIn(b'--import-preview',bad.stderr)
        migrate=[sdk.SERVER,'--import-preview',str(old),str(new)]
        subprocess.run(migrate,check=True)
        self.assertNotEqual(subprocess.run(migrate,capture_output=True).returncode,0)
        self.assertEqual(list(old.iterdir()),[old/'registry.bin'])
        self.assertEqual((old/'registry.bin').read_bytes(),before)
        self.assertEqual((new/'registry.bin').read_bytes(),before)
        self.args+=['--camera-state-dir',str(new)]
        self.station_socket=new/'control.sock'
        self.start()
        self.assertFalse(self.device()['policy']['managed'])
        self.assertEqual(self.device()['policy']['idle_seconds'],15)
        self.assertTrue(self.command('idle-sleep','0','2',guarded=True)['ok'])
        # Startup may be complete for longer than the idle threshold while
        # the camera is still rebuilding its Wi-Fi offload session.
        before=time.monotonic()
        self.wait(lambda:time.monotonic()-before>2.2)
        self.handled=0
        connected=time.monotonic()
        self.camera=sdk.camera_sim.Camera('127.0.0.1',self.local_status()['ports'],self.serial,b'',False)
        self.wait(lambda:self.device()['heartbeat_current'])
        self.wait(lambda:403 in self.camera.events)
        self.assertGreater(time.monotonic()-connected,1.8)
        self.wait(lambda:self.device()['state']=='sleep_observed')
        self.assertNotIn(17,self.camera.events)
        self.assertNotIn(43,self.camera.events)

    def test_media_before_control_on_restart(self):
        self.enroll()
        self.stop()
        self.start()
        control,media,_=self.local_status()['ports']
        with socket.create_connection(('127.0.0.1',media),timeout=3) as video:
            self.wait(lambda:self.device()['connections']==[False,True,False])
            since=time.monotonic()
            self.wait(lambda:time.monotonic()-since>10.5,13)
            self.assertEqual(self.device()['connections'],[False,True,False])
            self.assertFalse(self.device()['control_ready'])
            with socket.create_connection(('127.0.0.1',control),timeout=3) as ctrl:
                ctrl.sendall(sdk.camera_sim.control(0,bytes(24)))
                self.wait(lambda:self.device()['heartbeat_current'])
                self.assertEqual(self.device()['connections'],[True,True,False])
                self.assertFalse(self.device()['first_connect_current'])
                self.assertNotIn('media_control_timeout',self.device()['error'])

    def test_manual_wake_does_not_start_video(self):
        self.enroll()
        self.camera.sleep()
        self.wait(lambda:self.device()['state']=='sleep_observed')
        self.assertTrue(self.command('wake','0',guarded=True)['ok'])
        self.wait(lambda:self.device()['control_ready'])
        self.assertIn('wakeup',self.camera.events)
        self.assertNotIn(102,self.camera.events)
        self.assertFalse(self.device()['viewers'])

    def test_unanswered_arm_attempts_release_idle_sleep(self):
        self.enroll()
        self.assertTrue(sdk.request(self.station_socket,'idle-sleep 0 2')['ok'])
        self.wait(lambda:self.device()['policy']['delivery']=='echo_observed_effect_unknown')
        self.assertTrue(sdk.request(self.station_socket,'arm 0 on 3')['ok'])
        self.camera.events.clear()
        # A camera may keep sending heartbeats without echoing the PIR command.
        # Deliberately bypass wait(), which echoes all 17s on a healthy camera.
        until=time.monotonic()+20
        while 403 not in self.camera.events and time.monotonic()<until:
            self.camera.step(.05)
        self.assertEqual(self.camera.events.count(17),3)
        self.assertIn(403,self.camera.events)
        self.assertEqual(self.device()['policy']['delivery'],'retry_exhausted')

    def test_low_power_status_and_live(self):
        self.enroll()
        self.assertTrue(self.device()['policy']['managed'])
        self.assertEqual(self.device()['policy']['idle_seconds'],15)
        sdk.request(self.station_socket,'idle-sleep 0 2')
        self.wait(lambda:self.device()['state']=='sleep_observed')
        for _ in range(3):
            self.assertEqual(self.command('status')['devices'][0]['state'],'sleep_observed')
        self.assertNotIn('wakeup',self.camera.events)
        c=http.client.HTTPConnection('127.0.0.1',self.web_port,timeout=8)
        self.addCleanup(c.close)
        c.request('POST',self.api+'/live',json.dumps(dict(slot=0,serial=self.serial,boot=self.boot,talk=False,format='ts')),
                  {'Authorization':'Bearer '+self.token,'Content-Type':'application/json'})
        self.wait(lambda:self.camera.live)
        self.assertIn('wakeup',self.camera.events)
        for cycle in range(2):
            for ms,kind,data in self.frames:
                self.send_frames([(cycle*1280+ms,kind,data)])
                time.sleep(.025)
        response=c.getresponse()
        self.assertEqual(response.status,200)
        raw=response.read1(32768)+response.read1(32768)
        response.close(); c.close()
        path=self.root/'live.ts'; path.write_bytes(raw)
        self.assertEqual({s['codec_name'] for s in self.probe(path)['streams']},{'aac','h264'})
        self.wait(lambda:self.device()['state']=='sleep_observed',12)
        self.assertEqual(self.device()['connections'],[False,False,True])

    def test_local_archive_is_independent_of_cloud_rate(self):
        import hashlib
        self.enroll()
        def ctl(command):
            return sdk.request(self.station_socket, 'if-serial '+self.serial+' '+command)
        self.assertTrue(sdk.request(self.station_socket, 'upload-rate 1')['ok'])
        self.assertTrue(ctl('policy-config 0 mode=on cloud=1')['ok'])
        first=bytearray(sdk.camera_sim.decode(sdk.camera_sim.first(self.serial))[1])
        first[19]=1
        self.camera.ctrl.sendall(sdk.camera_sim.control(5, first))
        self.wait(lambda:self.device()['recording']['active'])
        self.report(1,5)
        self.wait(lambda:self.device()['last_detection'] is not None)
        keyframe=next(payload for _,kind,payload in self.frames if kind==1)
        self.send_frames([(i*10,1,keyframe) for i in range(600)],stream=0)
        self.wait(lambda:self.device()['recording']['frames']==600)
        self.assertTrue(ctl('arm 0 off')['ok'])
        row=self.wait(lambda:ctl('record-list 0')['records'])[0]
        self.assertGreater(row['bytes'],512*1024)
        # A remote upload at the configured rate would take over eight minutes.
        self.wait(lambda:any(x['state']=='committed' and x['id']==row['id']
                             for x in ctl('upload-list 0')['uploads']),15)
        code,raw,_=self.web(self.api+'/files/'+row['id']+'/download',token=self.token)
        self.assertEqual(code,200)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])

    def test_confirmed_event_archive_and_playback(self):
        import hashlib
        self.enroll()
        def ctl(command):
            return sdk.request(self.station_socket, 'if-serial '+self.serial+' '+command)
        self.assertTrue(ctl('policy-config 0 mode=on cloud=1')['ok'])
        first=bytearray(sdk.camera_sim.decode(sdk.camera_sim.first(self.serial))[1])
        first[19]=1
        self.camera.ctrl.sendall(sdk.camera_sim.control(5, first))
        self.wait(lambda:self.device()['recording']['active'])
        self.report(1,5)
        self.wait(lambda:self.device()['last_detection'] is not None)
        self.send_frames(self.frames,stream=0)
        self.wait(lambda:self.device()['recording']['frames']==15)
        self.assertTrue(ctl('arm 0 off')['ok'])
        row=self.wait(lambda:ctl('record-list 0')['records'])[0]
        self.wait(lambda:any(x['state']=='committed' for x in ctl('upload-list 0')['uploads']),18)
        saved=sdk.request(self.server_socket,'files local 0')['files']
        self.assertEqual([item['id'] for item in saved],[row['id']])
        path=self.api+'/files/'+row['id']
        self.assertEqual(self.web(path+'/download')[0],401)
        code,raw,_=self.web(path+'/download',token=self.token)
        self.assertEqual(code,200)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])
        self.assertTrue(self.web(path+'/thumbnail',token=self.token)[1].startswith(b'\xff\xd8'))
        self.assertIn(b'ftyp',self.web(path+'/playback',token=self.token)[1][:32])
        self.drain_events()
        self.stop()
        self.start()
        self.assertEqual(self.web(path+'/download',token=self.token)[1],raw)
        self.assertTrue(self.device()['policy']['cloud_upload'])
        self.assertTrue(self.command('forget','0',guarded=True)['recordings_preserved'])
        self.assertEqual(self.web(path+'/download',token=self.token)[1],raw)
        self.assertEqual(ctl('record-list 0')['records'][0]['id'],row['id'])


if __name__ == '__main__':
    suite=unittest.TestSuite(LocalServerTests(n) for n in sorted(LocalServerTests.__dict__) if n.startswith('test_'))
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
