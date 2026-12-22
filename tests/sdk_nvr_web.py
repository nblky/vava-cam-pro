#!/usr/bin/env python3
"""Real HTTP session vault and HTTPS copy receipts using simulated cameras."""
import hashlib
import http.client
import http.server
import json
import os
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from sdk_live import LiveTests
from sdk_clips import sdk
from continuous_media import fixtures, records

class NvrWebTests(LiveTests):
    def test_shared_agent_source_preserves_preference_and_serves_nvr_and_two_viewers(self):
        self.prepare()
        capabilities=self.web('/api/v1/media-capabilities',token=self.token)[1]
        if not capabilities['shared_live'] or not capabilities['transcode']:self.skipTest('shared transcoding not built')
        serial='SIM-EVENT-0001';endpoint='/api/v1/devices/BASE_A';password='Synthetic-NVR-password-long'
        self.assertTrue(self.command(f'if-serial {serial} configure 0 quality 1')['ok'])
        self.wait(lambda:any(c==10 for c,_ in self.camera.received_control))
        payload=[p for c,p in self.camera.received_control if c==10][-1]
        self.assertEqual(struct.unpack_from('<I',payload,4)[0],1)
        self.camera.ctrl.sendall(sdk.camera_sim.control(10,payload))
        self.wait(lambda:not self.command(f'if-serial {serial} settings 0')['settings']['pending'])
        preference=self.command(f'if-serial {serial} settings 0')['desired']
        count=sum(c==10 for c,_ in self.camera.received_control)
        self.assertEqual(self.web('/api/v1/recording-vault/setup',{'password':password},self.token)[0],200)
        code,settings,_=self.web(endpoint+'/nvr',dict(serial=serial,slot=0,revision=0,enabled=True,encrypted=True),self.token)
        self.assertEqual(code,200,settings);revision=settings['cameras'][0]['revision']
        connections=[self.live(format='shared-v2') for _ in range(2)]
        responses=[c.getresponse() for c in connections]
        self.assertTrue(all(r.status==200 for r in responses))
        self.assertEqual(self.web(endpoint+'/live/'+responses[1].getheader('X-Myvava-Lease')+'/quality',{'quality':2},self.token)[0],200)
        chunks=[[],[]];failures=[];done=threading.Event()
        def read(index):
            try:
                while not done.is_set():
                    data=responses[index].read1(32768)
                    if not data:break
                    chunks[index].append(data)
            except http.client.IncompleteRead as e:
                if e.partial:chunks[index].append(e.partial)
                if not done.is_set():failures.append(e)
            except Exception as e:
                if not done.is_set():failures.append(e)
        threads=[threading.Thread(target=read,args=(i,)) for i in range(2)]
        for thread in threads:thread.start()
        try:
            self.wait(lambda:sum(c==10 for c,_ in self.camera.received_control)>count)
            payload=[p for c,p in self.camera.received_control if c==10][-1]
            self.assertEqual(struct.unpack_from('<I',payload,4)[0],0)
            self.camera.ctrl.sendall(sdk.camera_sim.control(10,payload));self.wait(lambda:self.camera.live)
            samples=fixtures(self.root/'shared-input',[0]*4)
            for ms,kind,payload,_ in samples:
                self.send_frames([(ms,kind,payload)]);self.camera.step(.035)
            self.wait(lambda:self.web(endpoint+'/nvr',token=self.token)[1]['cameras'][0]['active'])
            self.assertEqual(self.local_status()['devices'][0]['viewers'],1)
            desired=self.command(f'if-serial {serial} settings 0')['desired']
            self.assertEqual(desired['revision'],preference['revision']);self.assertEqual(desired['values'],preference['values'])
            self.assertEqual(sum(c==10 for c,_ in self.camera.received_control),count+1)
            self.assertEqual(self.web(endpoint+'/nvr',dict(serial=serial,slot=0,revision=revision,enabled=False,encrypted=True),self.token)[0],200)
            self.wait(lambda:not self.web(endpoint+'/nvr',token=self.token)[1]['cameras'][0]['active'])
            self.assertEqual(self.web(endpoint+'/nvr-recordings',token=self.token)[0],423)
            self.assertEqual(self.web('/api/v1/recording-vault/unlock',{'password':password},self.token)[0],200)
            row=self.web(endpoint+'/nvr-recordings',token=self.token)[1]['records'][0]
            self.assertEqual(row['state'],'committed');self.assertTrue(row['encrypted'])
            timeline=endpoint+f'/record-timeline?storage=server_recording&from={row["unix_seconds"]-1}&to={row["unix_seconds"]+86400}'
            code,summary,_=self.web(timeline,token=self.token);self.assertEqual(code,200);self.assertEqual(summary['total'],1)
            self.assertTrue(any(b[2]&16 for b in summary['buckets']))
            self.assertEqual(self.web(timeline+'&from=1',token=self.token)[0],400)
            self.assertEqual(self.web('/api/v1/recording-vault/lock',{},self.token)[0],200)
            self.assertEqual(self.web(timeline,token=self.token)[0],423)
            time.sleep(1.05);self.assertEqual(self.web('/api/v1/recording-vault/unlock',{'password':password},self.token)[0],200)

            code,ts,_=self.web(endpoint+'/nvr-recordings/'+row['id']+'/download',token=self.token);self.assertEqual(code,200)
            target=self.root/'shared-nvr.ts';target.write_bytes(ts)
            video=next(s for s in self.probe(target)['streams'] if s['codec_type']=='video');self.assertEqual((video['width'],video['height']),(1920,1080))
            done.set();self.web('/api/v1/logout',{},self.token)
            for thread in threads:thread.join(5)
            self.assertFalse(any(t.is_alive() for t in threads));self.assertEqual(failures,[])
            for raw,dimensions in zip(chunks,[(1280,720),(640,360)]):
                output=records(b''.join(raw));config=json.loads(next(data for kind,_,data in output if kind==1))
                self.assertEqual((config['width'],config['height']),dimensions)
            self.wait(self.released,5)
        finally:
            done.set()
            for response in responses:response.close()
            for connection in connections:connection.close()
            for thread in threads:thread.join(5)

    def test_vault_is_per_login_and_restart_locks_persistent_sessions(self):
        row=self.pir_clip();self.committed();token=self.login()
        vault='/api/v1/recording-vault';files='/api/v1/devices/BASE_A/files'
        self.assertEqual(self.web(vault+'/setup',{'password':'short'},token)[0],400)
        password='Synthetic-recording-password-unique'
        self.assertEqual(self.web(vault+'/setup',{'password':password},token)[0],200)
        self.assertEqual(self.web(files,token=token)[0],423)
        self.assertEqual(self.web(files+'/'+row['id']+'/download',token=token)[0],423)
        self.assertEqual(self.web(vault+'/unlock',{'password':password},token)[0],200)
        self.assertEqual(self.web(files,token=token)[0],200)
        timeline=f'/api/v1/devices/BASE_A/record-timeline?storage=cloud&from={row["unix_seconds"]-1}&to={row["unix_seconds"]+86400}'
        code,summary,_=self.web(timeline,token=token);self.assertEqual(code,200);self.assertEqual(summary['total'],int(row['clock_valid']));self.assertEqual(summary['unknown_clock'],int(not row['clock_valid']))
        self.assertEqual(self.web(timeline.replace('storage=cloud','storage=tf_export'),token=token)[0],400)

        second=self.login();self.assertEqual(self.web(files,token=second)[0],423);self.assertEqual(self.web(timeline,token=second)[0],423)
        self.assertEqual(self.web(vault+'/lock',{},token)[0],200)
        self.assertEqual(self.web(files,token=token)[0],423)
        time.sleep(1.05);self.assertEqual(self.web(vault+'/unlock',{'password':password},token)[0],200)
        self.stop_proc(self.server);self.server=self.start_server();self.ready_remote()
        self.assertEqual(self.web('/api/v1/session',token=token)[0],200)
        self.assertEqual(self.web(files,token=token)[0],423)
        self.assertEqual(self.web(vault+'/setup',{'password':password},token)[0],409)
        self.assertFalse(any(password.encode() in p.read_bytes() for p in (self.root/'server').rglob('*') if p.is_file()))

    def test_external_https_digest_retry_restart_and_independent_switches(self):
        token=self.login();endpoint='/api/v1/devices/BASE_A/external-storage'
        code,status,_=self.web(endpoint,token=token);self.assertEqual(code,200,status)
        if not status['available']:self.skipTest('libcurl support not built')
        received={};bad=[True]
        class Receiver(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_PUT(self):
                data=self.rfile.read(int(self.headers['Content-Length']))
                if self.headers.get('Authorization')!='Bearer synthetic-storage-token':self.send_error(403);return
                digest=hashlib.sha256(data).hexdigest()
                if digest!=self.headers.get('X-Content-SHA256'):self.send_error(400);return
                received[self.path]=data;self.send_response(201);self.send_header('Content-Length','0');self.send_header('X-Content-SHA256','0'*64 if bad[0] else digest);self.end_headers()
        with tempfile.TemporaryDirectory(prefix='vava-copy-tls-') as tmp:
            root=Path(tmp);cert=root/'cert.pem';key=root/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,capture_output=True)
            receiver=http.server.ThreadingHTTPServer(('127.0.0.1',0),Receiver);context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key);receiver.socket=context.wrap_socket(receiver.socket,server_side=True);thread=threading.Thread(target=receiver.serve_forever,daemon=True);thread.start()
            old=os.environ.get('VAVA_UPLOAD_CA_FILE');os.environ['VAVA_UPLOAD_CA_FILE']=str(cert)
            try:
                self.stop_proc(self.server);self.server=self.start_server();self.ready_remote()
                body=dict(revision=0,url=f'https://127.0.0.1:{receiver.server_port}/objects',token='synthetic-storage-token',cloud=True,nvr=False)
                self.assertEqual(self.web(endpoint,{**body,'url':'http://untrusted.example/path'},token)[0],400)
                self.assertEqual(self.web(endpoint,body,token)[0],200)
                self.assertEqual(self.web(endpoint,body,token)[0],409)
                row=self.pir_clip();self.committed()
                def state():return self.web(endpoint,token=token)[1]
                retry=self.wait(lambda:next((j for j in state()['jobs'] if j['state']=='retry_wait'),None),30)
                self.assertGreaterEqual(retry['attempts'],1)
                saved=state()
                self.assertEqual(self.web(endpoint,{**body,'revision':saved['revision'],'token':''},token)[0],200)
                unchanged=state()
                self.assertEqual(unchanged['revision'],saved['revision'])
                self.assertTrue(unchanged['token_set'])
                self.assertEqual(len(unchanged['jobs']),1)
                self.assertNotEqual(unchanged['jobs'][0]['state'],'destination_changed')
                self.stop_proc(self.server);self.server=self.start_server();self.ready_remote();bad[0]=False
                done=self.wait(lambda:next((j for j in state()['jobs'] if j['state']=='committed'),None),30)
                self.assertEqual(done['source'],'cloud');self.assertEqual(len(state()['jobs']),1)
                self.assertNotIn('synthetic-storage-token',str(state()))
                self.assertEqual(len(self.remote()),1)
                objects=[v for k,v in received.items() if k.endswith('.blob')]
                self.assertEqual(len(objects),1);self.assertEqual(objects[0],(self.files/('BASE_A.'+row['id']+'.ts')).read_bytes())
                self.assertFalse(self.web('/api/v1/devices/BASE_A/nvr',token=token)[1]['cameras'])
            finally:
                receiver.shutdown();receiver.server_close();thread.join(3)
                if old is None:os.environ.pop('VAVA_UPLOAD_CA_FILE',None)
                else:os.environ['VAVA_UPLOAD_CA_FILE']=old

    def test_external_copy_requires_one_exact_receipt_in_final_response_headers(self):
        token=self.login();endpoint='/api/v1/devices/BASE_A/external-storage'
        if not self.web(endpoint,token=token)[1]['available']:self.skipTest('libcurl support not built')
        mode=['interim'];received=[]
        class Receiver(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_PUT(self):
                data=self.rfile.read(int(self.headers['Content-Length']))
                digest=hashlib.sha256(data).hexdigest();received.append((mode[0],self.path))
                if mode[0]=='interim':
                    self.wfile.write(('HTTP/1.1 103 Early Hints\r\nX-Content-SHA256: '+digest+'\r\n\r\n').encode())
                self.send_response(201);self.send_header('Content-Length','0')
                if mode[0]=='suffix':self.send_header('X-Content-SHA256',digest+'unexpected')
                elif mode[0]=='duplicate':
                    self.send_header('X-Content-SHA256',digest);self.send_header('X-Content-SHA256',digest)
                elif mode[0]=='valid':self.send_header('X-Content-SHA256',digest.upper())
                self.end_headers()
        with tempfile.TemporaryDirectory(prefix='vava-receipt-tls-') as tmp:
            root=Path(tmp);cert=root/'cert.pem';key=root/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,capture_output=True)
            receiver=http.server.ThreadingHTTPServer(('127.0.0.1',0),Receiver);context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key);receiver.socket=context.wrap_socket(receiver.socket,server_side=True)
            thread=threading.Thread(target=receiver.serve_forever,daemon=True);thread.start()
            old=os.environ.get('VAVA_UPLOAD_CA_FILE');os.environ['VAVA_UPLOAD_CA_FILE']=str(cert)
            try:
                self.stop_proc(self.server);self.server=self.start_server();self.ready_remote()
                self.assertEqual(self.web(endpoint,dict(revision=0,url=f'https://127.0.0.1:{receiver.server_port}/objects',token='',cloud=True,nvr=False),token)[0],200)
                self.pir_clip();self.committed();attempts=0
                for invalid in ('interim','suffix','duplicate'):
                    mode[0]=invalid
                    def attempted():
                        jobs=self.web(endpoint,token=token)[1]['jobs']
                        return next((j for j in jobs if j['attempts']>attempts and j['state'] in ('committed','retry_wait')),None)
                    job=self.wait(attempted,30)
                    self.assertEqual(job['state'],'retry_wait',invalid)
                    attempts=job['attempts']
                mode[0]='valid'
                self.wait(lambda:next((j for j in self.web(endpoint,token=token)[1]['jobs'] if j['state']=='committed'),None),30)
                self.assertTrue(any(m=='valid' and p.endswith('.json') for m,p in received))
            finally:
                receiver.shutdown();receiver.server_close();thread.join(3)
                if old is None:os.environ.pop('VAVA_UPLOAD_CA_FILE',None)
                else:os.environ['VAVA_UPLOAD_CA_FILE']=old

if __name__=='__main__':
    suite=unittest.TestSuite(NvrWebTests(n) for n in sorted(NvrWebTests.__dict__) if n.startswith('test_'))
    result=unittest.TextTestRunner(verbosity=2).run(suite);raise SystemExit(not result.wasSuccessful())
