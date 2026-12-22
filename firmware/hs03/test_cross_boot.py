"""Exercise the download path without loading libusb, connecting USB or compiling."""
import ctypes as c
import unittest
from unittest.mock import patch

import cross_transport as transport
import cross_usb as usb

BOOT = usb.Node(usb.BOOT, 9, (3, 1, 2), 8)
RAM = BOOT._replace(identity=usb.RAM, address=11)
ACK, NAK = b'\xaa\0', b'\x55\0'
PRELUDE = bytes(range(64))
# One exact 511-byte boundary and one one-byte tail, with embedded NULs.
IMAGE = (bytes(range(256))*100)[:511*50+1]


class FakeUSB:
    """Minimal libusb ABI fixture; fake time drives hotplug and DDR timeouts."""
    def __init__(self, *, attached=(), second=None, ram=RAM, replies=None):
        self.now = 0.
        self.attached, self.second, self.ram = attached, second, ram
        self.tx, self.claims, self.closed = [], [], []
        self.replies = iter(replies if replies is not None else [ACK]*9)
        self.revision = 0x100
        self.packet = 512
        self.subclass = 255
        self.change_after_ack = False
        self.short = False
        self.partial_timeout = False
        self.config = 1
        self.ram_config = 1
        self.selected = []
        self.names = {1: b'Hislicon', 2: b'HiUSBBurn'}
        self.enumerated = False

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def visible(self):
        if not self.enumerated:
            self.enumerated = True
            return self.attached
        if self.closed:
            return [self.ram] if self.ram else []
        if self.tx and self.change_after_ack:
            return [BOOT._replace(address=22)]
        if self.second and self.now >= .15:
            return [self.second] if self.now >= .42 else []
        return [BOOT]

    def get_device_list(self, ctx, out):
        self.nodes = self.visible()
        self.refs = (usb.V*len(self.nodes))(*range(1,len(self.nodes)+1))
        c.cast(out,usb.P(usb.P(usb.V)))[0] = self.refs
        return len(self.nodes)

    def get_bus_number(self, dev):
        return self.nodes[dev-1].bus

    def get_device_address(self, dev):
        return self.nodes[dev-1].address

    def get_port_numbers(self, dev, out, capacity):
        path = self.nodes[dev-1].ports
        out[:len(path)] = path
        return len(path)

    def get_device_descriptor(self, dev, out):
        vid, pid = self.nodes[dev-1].identity
        boot = (vid,pid)==usb.BOOT
        d = usb.Device(18,1,0x200,0 if boot else 255,0,0,64,vid,pid,
                       self.revision if boot else 0x409,1,2,0,1)
        c.cast(out,usb.P(usb.Device))[0] = d
        return 0

    def get_config_descriptor(self, dev, index, out):
        boot = self.nodes[dev-1].identity==usb.BOOT
        eps = (usb.Endpoint*2)(usb.Endpoint(7,5,129 if boot else 130,2,self.packet),
                               usb.Endpoint(7,5,1 if boot else 3,2,512))
        alt = usb.Alternate(9,4,0,0,2,255,self.subclass if boot else 0,255 if boot else 0,0,eps)
        iface = usb.Interface(c.pointer(alt),1)
        self.descriptor = usb.Config(9,2,32,1,1,0,0,0,c.pointer(iface))
        c.cast(out,usb.P(usb.P(usb.Config)))[0] = c.pointer(self.descriptor)
        return 0

    def get_device_speed(self, dev):
        return 3

    def free_device_list(self, *args):
        pass

    def free_config_descriptor(self, *args):
        pass

    def open(self, dev, out):
        out._obj.value = self.nodes[dev-1].address
        return 0

    def get_configuration(self, handle, out):
        out._obj.value = self.ram_config if handle.value==RAM.address else self.config
        return 0

    def set_configuration(self, handle, config):
        self.selected.append((handle.value,config))
        self.ram_config = config
        return 0

    def get_string_descriptor_ascii(self, handle, index, buf, size):
        buf.value = self.names[index]
        return len(buf.value)

    def set_auto_detach_kernel_driver(self, handle, enabled):
        return 0

    def claim_interface(self, handle, index):
        self.claims.append(handle.value)
        return 0

    def release_interface(self, handle, index):
        return 0

    def close(self, handle):
        self.closed.append(handle.value)

    def error_name(self, rc):
        return b'LIBUSB_ERROR_TIMEOUT'

    def bulk_transfer(self, handle, endpoint, data, length, actual, timeout):
        if endpoint == 1:
            self.tx.append((self.now,c.string_at(data,length)))
            actual._obj.value = length - int(self.short)
            return 0
        if endpoint != 129:
            raise AssertionError('unexpected endpoint')
        reply = next(self.replies)
        if reply is None:
            self.sleep(timeout/1000)
            actual._obj.value = 0
            return -7
        data.raw = reply
        actual._obj.value = len(reply)
        return -7 if self.partial_timeout else 0


