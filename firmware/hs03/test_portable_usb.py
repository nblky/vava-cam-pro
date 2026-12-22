"""Offline only: synthesize watch output and ioreg plists, never access USB."""
from pathlib import Path
import plistlib
import unittest
from unittest.mock import patch

import portable_usb as usb


DEVICE = {'idVendor': 0x12d1, 'idProduct': 0xd001, 'bcdDevice': 0x100,
          'USB Product Name': 'HiUSBBurn', 'USB Vendor Name': 'Hislicon',
          'kUSBCurrentConfiguration': 1, 'USBSpeed': 3, 'locationID': 0x07243000,
          'IORegistryEntryID': 77, 'sessionID': 100}


def trace(single):
    events = ['0 ready', '1 attached bus=7 address=3 preexisting=0',
              '1 hiudc3_hs_layout=match', '1 phase=first passive=1']
    if single:
        events.append('1 phase=stable_single observed_ms=707 port=7-2.4.3')
        active = 1
    else:
        events.extend(['1 left observed_ms=152 preexisting=0',
                       '2 attached bus=7 address=3 preexisting=0',
                       '2 hiudc3_hs_layout=match', '2 phase=second gap_ms=274'])
        active = 2
    events.extend([f'{active} start_attempt=1', f'{active} start_in=greeting',
                   f'{active} start_reply=ACK bytes=2 elapsed_ms=1',
                   f'{active} second_result=present_at_6s', f'{active} still_present',
                   f'0 end arrivals={active} start_attempts=1'])
    return '\n'.join('timestamp session='+s for s in events)


class PortableUSB(unittest.TestCase):
    def replay(self, output, registry=None):
        states = registry if registry is not None else [[], [DEVICE], [DEVICE]]
        with patch.object(usb.sp, 'check_output', side_effect=[plistlib.dumps(x) for x in states]), \
                patch.object(usb.sp, 'Popen') as spawn:
            watch = spawn.return_value.__enter__.return_value
            watch.stdout = output.splitlines()
            watch.returncode = 0
            log = []
            dev = usb.paired_session(Path('/offline'), log.append)
        self.assertEqual(dev, {k: DEVICE[k] for k in ('sessionID', 'IORegistryEntryID', 'locationID')})
        self.assertEqual(sum('松开' in line for line in log), 1)

    def test_new_port(self):
        self.replay(trace(True))
        self.replay(trace(False))

    def test_bad_trace(self):
        for output in (trace(True).replace('7-2.4.3', '3-2.4.3'),
                       trace(True).replace('707', '601'),
                       trace(False).replace('2 attached bus=7', '2 attached bus=1'),
                       trace(False).replace('preexisting=0', 'preexisting=1'),
                       trace(False).replace('ACK', 'NAK'),
                       trace(False).replace('layout=match', 'layout=different'),
                       trace(True).replace('present_at_6s', 'disconnected'),
                       trace(True)+'\ntimestamp session=0 unpaired_left',
                       trace(False)+'\ntimestamp session=3 attached bus=7 address=4 preexisting=0'):
            with self.subTest(output=output), self.assertRaises(ValueError):
                self.replay(output)

    def test_bad_registry(self):
        for states in ([[DEVICE]], [[], [DEVICE, DEVICE]], [[], [dict(DEVICE, USBSpeed=2)]],
                       [[], [DEVICE], []], [[], [DEVICE], [dict(DEVICE, sessionID=101)]],
                       [[], [DEVICE], [dict(DEVICE, locationID=1)]],
                       [[], [DEVICE], [dict(DEVICE, IORegistryEntryID=78)]]):
            with self.subTest(states=states), self.assertRaises(ValueError):
                self.replay(trace(True), states)


if __name__ == '__main__':
    unittest.main()
