#!/usr/bin/env python3
"""HS03 power, PIR and live wake recovery using only loopback sockets."""
import http.client
import json
import struct
import time
import unittest

from local_server import LocalServerTests, sdk


class HS03PowerTests(LocalServerTests):
    def setUp(self):
        super().setUp()
        self.enroll()
        self.camera.last_heart = float('inf')
        self.camera.last_sleep = float('inf')
        # Drain the simulator's automatic 80% heartbeat before counting replies
        # to the test's explicit reports. Pairing may finish before its ACK.
        self.wait(lambda: 0 in self.camera.events)

    def events_for(self, kind):
        self.drain_events()
        page = sdk.request(self.server_socket, 'events local 0000000000000000')
        return [row['event'] for row in page['events'] if row['event']['kind'] == kind]

    def open_live(self):
        self.camera.last_heart = self.camera.last_sleep = 0
        c = http.client.HTTPConnection('127.0.0.1', self.web_port, timeout=8)
        self.addCleanup(c.close)
        body = dict(slot=0, serial=self.serial, boot=self.boot, talk=False, format='ts')
        c.request('POST', self.api+'/live', json.dumps(body),
                  {'Authorization':'Bearer '+self.token, 'Content-Type':'application/json'})
        self.wait(lambda: self.camera.live and 20 in self.camera.events)
        return c

    def live_key_requests(self):
        return sum(cmd == 20 and struct.unpack_from('<I', data)[0] == 1
                   for cmd, data in self.camera.received_control)

    def test_wake_and_repeated_first_do_not_restart_healthy_live(self):
        self.camera.sleep()
        self.wait(lambda: self.device()['state'] == 'sleep_observed')
        c = self.open_live()
        self.assertIn('wakeup', self.camera.events)
        self.camera.ctrl.sendall(sdk.camera_sim.first(self.serial))
        self.wait(lambda: 6 in self.camera.events)
        self.assertEqual(self.camera.events.count(102), 1)
        # A full GOP, including dependent frames, must keep the source healthy.
        for ms, kind, data in self.frames:
            self.send_frames([(ms, kind, data)])
            self.camera.step(.11)
        response = c.getresponse()
        self.addCleanup(response.close)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.read1(188)[0], 0x47)
        self.assertEqual(self.live_key_requests(), 1)
        self.assertNotIn(500, self.camera.events)

    def test_stalled_live_has_bounded_retries_until_video_recovers(self):
        c = self.open_live()
        key = self.frames[0][2]
        audio = next(data for _, kind, data in self.frames if kind == 8)
        # Keep heartbeats, live audio and recording video flowing. Corrupt
        # stream 1 packets must neither prove recovery nor bypass the budget.
        start = time.monotonic()
        while (ms := int((time.monotonic()-start)*1000)) < 8600:
            self.send_frames([(ms, 1, key)], stream=0)
            self.send_frames([(ms, 8, audio), (ms, 1, b'bad')])
            until = time.monotonic()+.25
            self.wait(lambda: time.monotonic() >= until)
        self.assertTrue(self.device()['heartbeat_current'])
        self.assertEqual(self.live_key_requests(), 4)  # startup plus three retries
        self.assertTrue(sdk.request(self.station_socket, 'if-serial '+self.serial+' iframe 0')['ok'])
        self.wait(lambda: self.live_key_requests() == 5, 1)
        self.send_frames([(10000, 1, key)])
        response = c.getresponse()
        self.addCleanup(response.close)
        self.assertEqual(response.status, 200)
        self.wait(lambda: self.live_key_requests() == 6, 3)
        self.assertEqual(self.camera.events.count(102), 1)
        self.assertNotIn(500, self.camera.events)

    def report_power(self, battery, supply, expected, voltage=3700, temperature=25, ele=0):
        replies = self.camera.events.count(0)
        heartbeat = struct.pack('<iBBHIiII', -42, battery, supply, 0, voltage, temperature, ele, 0)
        self.camera.ctrl.sendall(sdk.camera_sim.control(0, heartbeat))
        self.wait(lambda: self.camera.events.count(0) > replies)
        status = self.device()
        self.assertTrue(status['heartbeat_current'])
        self.assertFalse(status['presence_stale'])
        self.assertIs(status['battery_low'], expected)
        self.assertEqual((status['battery_raw'], status['power_raw']), (battery, supply))

    def test_charge_curve_follows_voltage_even_if_camera_holds_discharge_level(self):
        for voltage,estimate in [(3848,33),(3859,37),(3860,37),(3887,44),(3625,0),
                                 (4197,83),(4198,98),(0,None),(0xffffffff,None)]:
            self.report_power(85,1,False,voltage)
            d=self.device()
            self.assertEqual(d['charge_percent'],estimate)
            self.assertEqual(d['battery_samples'][0]['charge_percent'],estimate)
            self.assertEqual(d['battery_samples'][0]['percent'],85)
        self.assertEqual([s['charge_percent'] for s in d['battery_samples'][:7]],
                         [None,98,83,0,44,37,33])
        self.report_power(100,1,False,4197)
        self.assertIsNone(self.device()['charge_percent'])
        self.report_power(85,0,False,3848)
        self.assertIsNone(self.device()['charge_percent'])
        self.report_power(85,1,False,3848)
        self.stop()
        self.start()
        d=self.device()
        self.assertIsNone(d['charge_percent'])
        self.assertEqual(d['battery_samples'][0]['charge_percent'],33)

    def test_charge_history_coalesces_and_restores_only_historical_samples(self):
        for level in range(20,30):
            self.report_power(level, 1, False)
        self.report_power(29, 0, False)
        self.report_power(29, 0, False, 3421, -5, 0xffffffff)
        samples = self.command('status')['devices'][0]['battery_samples']
        self.assertEqual([s['percent'] for s in samples], [29,29,28,27,26,25,24,23])
        self.assertEqual([s['power_raw'] for s in samples[:2]], [0,1])
        self.assertEqual((samples[0]['voltage_raw'],samples[0]['temperature_raw'],samples[0]['ele_raw']),
                         (3421,-5,4294967295))
        self.camera.sleep()
        self.wait(lambda: self.device()['state']=='sleep_observed')
        self.assertEqual(self.device()['battery_samples'],samples)
        self.assertNotIn('wakeup',self.camera.events)
        self.stop()
        self.start()
        d = self.device()
        self.assertEqual(d['battery_samples'],samples)
        self.assertEqual(d['heartbeat_age_ms'],-1)
        self.assertFalse(d['heartbeat_current'])
        self.assertIsNone(d['battery_low'])
        self.assertEqual(d['presence_age_ms'],-1)
        self.stop()
        (self.root/'cameras/battery.cache').write_bytes(b'incomplete')
        self.start()
        self.assertEqual(self.device()['battery_samples'],[])

    def test_low_battery_latch_survives_reconnect_and_requires_valid_charge(self):
        self.report_power(16, 0, False)
        self.report_power(8, 255, None)
        self.report_power(101, 0, None)
        self.assertEqual(self.events_for('camera_low_battery'), [])
        self.report_power(15, 0, True)
        self.report_power(18, 0, False)
        self.report_power(13, 0, True)
        self.report_power(255, 1, None)
        self.camera.drop('ctrl')
        self.camera.drop('av')
        self.wait(lambda: not self.device()['control_ready'])
        self.camera.start_control()
        self.assertFalse(self.device()['heartbeat_current'])
        self.assertIsNone(self.device()['battery_low'])
        self.report_power(12, 0, True)
        events = self.events_for('camera_low_battery')
        self.assertEqual([e['result_raw'] for e in events], [15])
        self.assertEqual(events[0]['category'], 'system')
        self.assertEqual(events[0]['serial'], self.serial)
        self.report_power(12, 1, False)
        self.report_power(0, 0, True)
        self.report_power(0, 0, True)
        self.assertEqual([e['result_raw'] for e in self.events_for('camera_low_battery')], [0, 15])

    def test_complete_sleep_refreshes_presence_but_not_battery(self):
        self.report_power(42, 0, False)
        self.camera.sleep()
        self.wait(lambda: self.device()['state'] == 'sleep_observed')
        before = self.wait(lambda: (d := self.device())['presence_age_ms'] >= 100 and d)
        self.camera.alive.sendall(b'\x00sl')
        pending = self.wait(lambda: (d := self.device())['presence_age_ms'] >= 200 and d)
        original_gap = before['heartbeat_age_ms']-before['presence_age_ms']
        self.assertEqual(pending['heartbeat_age_ms']-pending['presence_age_ms'], original_gap)
        self.assertEqual(pending['alive_age_ms'], pending['presence_age_ms'])
        self.camera.alive.sendall(b'eep\x00')
        state = self.wait(lambda: (d := self.device())['heartbeat_age_ms']-d['presence_age_ms'] > original_gap and d)
        self.assertEqual(state['alive_age_ms'], state['presence_age_ms'])
        self.assertFalse(state['heartbeat_current'])
        self.assertIsNone(state['battery_low'])
        self.assertEqual(state['battery_raw'], 42)
        self.assertGreaterEqual(state['heartbeat_age_ms'], 200)
        self.assertEqual(state['connections'], [False, False, True])
        self.assertNotIn('wakeup', self.camera.events)

    def test_only_first_one_marks_a_pir_wake_in_each_generation(self):
        payload = bytearray(sdk.camera_sim.decode(sdk.camera_sim.first(self.serial))[1])
        for value in (2, 255, 1, 1):
            replies = self.camera.events.count(6)
            payload[19] = value
            self.camera.ctrl.sendall(sdk.camera_sim.control(5, payload))
            self.wait(lambda: self.camera.events.count(6) > replies)
            device = self.device()
            self.assertEqual(device['pir_raw'], value)
            self.assertEqual(device['recording']['active'], value == 1)
        self.assertEqual([e['result_raw'] for e in self.events_for('pir_wake_report')], [1])
        self.assertEqual(len(self.events_for('recording_requested')), 1)


if __name__ == '__main__':
    suite = unittest.TestSuite(HS03PowerTests(n) for n in sorted(HS03PowerTests.__dict__) if n.startswith('test_'))
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
