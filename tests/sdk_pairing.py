#!/usr/bin/env python3
import socket
import subprocess
import sys
import time
import unittest
from sdk_integration import ROOT,SDKTests,request,camera_sim
class PairingTests(SDKTests):
    def test_identify_only_never_releases_a_wifi_offer(self):
        neighbors=self.private('neighbors','127.0.0.1 0x1 0x2 02:00:00:00:00:ab * br-pair\n')
        self.station_extra=['--neighbor-file',str(neighbors)]
        self.restart()
        self.assertTrue(request(self.station_socket,'pair-identify 20')['ok'])
        with camera_sim.connect('127.0.0.1',self.local_status()['ports'][0]) as c:
            c.sendall(camera_sim.guest('SIM-ONLY'))
            self.wait(lambda:request(self.station_socket,'pair-candidates')['candidates'])
            ticket=request(self.station_socket,'pair-candidates')['candidates'][0]['ticket']
            self.assertEqual(request(self.station_socket,'pair-approve '+ticket)['error'],'identify_only_window')
            self.assertTrue(request(self.station_socket,'pair-close')['ok'])
            self.assertEqual(c.recv(128),b'')
        args=[sys.executable,str(ROOT/'tools/pair_camera.py'),'--socket',str(self.station_socket),'--identify-only']
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as tool:
            try:
                self.wait(lambda:self.op()['phase']=='waiting_camera')
                self.assertFalse(request(self.station_socket,'pair-close 0000000000000000')['ok'])
                with camera_sim.connect('127.0.0.1',self.local_status()['ports'][0]) as c:
                    c.sendall(camera_sim.guest('SIM-LOOKUP'))
                    self.assertEqual(c.recv(128),b'')
                out,err=tool.communicate(timeout=5)
                self.assertEqual(tool.returncode,0,err)
                self.assertIn('LOOKUP',out)
                self.assertIn('**:**:**:00:00:ab',out)
                self.assertNotIn('SyntheticWifiPass',out)
                self.assertNotIn('SIM-LOOKUP',out)
                self.assertEqual(self.op()['phase'],'cancelled')
                self.assertEqual(self.local_status()['devices'],[])
            finally:
                if tool.poll() is None:tool.terminate()

    def test_review_rechecks_mac_and_binds_approval_to_one_live_request(self):
        mac='02:00:00:00:00:ab'
        def entry(address):return '127.0.0.1 0x1 0x2 '+address+' * br-pair\n'
        neighbors=self.private('neighbors',entry(mac))
        self.station_extra=['--ssid','Home IoT','--neighbor-file',str(neighbors)]
        self.restart()
        def ctl(cmd):return request(self.station_socket,cmd)
        def candidates():return ctl('pair-candidates')['candidates']
        port=self.local_status()['ports'][0]
        def guest():
            c=camera_sim.connect('127.0.0.1',port);self.addCleanup(c.close)
            c.sendall(camera_sim.guest('SIM-REVIEW'))
            self.wait(lambda:len(candidates())==1)
            return c,candidates()[0]
        self.assertTrue(ctl('pair-review 30')['ok'])
        a,first=guest()
        self.assertEqual((first['serial'],first['mac']),('SIM-REVIEW',mac))
        self.assertEqual(self.local_status()['devices'],[])
        self.assertNotIn(first['ticket'],str(self.local_status()))
        self.assertNotIn('SyntheticWifiPass',str(first))
        a.settimeout(0.15)
        with self.assertRaises(socket.timeout):a.recv(1)
        neighbors.write_text(entry(mac)+entry('02:00:00:00:00:ac'))
        self.assertFalse(ctl('pair-approve '+first['ticket'])['ok'])
        self.assertEqual(a.recv(128),b'')
        neighbors.write_text(entry(mac))
        b,second=guest()
        b.close();self.wait(lambda:not candidates())
        c,third=guest()
        self.assertFalse(ctl('pair-approve '+second['ticket'])['ok'])
        c.sendall(camera_sim.guest('SIM-REVIEW',seed=55))
        self.assertTrue(ctl('pair-approve '+third['ticket'])['offer_queued'])
        self.assertFalse(ctl('pair-approve '+third['ticket'])['ok'])
        cmd,p=camera_sim.decode(camera_sim.read_exact(c,128))
        self.assertEqual((cmd,p[8:40],p[40:72]),(401,camera_sim.text32('Home IoT'),camera_sim.text32('SyntheticWifiPass')))
        c.sendall(camera_sim.control(402))
        self.wait(lambda:self.op()['phase']=='waiting_formal_connection')
        c.close()
        with camera_sim.connect('127.0.0.1',port) as formal:
            formal.sendall(camera_sim.control(1,p[4:8]+camera_sim.text32('SIM-REVIEW')))
            self.assertEqual(camera_sim.decode(camera_sim.read_exact(formal,128))[0],2)
            formal.sendall(camera_sim.control(3))
            self.wait(lambda:self.op()['phase']=='completed')

    def test_review_does_not_survive_expiry_or_cancellation(self):
        neighbors=self.private('neighbors','127.0.0.1 0x1 0x2 02:00:00:00:00:ab * br-pair\n')
        self.station_extra=['--neighbor-file',str(neighbors)];self.restart()
        def ctl(cmd):return request(self.station_socket,cmd)
        port=self.local_status()['ports'][0]
        for duration in ('1','30'):
            self.assertTrue(ctl('pair-review '+duration)['ok'])
            with camera_sim.connect('127.0.0.1',port) as c:
                c.sendall(camera_sim.guest('SIM-HOLD'))
                self.wait(lambda:ctl('pair-candidates').get('candidates'))
                ticket=ctl('pair-candidates')['candidates'][0]['ticket']
                if duration=='30':self.assertTrue(ctl('pair-close')['ok'])
                self.assertEqual(c.recv(128),b'')
            self.assertFalse(ctl('pair-approve '+ticket)['ok'])
            self.assertEqual(self.local_status()['devices'],[])

    def test_home_wifi_offer_follows_camera_mac_across_pair_and_formal_networks(self):
        neighbors=self.private('neighbors','')
        mac='02:00:00:00:00:ab'
        name='Home IoT'
        self.station_extra=['--ssid',name,'--pair-camera-mac',mac.upper(),'--neighbor-file',str(neighbors)]
        self.restart()
        self.assertTrue(request(self.station_socket,'pair-open 30')['ok'])
        port=self.local_status()['ports'][0]
        def entry(address):
            return '127.0.0.1 0x1 0x2 '+address+' * br-test\n'
        for entries in ('',entry('02:00:00:00:00:aa'),entry(mac)+entry('02:00:00:00:00:aa')):
            neighbors.write_text(entries)
            with camera_sim.connect('127.0.0.1',port) as temp:
                temp.sendall(camera_sim.guest('SIM-OTHER'))
                self.assertEqual(temp.recv(128),b'')
        neighbors.write_text(entry(mac))
        with camera_sim.connect('127.0.0.1',port) as temp:
            temp.sendall(camera_sim.guest('SIM-HOME'))
            cmd,p=camera_sim.decode(camera_sim.read_exact(temp,128))
            self.assertEqual(cmd,401)
            self.assertEqual(p[8:40],camera_sim.text32(name))
            self.assertEqual(p[40:72],camera_sim.text32('SyntheticWifiPass'))
            temp.sendall(camera_sim.control(402))
            self.wait(lambda:self.op()['phase']=='waiting_formal_connection')
        neighbors.write_text(entry(mac).replace('br-test','br-home'))
        with camera_sim.connect('127.0.0.1',port) as formal:
            formal.sendall(camera_sim.control(1,p[4:8]+camera_sim.text32('SIM-HOME')))
            self.assertEqual(camera_sim.decode(camera_sim.read_exact(formal,128))[0],2)
            formal.sendall(camera_sim.control(3))
            self.wait(lambda:self.op()['phase']=='completed')
        self.assertNotIn('SyntheticWifiPass',str(self.local_status()))

    def test_home_wifi_options_reject_invalid_fields(self):
        self.stop_proc(self.station)
        for key,values in [('--ssid',['', 'a'*32, 'network\n']),
                           ('--pair-camera-mac',['bad','00:00:00:00:00:00','ff:ff:ff:ff:ff:ff','01:23:45:67:89:ab'])]:
            for value in values:
                self.station_extra=[key,value]
                self.assertEqual(self.start_station(wait_ready=False).wait(timeout=5),2)

    def test_original_serial_pairing_credentials_and_validation(self):
        self.station_extra=['--pairing-serial','0123456789ABCDEFG12345678']
        self.restart()
        opened=request(self.station_socket,'pair-open 30')
        self.assertEqual(opened['pair_ssid'],'VAPair-12345678')
        self.assertEqual(opened['pair_password'],'va781256')
        request(self.station_socket,'pair-close')
        self.station_extra=['--pairing-serial','0123456789ABCDEFGAbCdEfGh']
        self.restart()
        opened=request(self.station_socket,'pair-open 30')
        self.assertEqual(opened['pair_ssid'],'VAPair-AbCdEfGh')
        self.assertEqual(opened['pair_password'],'vaGhAbEf')
        self.stop_proc(self.station)
        for serial in ('short','0123456789ABCDEFG1234567!'):
            self.station_extra=['--pairing-serial',serial]
            self.assertEqual(self.start_station(wait_ready=False).wait(timeout=5),2)
    def op(self):return self.local_status()['pairing']
    def restart(self):
        self.stop_proc(self.station);self.station=self.start_station();self.wait(lambda:self.try_request(self.station_socket,'status'))
    def test_pair_stages_and_temporary_ap_close_before_formal_ack(self):
        opened=request(self.station_socket,'pair-open 30');self.assertTrue(opened['ok']);self.assertNotEqual(opened['operation_id'],'0'*16)
        self.assertEqual(request(self.station_socket,'pair-open 30')['error'],'pair_operation_active')
        port=self.local_status()['ports'][0];c=socket.create_connection(('127.0.0.1',port),timeout=3);self.addCleanup(c.close)
        c.sendall(camera_sim.guest('SIM-PAIR-1'));cmd,p=camera_sim.decode(camera_sim.read_exact(c,128));self.assertEqual(cmd,401)
        self.assertEqual(self.op()['phase'],'credentials_sent')
        c.sendall(camera_sim.control(402));self.wait(lambda:self.op()['phase']=='waiting_formal_connection')
        self.assertEqual(self.local_status()['pair_window_ms'],0)
        slot=int.from_bytes(p[4:8],'little');payload=slot.to_bytes(4,'little')+camera_sim.text32('SIM-PAIR-1')
        c.sendall(camera_sim.control(1,payload));self.assertEqual(camera_sim.decode(camera_sim.read_exact(c,128))[0],2)
        self.assertEqual(self.op()['phase'],'waiting_confirmation')
        c.sendall(camera_sim.control(3));self.wait(lambda:self.op()['phase']=='completed')
        self.assertEqual(self.op()['id'],opened['operation_id']);c.close();self.restart()
        self.assertEqual(self.op()['phase'],'completed');self.assertTrue(self.local_status()['devices'][0]['paired'])
    def test_restart_never_reopens_ap_and_recovers_durable_formal_intent(self):
        opened=request(self.station_socket,'pair-open 30');port=self.local_status()['ports'][0]
        _,c=camera_sim.pair('127.0.0.1',port,'SIM-RECOVER',ack=False);c.close();self.restart()
        self.assertEqual(self.op()['phase'],'interrupted');self.assertEqual(self.op()['id'],opened['operation_id']);self.assertEqual(self.local_status()['pair_window_ms'],0)
        self.assertFalse(self.local_status()['devices'][0]['paired'])
        c=socket.create_connection(('127.0.0.1',self.local_status()['ports'][0]),timeout=3);self.addCleanup(c.close);c.sendall(camera_sim.first('SIM-RECOVER'))
        self.assertEqual(camera_sim.decode(camera_sim.read_exact(c,128))[0],6);self.wait(lambda:self.op()['phase']=='completed')
    def test_expiry_cancel_and_corrupt_state_are_explicit(self):
        request(self.station_socket,'pair-open 1');self.wait(lambda:self.op()['phase']=='expired',3)
        self.assertEqual(self.local_status()['pair_window_ms'],0)
        request(self.station_socket,'pair-open 30');self.assertTrue(request(self.station_socket,'pair-close')['ok']);self.assertEqual(self.op()['phase'],'cancelled')
        self.stop_proc(self.station);path=self.root/'station/pairing.bin';data=bytearray(path.read_bytes());data[40]^=1;path.write_bytes(data)
        proc=self.start_station(wait_ready=False);self.assertNotEqual(proc.wait(timeout=5),0);self.assertEqual(path.read_bytes(),bytes(data))
if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(PairingTests(n) for n in sorted(PairingTests.__dict__) if n.startswith('test_')))
    raise SystemExit(not result.wasSuccessful())
