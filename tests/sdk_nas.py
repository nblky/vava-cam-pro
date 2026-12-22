#!/usr/bin/env python3
"""Base-owned NAS archive process; local filesystem mode for host validation."""
import hashlib
import errno
import json
import os
import platform
import subprocess
import tempfile
import time
import unittest
import sdk_uploads as uploads
sdk = uploads.sdk


class NasTests(uploads.UploadTests):
    def spawn(self,args):
        if not getattr(self,'nas_test_env',None):return super().spawn(args)
        log=tempfile.TemporaryFile()
        proc=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=log,env={**os.environ,**self.nas_test_env})
        self.procs.append(proc);self.logs.append(log);return proc

    def setUp(self):
        # NAS must work without any configured management/cloud connection.
        sdk.SDKTests.setUp(self)
        self.mount = self.root / 'nas-mount'
        self.mount.mkdir(mode=0o700)
        self.stop_proc(self.station)
        self.station_extra = ['--nas-host', 'nas.local', '--nas-export', '/archive',
            '--nas-mount', str(self.mount), '--nas-station-id', 'BASE_A', '--nas-lab-local', '1']
        self.station = self.start_station()
        self.wait(lambda: self.try_request(self.station_socket, 'status'))
        self.connect_camera()
        self.camera.auto_media = False
        self.assertTrue(sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 policy-config 0 nas=1')['ok'])

    def pir(self, nas=True, detection=None, frames=None):
        self.assertTrue(sdk.request(self.station_socket, f'if-serial SIM-EVENT-0001 policy-config 0 nas={int(nas)} mode=on')['ok'])
        first = bytearray(sdk.camera_sim.decode(sdk.camera_sim.first('SIM-EVENT-0001'))[1]); first[19]=1
        self.camera.ctrl.sendall(sdk.camera_sim.control(5, first))
        self.wait(lambda: self.local_status()['devices'][0]['recording']['active'])
        if detection is not None:
            self.report(*detection)
            self.wait(lambda: self.local_status()['devices'][0]['last_detection'] is not None)
        frames=self.frames if frames is None else frames
        self.send_frames(frames, stream=0)
        count=sum(kind!=8 for _,kind,_ in frames)
        self.wait(lambda: self.local_status()['devices'][0]['recording']['frames']==count)
        self.assertTrue(sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 arm 0 off')['ok'])
        return self.wait(lambda: sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 record-list 0')['records'])[0]

    def nas_rows(self):
        return sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 nas-list 0')['records']

    def done(self, record_id=None):
        return self.wait(lambda: next((r for r in self.nas_rows() if r['state']=='committed' and
                                      (record_id is None or r['id']==record_id)), None),45)

    def verify_mp4(self, row, source):
        dest=next(self.mount.rglob('*'+row['id']+'_motion.mp4'))
        self.assertFalse(list(self.mount.rglob('*.ts')))
        descriptor=dest.with_suffix('.meta').read_bytes()
        self.assertEqual(len(descriptor),128)
        self.assertEqual(descriptor[16:48].hex(),row['sha256'])
        original=self.probe(source);probe=self.probe(dest)
        self.assertEqual({s['codec_name'] for s in probe['streams']},{'h264','aac'})
        for stream in (0,1):
            a=[float(p['pts_time'])-1 for p in original['packets'] if p['stream_index']==stream]
            b=[float(p['pts_time']) for p in probe['packets'] if p['stream_index']==stream]
            self.assertEqual(len(a),len(b))
            for x,y in zip(a,b):self.assertAlmostEqual(x,y,places=3)
        # Compare decoded video and audio independently, including actual sample
        # contents rather than merely matching the number of media packets.
        for stream,codec in (('v','rawvideo'),('a','pcm_s16le')):
            hashes=[]
            for path in (source,dest):
                command=['ffmpeg','-v','error','-xerror','-i',str(path),'-map','0:'+stream+':0','-c:'+stream,codec]
                if stream=='v':command+=['-fps_mode','passthrough']
                hashes.append(subprocess.check_output(command+['-f','hash','-hash','sha256','-'],timeout=15))
            self.assertEqual(*hashes)
        return dest

    def test_nas_works_offline_and_commits_av_in_identity_directory(self):
        self.proxy.drop_all = True
        row = self.pir()
        self.done()
        source=self.verify_clip(row,self.frames)
        path=self.verify_mp4(row,source)
        self.assertEqual(path.relative_to(self.mount).parts[:3],('BASE_A','unsynced','SIM-EVENT-0001'))
        self.assertEqual(next(s['sample_rate'] for s in self.probe(path)['streams'] if s['codec_name']=='aac'),'8000')

        self.restart_station()
        self.done()
        self.assertEqual(len(list(self.mount.rglob('*.mp4'))), 1)
        self.assertTrue(self.local_status()['devices'][0]['policy']['nas_backup'])

    def duration_probe(self, path):
        return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_format',
            '-show_streams','-show_packets','-of','json',str(path)],timeout=20))

    def test_delayed_audio_and_variable_video_intervals_keep_duration_and_sync(self):
        frames=[];video_times=[];audio_times=[]
        for ms,kind,data in self.frames:
            # Match the camera's variable video cadence and late audio start;
            # also retain a real gap in the audio timestamps.
            if kind==8:
                ms+=833+(37 if ms>=384 else 0);audio_times.append(ms)
            else:
                ms+=len(video_times)%3*11;video_times.append(ms)
            frames.append((ms,kind,data))
        frames.sort(key=lambda f:(f[0],f[1]==8))
        row=self.pir(frames=frames);self.done(row['id'])
        mp4=self.verify_mp4(row,self.verify_clip(row,frames));probe=self.duration_probe(mp4)
        video_end=(video_times[-1]+video_times[-1]-video_times[-2])/1000
        audio_end=audio_times[-1]/1000+1024/8000
        self.assertAlmostEqual(float(probe['format']['duration']),max(video_end,audio_end),delta=.002)
        audio=next(s for s in probe['streams'] if s['codec_name']=='aac')
        self.assertAlmostEqual(float(audio['start_time']),.833,delta=.001)
        self.assertAlmostEqual(float(audio['duration']),audio_end-.833,delta=.001)
        # The MP4 movie duration is finite and each track duration excludes its
        # initial delay, while all packet PTS and decoded samples stay intact.
        for s in probe['streams']:
            packets=[p for p in probe['packets'] if p['stream_index']==s['index']]
            end=max(float(p['pts_time'])+float(p['duration_time']) for p in packets)
            self.assertAlmostEqual(float(s['start_time'])+float(s['duration']),end,delta=.002)

    def test_video_only_archive_uses_last_frame_duration(self):
        frames=[f for f in self.frames if f[1]!=8]
        row=self.pir(frames=frames);self.done(row['id'])
        path=next(self.mount.rglob('*.mp4'));probe=self.duration_probe(path)
        self.assertEqual([s['codec_name'] for s in probe['streams']],['h264'])
        expected=(frames[-1][0]+frames[-1][0]-frames[-2][0])/1000
        self.assertAlmostEqual(float(probe['format']['duration']),expected,delta=.002)
        self.assertEqual(len(probe['packets']),len(frames))
        for p,(ms,_,_) in zip(probe['packets'],frames):
            self.assertAlmostEqual(float(p['pts_time']),ms/1000,delta=.001)
        decoded=subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-f','null','-'],
                               capture_output=True,timeout=15)
        self.assertEqual(decoded.returncode,0,decoded.stderr)

    def test_nas_metadata_retains_detection_category_and_interrupted_publication_recovers(self):
        row=self.pir(detection=(1,5));self.done();dest=next(self.mount.rglob('*.mp4'));meta=dest.with_suffix('.meta')
        descriptor=meta.read_bytes();self.assertEqual(descriptor[:4],b'MVR2');self.assertEqual(descriptor[122],row['file_type'])
        self.assertEqual(bool(descriptor[123]&1),row['detection_reported'])
        self.camera.close();self.camera=None;self.stop_proc(self.station)
        # Crash after link(final), before unlink(stage). Retry recognizes only
        # the exact same inode and must not treat the two links as foreign data.
        stages=[(dest.with_suffix('.mp4.part'),dest),(meta.with_name(meta.name+'.tmp'),meta),
                (dest.with_suffix('.mp4.meta.tmp'),dest.with_suffix('.mp4.meta'))]
        for stage,final in stages:stage.hardlink_to(final)
        for path in (self.root/'station/recordings/.nas').glob('*.done'):path.unlink()
        for path in (self.root/'station/recordings/.nas/jobs').glob('*.job'):path.unlink()
        self.station=self.start_station();self.wait(lambda:self.try_request(self.station_socket,'status'));self.done()
        for stage,final in stages:
            self.assertFalse(stage.exists());self.assertEqual(final.stat().st_nlink,1)
        self.assertEqual(meta.read_bytes(),descriptor)

    def test_linked_writable_staging_cannot_truncate_other_files(self):
        row=self.pir();self.done();dest=next(self.mount.rglob('*.mp4'))
        self.camera.close();self.camera=None;self.stop_proc(self.station)
        outside=self.root/'unrelated';outside.write_bytes(b'preserve unrelated content')
        dest.unlink();dest.with_suffix('.mp4.meta').unlink();dest.with_suffix('.mp4.part').hardlink_to(outside)
        for pattern in ('*.done','jobs/*.job'):
            for path in (self.root/'station/recordings/.nas').glob(pattern):path.unlink()
        self.station=self.start_station();self.wait(lambda:self.try_request(self.station_socket,'status'))
        self.wait(lambda:any(r['error_code']==25 for r in self.nas_rows()))
        self.assertEqual(outside.read_bytes(),b'preserve unrelated content');self.assertFalse(dest.exists())
        source=self.root/'station/recordings'/('vrec-'+row['id']+'.ts')
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),row['sha256'])

    def test_disabled_nas_does_not_import_history(self):
        self.pir(nas=False)
        self.assertTrue(sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 policy-config 0 nas=1')['ok'])
        self.restart_station()
        time.sleep(1.2)
        self.assertEqual(self.nas_rows(), [])
        self.assertEqual(list(self.mount.rglob('*.mp4')), [])

    def test_private_receipts_work_without_hardlink_support(self):
        library=self.root/('fault.dylib' if platform.system()=='Darwin' else 'fault.so')
        subprocess.run(['cc','-dynamiclib' if platform.system()=='Darwin' else '-shared','-fPIC',
                        str(sdk.ROOT/'tests/storage_fault.c'),'-o',str(library)],check=True,timeout=30)
        marker=self.root/'no-hard-links';marker.write_text('linkat:'+str(errno.EOPNOTSUPP))
        self.nas_test_env={('DYLD_INSERT_LIBRARIES' if platform.system()=='Darwin' else 'LD_PRELOAD'):str(library),
                          'MYVAVA_TEST_FAIL_MARKER':str(marker),
                          'MYVAVA_TEST_FAIL_DIRECTORY':str((self.root/'station/recordings').resolve())}
        self.restart_station()
        # The identity is already paired; reconnect on the formal network.
        self.camera=sdk.camera_sim.Camera('127.0.0.1',self.local_status()['ports'],'SIM-EVENT-0001',b'\0\0\0\1\x65test',False)
        self.camera.auto_media=False
        row=self.pir();self.done()
        receipt=self.root/'station/recordings/.nas'/(row['id']+'.done')
        self.assertEqual(receipt.stat().st_size,160)
        self.assertFalse(receipt.with_name(receipt.name+'.tmp').exists())
        self.restart_station();self.done();self.assertEqual(len(list(self.mount.rglob('*.mp4'))),1)

    def test_missing_mount_fails_without_blocking_controls_and_recovers(self):
        self.mount.rmdir()
        row = self.pir()
        failed = self.wait(lambda: next((r for r in self.nas_rows() if r['state']=='retry_wait'), None))
        self.assertEqual(failed['error_code'], 21)
        self.assertTrue(sdk.request(self.station_socket, 'if-serial SIM-EVENT-0001 configure 0 mirror 3')['ok'])
        self.wait(lambda: 11 in self.camera.events)
        self.mount.mkdir(mode=0o700)
        self.restart_station()
        # Restoring a usable mount resumes automatically. A mount-health
        # probe must not make the copy wait for another 30-second cycle.
        self.wait(lambda: any(r['state']=='committed' for r in self.nas_rows()),10)
        self.verify_mp4(row,self.verify_clip(row,self.frames))

    def test_symlink_destination_does_not_escape_mount(self):
        outside = self.root / 'outside'; outside.mkdir(mode=0o700)
        (self.mount / 'BASE_A').symlink_to(outside, target_is_directory=True)
        self.pir()
        self.wait(lambda: any(r['error_code']==22 for r in self.nas_rows()))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue(sdk.request(self.station_socket, 'status')['ok'])

    def test_committed_destination_conflict_is_not_overwritten(self):
        row = self.pir(); self.done()
        dest = next(self.mount.rglob('*.mp4')); damaged=bytearray(dest.read_bytes()); damaged[500]^=1; dest.write_bytes(damaged)
        self.camera.close(); self.camera=None
        self.stop_proc(self.station)
        for path in (self.root/'station/recordings/.nas').glob('*.done'): path.unlink()
        for path in (self.root/'station/recordings/.nas/jobs').glob('*.job'): path.unlink()
        self.station = self.start_station()
        self.wait(lambda: self.try_request(self.station_socket, 'status'))
        self.wait(lambda: any(r['error_code']==23 for r in self.nas_rows()))
        self.assertEqual(dest.read_bytes(), damaged)
        source=self.root/'station/recordings'/('vrec-'+row['id']+'.ts')
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), row['sha256'])

    def test_mp4_conflict_is_preserved_and_missing_manifest_recovers(self):
        row=self.pir();self.done();dest=next(self.mount.rglob('*.mp4'));original=dest.read_bytes()
        marker=dest.with_name(dest.name+'.meta');self.assertTrue(marker.exists())
        def retry_from_source():
            if self.camera:self.camera.close();self.camera=None
            self.stop_proc(self.station)
            for ext in ('*.done','jobs/*.job'):
                for path in (self.root/'station/recordings/.nas').glob(ext):path.unlink()
            self.station=self.start_station()
        marker.unlink();retry_from_source();self.done();self.assertEqual(dest.read_bytes(),original);self.assertTrue(marker.exists())
        damaged=bytearray(original);damaged[-10]^=1;dest.write_bytes(damaged);retry_from_source()
        self.wait(lambda:any(r['state'] in ('failed','retry_wait') for r in self.nas_rows()))
        self.assertEqual(dest.read_bytes(),damaged)
        self.assertTrue(sdk.request(self.station_socket,'status')['ok'])

    def test_legacy_ts_is_preserved_but_not_used_for_mp4_recovery(self):
        row=self.pir();self.done();dest=next(self.mount.rglob('*.mp4'))
        original=dest.read_bytes()
        self.camera.close();self.camera=None;self.stop_proc(self.station)
        # A legacy TS may be corrupt. Regenerate from the authenticated local
        # recording, without overwriting or deleting that existing NAS file.
        legacy=dest.with_suffix('.ts');legacy.write_bytes(b'legacy data to preserve')
        dest.unlink();dest.with_suffix('.mp4.meta').unlink()
        for pattern in ('*.done','jobs/*.job'):
            for path in (self.root/'station/recordings/.nas').glob(pattern):path.unlink()
        self.station=self.start_station();self.wait(lambda:self.try_request(self.station_socket,'status'));self.done()
        self.assertEqual(dest.read_bytes(),original)
        self.assertEqual(legacy.read_bytes(),b'legacy data to preserve')

    def test_changed_nas_destination_does_not_retarget_pending_clip(self):
        self.mount.rmdir(); self.pir()
        self.wait(lambda: any(r['state']=='retry_wait' for r in self.nas_rows()))
        self.camera.close(); self.camera=None; self.stop_proc(self.station)
        self.mount.mkdir(mode=0o700)
        self.station_extra += ['--nas-export', '/different']
        self.station = self.start_station()
        self.wait(lambda: self.try_request(self.station_socket, 'status'))
        self.wait(lambda: any(r['state']=='destination_changed' for r in self.nas_rows()))
        self.assertEqual(list(self.mount.iterdir()), [])

    def test_cloud_upload_and_nas_backup_complete_independently(self):
        self.files=self.root/'remote-files'; self.files.mkdir(mode=0o700)
        self.stop_proc(self.server)
        self.server_extra=['--file-dir',str(self.files)]
        self.server=self.start_server(); self.ready_remote()
        self.cloud(True)
        row=self.pir(); self.done(); self.committed()
        cloud=self.files/('BASE_A.'+row['id']+'.ts')
        self.assertEqual(hashlib.sha256(cloud.read_bytes()).hexdigest(),row['sha256'])
        self.verify_mp4(row,cloud)
        self.assertEqual(self.remote()[0]['sha256'],row['sha256'])
        self.assertTrue(sdk.request(self.station_socket,'if-serial SIM-EVENT-0001 record-delete 0 '+row['id'])['ok'])
        # Source deletion retains transfer outcomes. Explicit forgetting is
        # permitted only once the source has gone, preventing accidental resend.
        self.assertEqual(self.uploads()[0]['state'],'committed')
        self.assertEqual(self.nas_rows()[0]['state'],'committed')
        for channel in ['upload-task','nas-task']:
            self.assertTrue(sdk.request(self.station_socket,f'if-serial SIM-EVENT-0001 {channel} 0 {row["id"]} forget')['ok'])
        self.wait(lambda:not list((self.root/'station/recordings/.remote').glob('*.done')) and
                  not list((self.root/'station/recordings/.nas').glob('*.done')))
        self.assertTrue(cloud.exists())
        self.assertEqual(len(list(self.mount.rglob('*.mp4'))),1)

    def test_pending_nas_recovers_without_sdk_server_configuration(self):
        self.mount.rmdir(); row=self.pir()
        self.wait(lambda:any(r['state']=='retry_wait' for r in self.nas_rows()))
        self.camera.close(); self.camera=None; self.stop_proc(self.station)
        self.mount.mkdir(mode=0o700)
        self.station=self.spawn([sdk.STATION,'--state-dir',str(self.root/'station'),
            '--control-port','0','--media-port','0','--alive-port','0',
            '--password-file',str(self.root/'wifi.key'),'--lab-ip-association',*self.station_extra])
        self.wait(lambda:self.try_request(self.station_socket,'status'))
        self.assertFalse(self.local_status()['server_connection']['enabled'])
        self.wait(lambda:self.local_status()['storage_workers']['nas_ready'])
        self.done()
        self.verify_mp4(row,self.verify_clip(row,self.frames))

    def test_camera_serial_cannot_become_a_parent_directory(self):
        self.camera.close(); self.camera=None
        state=self.local_status()
        self.assertTrue(sdk.request(self.station_socket,'pair-open 30')['ok'])
        self.camera=sdk.camera_sim.Camera('127.0.0.1',state['ports'],'..',b'\0\0\0\1\x65test',True)
        self.camera.auto_media=False
        self.assertTrue(sdk.request(self.station_socket,'if-serial .. policy-config 1 nas=1 mode=on')['ok'])
        first=bytearray(sdk.camera_sim.decode(sdk.camera_sim.first('..'))[1]); first[19]=1
        self.camera.ctrl.sendall(sdk.camera_sim.control(5,first))
        self.wait(lambda:self.local_status()['devices'][1]['recording']['active'])
        self.send_frames(self.frames,stream=0)
        self.wait(lambda:self.local_status()['devices'][1]['recording']['frames']==15)
        self.assertTrue(sdk.request(self.station_socket,'if-serial .. arm 1 off')['ok'])
        self.wait(lambda:any(r['state']=='committed' for r in sdk.request(self.station_socket,'if-serial .. nas-list 1')['records']))
        paths=list(self.mount.rglob('*.mp4')); self.assertEqual(len(paths),1)
        self.assertEqual(paths[0].relative_to(self.mount).parts[:3],('BASE_A','unsynced','%2e%2e'))

    def nas_status(self):
        return sdk.request(self.station_socket,'nas-status')

    def test_runtime_configuration_revision_capacity_and_restart(self):
        self.wait(lambda:self.nas_status()['ready'])
        status=self.command('nas-status');self.assertGreater(status['total_bytes'],0)
        self.assertEqual(status['archive_formats'],['mp4'])
        self.assertEqual(status['format'],'mp4-h264-aac')
        self.assertGreater(status['available_bytes'],0)
        self.assertFalse(self.command('nas-config 0 1 nas.local /archive')['ok'])
        self.assertEqual(self.command(f'nas-config {status["revision"]} 1 different.local /new')['error'],
                         'disable_and_unmount_nas_before_target_change')
        self.assertTrue(self.command(f'nas-control {status["revision"]} unmount')['ok'])
        self.wait(lambda:self.nas_status()['phase']=='disabled')
        revision=self.nas_status()['revision']
        self.assertTrue(self.command(f'nas-config {revision} 1 different.local /new')['ok'])
        self.wait(lambda:self.nas_status()['ready'])
        saved=self.nas_status();self.restart_station()
        self.wait(lambda:self.nas_status()['ready'])
        actual=self.nas_status()
        self.assertEqual((actual['host'],actual['export'],actual['revision']),
                         (saved['host'],saved['export'],saved['revision']))
        self.assertEqual((self.root/'station/nas-config.bin').stat().st_size,1024)

    def test_failed_probe_and_retry_do_not_block_control(self):
        self.wait(lambda:self.nas_status()['ready'])
        self.mount.chmod(0o500);self.addCleanup(lambda:self.mount.chmod(0o700))
        revision=self.nas_status()['revision']
        self.assertTrue(self.command(f'nas-control {revision} probe')['ok'])
        self.wait(lambda:self.nas_status()['phase']=='retry_wait')
        self.assertFalse(self.nas_status()['ready'])
        self.assertTrue(self.command('if-serial SIM-EVENT-0001 settings 0')['ok'])
        self.mount.chmod(0o700)
        self.assertTrue(self.command(f'nas-control {revision} retry')['ok'])
        self.wait(lambda:self.nas_status()['ready'])
        self.assertEqual(self.nas_status()['error'],'')
        self.assertFalse(list(self.mount.glob('.myvava-probe-*')))

    def test_configuration_survives_absent_tf_and_pending_jobs_stay_at_old_target(self):
        self.mount.chmod(0o500);self.addCleanup(lambda:self.mount.chmod(0o700))
        row=self.pir();self.wait(lambda:any(r['state']=='retry_wait' for r in self.nas_rows()))
        self.assertTrue(self.command(f'nas-control {self.nas_status()["revision"]} unmount')['ok'])
        self.wait(lambda:self.nas_status()['phase']=='disabled')
        self.assertTrue(self.command(f'nas-config {self.nas_status()["revision"]} 1 another.local /new')['ok'])
        self.wait(lambda:any(r['state']=='destination_changed' for r in self.nas_rows()))
        self.mount.chmod(0o700)
        self.assertTrue(self.command(f'nas-control {self.nas_status()["revision"]} retry')['ok'])
        self.wait(lambda:self.nas_status()['ready'])
        self.assertFalse(sdk.request(self.station_socket,f'if-serial SIM-EVENT-0001 nas-task 0 {row["id"]} retry')['ok'])
        directory=self.root/'station/recordings';directory.rename(self.root/'removed-tf')
        directory.symlink_to(self.root/'missing-card')
        self.wait(lambda:not self.local_status()['storage']['available'])
        self.assertEqual(self.command('nas-status')['host'],'another.local')
        self.assertTrue(self.command('if-serial SIM-EVENT-0001 settings 0')['ok'])
        self.assertFalse(list(self.mount.rglob('*.mp4')))

    def test_corrupt_nas_configuration_keeps_device_control_available(self):
        self.wait(lambda:self.nas_status()['ready'])
        self.assertTrue(self.command(f'nas-control {self.nas_status()["revision"]} unmount')['ok'])
        self.wait(lambda:self.nas_status()['phase']=='disabled')
        self.camera.close();self.camera=None;self.stop_proc(self.station)
        path=self.root/'station/nas-config.bin';original=path.read_bytes();bad=bytearray(original);bad[40]^=1;path.write_bytes(bad)
        self.station=self.start_station();self.ready_remote()
        status=self.command('nas-status');self.assertEqual(status['error'],'nas_configuration_corrupt')
        self.assertFalse(status['ready']);self.assertEqual(path.read_bytes(),bad)
        self.assertTrue(self.command('pair-open 30')['ok'])
        self.assertEqual(self.command(f'nas-config {status["revision"]} 1 nas.local /archive')['error'],'nas_configuration_corrupt')
        self.assertEqual(path.read_bytes(),bad)
        self.stop_proc(self.station);path.write_bytes(original);self.station=self.start_station()
        self.wait(lambda:self.nas_status()['phase']=='disabled')


if __name__ == '__main__':
    suite=unittest.TestSuite(NasTests(name) for name in NasTests.__dict__ if name.startswith('test_'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