class CrossBoot(unittest.TestCase):
    def drive(self, lib, image=IMAGE):
        logs = []
        with patch.object(transport,'time',lib), transport.boot(
                usb.Backend(lib),PRELUDE,image,logs.append) as (pipe, session):
            self.assertEqual((pipe.tx,pipe.rx), (3,130))
            self.assertEqual(session['port'],BOOT.path)
            self.assertEqual(session['boot'],lib.claims[0])
            self.assertEqual(session['ram'],RAM.address)
            self.assertEqual(len(session['sessionID']),32)
        self.assertEqual(lib.closed,lib.claims)
        self.assertTrue(any('ACK' in line and '松开' in line for line in logs))

    def test_frames(self):
        # Mac sender reference: big-endian FE headers, DA frames, ED trailers.
        for image, ddr in ((IMAGE, ACK), (IMAGE[:-1], b' [EOT](OK)\r\n\0')):
            lib = FakeUSB(replies=[b'start download process.\0', ACK, ACK, ddr]+[ACK]*6)
            self.drive(lib,image)
            self.assertGreaterEqual(lib.tx[0][0],.7)
            self.assertGreaterEqual(lib.tx[1][0]-lib.tx[0][0],6)
            for _, hello in lib.tx[:2]:
                self.assertEqual((len(hello),hello[0],hello[1:5]),(9,0xfe,hello[5:]))
            self.assertEqual(lib.tx[2][1],b'\xab\0\x07usbdown')
            frames = iter(lib.tx[3:])
            for addr, expected in (('04013000',PRELUDE), ('04010500',image[:24576]),
                                   ('41000000',image)):
                now, header = next(frames)
                if addr=='41000000':
                    self.assertGreaterEqual(now-training_end,.299)
                self.assertEqual(header, b'\xfe'+len(expected).to_bytes(4,'big')+bytes.fromhex(addr))
                received = bytearray()
                for now, packet in frames:
                    if packet==b'\xed':
                        break
                    self.assertEqual(packet[0],0xda)
                    self.assertEqual(len(packet),min(512,len(expected)-len(received)+1))
                    received.extend(packet[1:])
                else:
                    self.fail('missing trailer')
                self.assertEqual(received,expected)
                if addr=='04010500':
                    training_end = now
            self.assertIsNone(next(frames,None))

    def test_second_enumeration_and_ddr_silence(self):
        # Old Mac logs: usbdown often receives no data for five seconds.
        lib = FakeUSB(second=BOOT._replace(address=10), replies=[ACK, ACK]+[None]*20+[ACK]*7)
        self.drive(lib)
        self.assertEqual(lib.claims, [10,11])
        self.assertGreaterEqual(lib.tx[3][0]-lib.tx[2][0],5)
        self.assertEqual(lib.tx[3][1][1:5],lib.tx[3][1][5:])
        self.assertEqual(lib.tx[4][1],bytes.fromhex('fe0000004004013000'))

    def test_wrong_device_before_handshake(self):
        for lib in (FakeUSB(attached=[BOOT]), FakeUSB(attached=[RAM]),
                    FakeUSB(attached=[BOOT,RAM]), FakeUSB(second=BOOT._replace(bus=5)),
                    FakeUSB(second=BOOT._replace(ports=(3,2,2))), FakeUSB(second=RAM)):
            with self.subTest(lib=lib), self.assertRaises(ValueError):
                self.drive(lib)
            self.assertFalse(lib.tx)
            self.assertFalse(lib.claims)

    def test_reject_descriptor_or_name(self):
        for key,value in (('packet',64),('revision',0x101),('subclass',0),('names',{2:b'Other'}),('config',0)):
            lib = FakeUSB()
            setattr(lib,key,value)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.drive(lib)
            self.assertFalse(lib.tx)
            self.assertFalse(lib.selected)

    def test_enable_ram_configuration(self):
        lib = FakeUSB()
        lib.ram_config = 0
        self.drive(lib)
        self.assertEqual(lib.selected, [(RAM.address,1)])

    def test_partial_timeout(self):
        lib = FakeUSB()
        lib.partial_timeout = True
        with self.assertRaises(OSError):
            self.drive(lib)
        self.assertEqual(len(lib.tx),1)
        self.assertEqual(usb.Pipe(lib,None,1,129).read(), ACK)

    def test_refused_handshake_and_interrupted_send(self):
        for replies in ([NAK], [b'\xaa'], [ACK,NAK], [ACK,ACK,NAK],
                        [ACK, ACK]+[None]*20+[NAK], [ACK]*3+[NAK]):
            lib = FakeUSB(replies=replies)
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                self.drive(lib)
            self.assertFalse(any(data.startswith(b'\xda') for _,data in lib.tx))
            self.assertEqual(lib.closed,[8])
        for attr in ('change_after_ack','short'):
            lib = FakeUSB()
            setattr(lib,attr,True)
            with self.subTest(attr=attr), self.assertRaises(ValueError):
                self.drive(lib)
            self.assertEqual(len(lib.tx),1)

    def test_missing_or_moved_ram(self):
        for ram in (RAM._replace(bus=4), RAM._replace(ports=(3,1,3)), None):
            lib = FakeUSB(ram=ram)
            with self.subTest(ram=ram), self.assertRaises(ValueError):
                self.drive(lib)
            self.assertEqual(lib.claims,[8])


if __name__=='__main__':
    unittest.main()
