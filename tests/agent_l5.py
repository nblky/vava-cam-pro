#!/usr/bin/env python3
"""L5 registration on an existing LAN. All peers and neighbors are synthetic."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import camera_sim as sim
from myvava_ctl import request

AGENT = str(Path(sys.argv.pop(1)).resolve())
HOST = '127.0.0.1'
SERIAL = 'SIM-L5-A'


class LocalPairing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='vava-l5-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.socket = self.root / 'station/control.sock'
        self.arp = self.root / 'neighbors'
        self.neighbors(1)
        self.args = [AGENT, '--bind', HOST, '--control-port', '0', '--media-port', '0',
                     '--alive-port', '0', '--state-dir', str(self.socket.parent),
                     '--local-pairing', '1', '--neighbor-file', str(self.arp), '--clock-valid']
        self.agent = None
        self.addCleanup(self.stop)
        self.restart()

    def neighbors(self, *indices):
        self.arp.write_text(''.join(f'{HOST} 0x1 0x2 02:00:00:00:00:{n:02x} * lo\n' for n in indices))

    def stop(self):
        if self.agent and self.agent.poll() is None:
            self.agent.terminate()
            try:
                self.agent.wait(5)
            except subprocess.TimeoutExpired:
                self.agent.kill()
                self.agent.wait()
                raise

    def restart(self):
        self.stop()
        self.agent = subprocess.Popen(self.args, stdout=subprocess.DEVNULL)
        self.ports = self.wait(lambda: self.ctl()['ports'])

    def ctl(self, command='status'):
        return request(self.socket, command)

    def wait(self, predicate, seconds=5):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.assertIsNone(self.agent.poll(), 'station stopped')
            try:
                result = predicate()
                if result:
                    return result
            except (FileNotFoundError, ConnectionRefusedError):
                pass
            time.sleep(.02)
        self.fail(f'condition timed out, pairing state {self.ctl()["pairing"]}')

    def opened(self, full=False):
        res = self.ctl('pair-open 30')
        self.assertTrue(res['ok'], res)
        self.assertTrue(res['local_pairing'])
        self.assertFalse(res['ap_managed'])
        self.assertEqual(res['renewal_only'], full)
        self.assertNotIn('pair_password', res)
        self.assertNotIn('pair_ssid', res)
        return res['operation_id']

    def phase(self, expected):
        self.wait(lambda: self.ctl()['pairing']['phase'] == expected)

    def rejected(self, packet):
        with sim.connect(HOST, self.ports[0]) as peer:
            peer.sendall(packet)
            self.assertEqual(peer.recv(128), b'')

    def register(self, serial=SERIAL, slot=0, full=False):
        self.opened(full)
        assigned, sock = sim.pair(HOST, self.ports[0], serial)
        with sock:
            self.assertEqual(assigned, slot)
            self.phase('completed')

    def test_slot_only_offer_and_out_of_order_formal_connection(self):
        network = self.ctl()['network']
        self.assertEqual((network['local_pairing'], network['ssid']), (True, ''))
        self.rejected(sim.guest(SERIAL))
        operation = self.opened()
        with sim.connect(HOST, self.ports[0]) as first:
            first.sendall(sim.guest(SERIAL))
            command, payload = sim.decode(sim.read_exact(first, 128))
            self.assertEqual((command, payload), (401, bytes(116)))
            self.assertEqual(self.ctl()['pairing']['reason'], 'camera_slot_offered')
            # Separate TCP sessions can deliver the formal request ahead of 402.
            with sim.connect(HOST, self.ports[0]) as formal:
                formal.sendall(sim.control(1, payload[4:8] + sim.text32(SERIAL)))
                self.assertEqual(sim.decode(sim.read_exact(formal, 128))[0], 2)
                first.sendall(sim.control(402))
                formal.sendall(sim.control(3))
                self.phase('completed')
        self.assertEqual(self.ctl()['pairing']['id'], operation)
        self.assertTrue(self.ctl()['devices'][0]['paired'])

    def test_renewal_keeps_original_slot_policy_and_name(self):
        self.register()
        self.assertTrue(self.ctl('policy-config 0 mode=off idle=7')['ok'])
        self.assertTrue(self.ctl('name 0 ' + '门口'.encode().hex())['ok'])
        self.restart()
        self.register()
        devices = self.ctl()['devices']
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]['profile']['name'], '门口')
        self.assertEqual(devices[0]['policy']['mode'], 'off')
        self.assertEqual(devices[0]['policy']['idle_seconds'], 7)

    def test_interrupted_renewal_does_not_reuse_prior_confirmation(self):
        self.register()
        operation = self.opened()
        _, sock = sim.pair(HOST, self.ports[0], SERIAL, ack=False)
        sock.close()
        self.phase('waiting_confirmation')
        self.restart()
        self.phase('interrupted')
        status = self.ctl()
        self.assertEqual(status['pairing']['id'], operation)
        self.assertEqual(status['pair_window_ms'], 0)
        self.assertTrue(status['devices'][0]['paired'])
        self.register()

    def test_late_first_report_cannot_complete_a_new_window(self):
        self.opened()
        _, sock = sim.pair(HOST, self.ports[0], SERIAL, ack=False)
        sock.close()
        self.restart()
        self.phase('interrupted')
        operation = self.opened()
        with sim.connect(HOST, self.ports[0]) as old:
            old.sendall(sim.first(SERIAL))
            self.assertEqual(sim.decode(sim.read_exact(old, 128))[0], 6)
        status = self.ctl()
        self.assertTrue(status['devices'][0]['paired'])
        self.assertEqual(status['pairing']['id'], operation)
        self.assertEqual(status['pairing']['phase'], 'waiting_camera')
        self.neighbors(2)
        slot, sock = sim.pair(HOST, self.ports[0], 'SIM-L5-B')
        with sock:
            self.assertEqual(slot, 1)
            self.phase('completed')

    def test_identity_conflict_and_unoffered_formal_rejected(self):
        self.register()
        self.opened()
        self.rejected(sim.control(1, bytes(4) + sim.text32(SERIAL)))
        self.assertEqual(self.ctl()['pairing']['diagnostic'], 'offer_expired')
        self.rejected(sim.guest('SIM-L5-OTHER'))
        self.assertEqual(self.ctl()['pairing']['diagnostic'], 'identity_conflict')
        for entries in ((), (2,), (1, 2)):
            self.neighbors(*entries)
            self.rejected(sim.guest(SERIAL))
            self.assertEqual(self.ctl()['pairing']['diagnostic'],
                             'identity_conflict' if entries == (2,) else 'mac_unavailable')
        self.phase('waiting_camera')
        self.neighbors(1)
        with sim.connect(HOST, self.ports[0]) as sock:
            sock.sendall(sim.guest(SERIAL))
            self.assertEqual(sim.decode(sim.read_exact(sock, 128))[0], 401)
            self.assertEqual(self.ctl()['pairing']['diagnostic'], '')
            sock.sendall(sim.control(402))
            self.phase('waiting_formal_connection')
            self.neighbors(2)
            sock.sendall(sim.control(1, bytes(4) + sim.text32(SERIAL)))
            self.assertEqual(sock.recv(128), b'')
            self.assertEqual(self.ctl()['pairing']['diagnostic'], 'identity_conflict')
        self.assertTrue(self.ctl('pair-close')['ok'])
        self.assertEqual(len(self.ctl()['devices']), 1)

    def test_diagnostic_only_for_registration_and_scoped_to_window(self):
        self.assertTrue(self.ctl('pair-open 2')['ok'])
        self.rejected(sim.control(0))
        self.rejected(sim.first(SERIAL))
        self.assertEqual(self.ctl()['pairing']['diagnostic'], '')
        self.rejected(sim.control(400))
        self.assertEqual(self.ctl()['pairing']['diagnostic'], 'invalid_request')
        self.neighbors()
        self.rejected(sim.guest(SERIAL))
        self.phase('expired')
        self.rejected(sim.control(400))
        status = self.ctl()['pairing']
        self.assertEqual(status['diagnostic'], 'mac_unavailable')
        self.assertEqual(status['reason'], 'camera_pairing_timeout')
        self.assertEqual((status['slot'], status['serial']), (-1, ''))
        self.opened()
        self.assertEqual(self.ctl()['pairing']['diagnostic'], '')

    def test_full_registry_allows_same_identity_only(self):
        for index in range(4):
            self.neighbors(index + 1)
            self.register(f'SIM-L5-{index}', index)
        self.opened(full=True)
        self.neighbors(5)
        self.rejected(sim.guest('SIM-L5-4'))
        self.assertEqual(self.ctl()['pairing']['diagnostic'], 'slots_full')
        self.neighbors(3)
        slot, sock = sim.pair(HOST, self.ports[0], 'SIM-L5-2')
        with sock:
            self.assertEqual(slot, 2)
            self.phase('completed')
        self.assertEqual(len(self.ctl()['devices']), 4)
        self.assertEqual(self.ctl()['pairing']['diagnostic'], '')

    def test_cancel_renewal_closes_guest_without_interrupting_live_camera(self):
        self.opened()
        camera = sim.Camera(HOST, self.ports, SERIAL, b'', True)
        camera.auto_media = False
        self.addCleanup(camera.close)
        self.opened()
        with sim.connect(HOST, self.ports[0]) as guest:
            guest.sendall(sim.guest(SERIAL))
            self.assertEqual(sim.decode(sim.read_exact(guest, 128))[0], 401)
            self.assertTrue(self.ctl('pair-close')['ok'])
            self.assertEqual(guest.recv(128), b'')
        self.assertTrue(self.ctl('live 0')['ok'])
        self.opened()
        self.rejected(sim.guest(SERIAL))
        self.phase('waiting_camera')
        self.assertEqual(self.ctl()['pairing']['diagnostic'], 'camera_busy')
        self.assertTrue(self.ctl()['devices'][0]['control_ready'])

    def test_daily_defaults_sleep_and_wake_over_retained_connection(self):
        self.opened()
        camera = sim.Camera(HOST, self.ports, SERIAL, b'', True)
        self.addCleanup(camera.close)
        policy = self.ctl()['devices'][0]['policy']
        self.assertTrue(policy['managed'])
        self.assertEqual((policy['mode'], policy['idle_seconds']), ('on', 15))

        def received(event):
            camera.step(.01)
            return event in camera.events

        self.wait(lambda: received(17))
        payload = next(p for cmd, p in reversed(camera.received_control) if cmd == 17)
        camera.ctrl.sendall(sim.control(17, payload))
        self.wait(lambda: received('sleep'), 25)
        self.wait(lambda: self.ctl()['devices'][0]['state'] == 'sleep_observed')
        self.assertEqual(self.ctl()['devices'][0]['connections'], [False, False, True])
        self.assertTrue(self.ctl('wake 0')['ok'])
        self.wait(lambda: received('wakeup'))
        self.wait(lambda: self.ctl()['devices'][0]['control_ready'])

    def test_local_mode_rejects_legacy_provisioning_and_ip_only_identity(self):
        self.stop()
        for args in (['--ssid', 'test'], ['--password-file', str(self.arp)],
                     ['--pairing-serial', '0123456789ABCDEFG12345678'],
                     ['--ap-helper', '/unused'], ['--lab-ip-association']):
            with self.subTest(option=args[0]):
                result = subprocess.run(self.args + args, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, timeout=4)
                self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
