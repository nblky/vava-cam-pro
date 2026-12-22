"""Strict libusb-1.0 binding for the two VA-HS03 USB identities, 64-bit hosts."""
import ctypes as c
import os
from contextlib import contextmanager
from typing import NamedTuple

from app_only import check

BOOT = (0x12d1, 0xd001)
RAM = (0x0525, 0xa4a6)
P, V, I, B, W = c.POINTER, c.c_void_p, c.c_int, c.c_uint8, c.c_uint16


class Device(c.Structure):
    _fields_ = [('length', B), ('type', B), ('usb', W), ('cls', B), ('sub', B),
                ('proto', B), ('packet', B), ('vid', W), ('pid', W), ('rev', W),
                ('maker', B), ('product', B), ('serial', B), ('configs', B)]


class Endpoint(c.Structure):
    _fields_ = [('length', B), ('type', B), ('addr', B), ('attr', B), ('packet', W),
                ('interval', B), ('refresh', B), ('sync', B), ('extra', V), ('size', I)]


class Alternate(c.Structure):
    _fields_ = [('length', B), ('type', B), ('number', B), ('alt', B), ('count', B),
                ('cls', B), ('sub', B), ('proto', B), ('string', B), ('eps', P(Endpoint)),
                ('extra', V), ('size', I)]


class Interface(c.Structure):
    _fields_ = [('settings', P(Alternate)), ('count', I)]


class Config(c.Structure):
    _fields_ = [('length', B), ('type', B), ('total', W), ('count', B), ('value', B),
                ('string', B), ('attr', B), ('power', B), ('interfaces', P(Interface)),
                ('extra', V), ('size', I)]


class Node(NamedTuple):
    identity: tuple
    bus: int
    ports: tuple
    address: int

    @property
    def path(self):
        return str(self.bus)+'-'+'.'.join(map(str, self.ports))


def library(path):
    check([c.sizeof(t) for t in (Device, Endpoint, Alternate, Interface, Config)]
          == [18, 32, 40, 16, 40], '需要 64 位 USB 运行库')
    dll = c.CDLL(str(path.resolve()))
    def api(name, result, *args):
        f = getattr(dll, 'libusb_'+name)
        f.restype, f.argtypes = result, args
        setattr(dll, name, f)
    api('init', I, P(V))
    api('exit', None, V)
    api('error_name', c.c_char_p, I)
    api('get_device_list', c.c_ssize_t, V, P(P(V)))
    api('free_device_list', None, P(V), I)
    api('get_device_descriptor', I, V, P(Device))
    api('get_device_speed', I, V)
    api('get_bus_number', B, V)
    api('get_device_address', B, V)
    api('get_port_numbers', I, V, P(B), I)
    api('get_config_descriptor', I, V, B, P(P(Config)))
    api('free_config_descriptor', None, P(Config))
    api('open', I, V, P(V))
    api('close', None, V)
    api('get_string_descriptor_ascii', I, V, B, V, I)
    api('get_configuration', I, V, P(I))
    api('set_configuration', I, V, I)
    api('claim_interface', I, V, I)
    api('release_interface', I, V, I)
    api('set_auto_detach_kernel_driver', I, V, I)
    api('bulk_transfer', I, V, B, V, I, P(I), c.c_uint)
    return dll


def result(lib, value, step):
    if value < 0:
        hint = ''
        if value in (-12,-3,-5,-6):
            hint = ('。请核对该阶段设备的 WinUSB 驱动并关闭其他下载工具。' if os.name == 'nt'
                    else '。请检查 USB 访问权限和设备占用，见使用说明。')
        raise OSError(step+'：'+lib.error_name(value).decode('ascii')+hint)
    return value


def validate(node, d, cfg, speed):
    boot = node.identity == BOOT
    check(node.identity in (BOOT,RAM) and speed==3 and d.configs==1
          and d.length==18 and d.type==1 and (d.vid,d.pid)==node.identity
          and cfg.count==cfg.value==1 and cfg.interfaces, 'USB 配置或速率不匹配')
    interface = cfg.interfaces[0]
    check(interface.count==1 and interface.settings, 'USB 接口数量异常')
    a = interface.settings[0]
    check(a.number==a.alt==0 and a.cls==255 and a.count==2 and a.eps,
          'USB 接口描述不匹配')
    eps = a.eps[:2]
    check(all(e.attr==2 and e.packet==512 and (e.addr & 15) and not (e.addr & 112)
              for e in eps), 'USB 数据端点不符')
    out_ep, in_ep = sorted(e.addr for e in eps)
    check(out_ep<128<=in_ep, 'USB 端点方向不符')
    if boot:
        check(d.rev==0x100 and d.usb==0x200 and d.packet==64
              and d.cls==d.sub==d.proto==d.serial==0 and a.sub==a.proto==255
              and d.product==2 and d.maker==1 and (out_ep,in_ep)==(1,129),
              '下载设备描述不符')
    else:
        check(d.rev==0x409 and d.cls==255, '临时 Linux 设备描述不符')
    return out_ep, in_ep


class Pipe:
    def __init__(self, lib, handle, out_ep, in_ep, *, boot=False):
        self.lib, self.h, self.tx, self.rx = lib, handle, out_ep, in_ep
        self.boot = boot

    def send(self, data, timeout=2000):
        n = I()
        result(self.lib, self.lib.bulk_transfer(self.h, self.tx, data, len(data),
                                                c.byref(n), timeout), 'USB 发送')
        check(n.value==len(data), 'USB 发送不完整')

    def read(self, size=512, timeout=1000):
        buf, n = c.create_string_buffer(size), I()
        rc = self.lib.bulk_transfer(self.h,self.rx,buf,size,c.byref(n),timeout)
        if rc != -7 or (self.boot and n.value):  # Only RAM streams may span timeouts.
            result(self.lib,rc,'USB 接收')
        check(0 <= n.value <= size, 'USB 报文长度异常')
        return buf.raw[:n.value]


class Backend:
    def __init__(self, lib):
        self.lib, self.ctx = lib, V()

    def __enter__(self):
        result(self.lib, self.lib.init(c.byref(self.ctx)), 'USB 初始化')
        return self

    def __exit__(self, *_):
        self.lib.exit(self.ctx)

    @contextmanager
    def device(self):
        lib = self.lib
        devices = P(V)()
        count = result(lib,lib.get_device_list(self.ctx,c.byref(devices)),'USB 枚举')
        found = []
        try:
            for j in range(count):
                ptr, d = devices[j], Device()
                if lib.get_device_descriptor(ptr,c.byref(d)) or (d.vid,d.pid) not in (BOOT,RAM):
                    continue
                ports = (B*8)()
                k = lib.get_port_numbers(ptr,ports,len(ports))
                check(0 < k <= len(ports) and all(ports[:k]), '无法确定 USB 物理端口')
                node = Node((d.vid,d.pid),lib.get_bus_number(ptr),tuple(ports[:k]),
                            lib.get_device_address(ptr))
                found.append((node,ptr,d))
            check(len(found)<=1,'检测到多个下载或临时 USB 设备，请只连接一台相机')
            yield found[0] if found else None
        finally:
            lib.free_device_list(devices,1)

    def scan(self):
        with self.device() as item:
            return item[0] if item else None

    @contextmanager
    def claim(self, expected):
        lib, handle, config = self.lib, V(), P(Config)()
        with self.device() as item:
            check(item and item[0]==expected, '打开前 USB 会话变化')
            node, dev, d = item
            result(lib,lib.get_config_descriptor(dev,0,c.byref(config)),'读取 USB 配置')
            try:
                out_ep, in_ep = validate(node,d,config.contents,lib.get_device_speed(dev))
            finally:
                lib.free_config_descriptor(config)
            ident = '%04X:%04X'%node.identity
            result(lib,lib.open(dev,c.byref(handle)),'打开 USB '+ident)
        try:
            value = I()
            result(lib,lib.get_configuration(handle,c.byref(value)),'检查 USB 配置 '+ident)
            if node.identity==RAM and value.value==0:
                result(lib,lib.set_configuration(handle,1),'启用临时 USB 配置 '+ident)
                result(lib,lib.get_configuration(handle,c.byref(value)),'确认临时 USB 配置 '+ident)
            check(value.value==1,'相机未启用预期的 USB 配置')
            if node.identity==BOOT:
                for index, name in ((d.product,b'HiUSBBurn'),(d.maker,b'Hislicon')):
                    buf = c.create_string_buffer(80)
                    n = result(lib,lib.get_string_descriptor_ascii(handle,index,buf,80),'核对设备名称')
                    check(buf.raw[:n]==name, '下载设备名称不符')
            elif os.name!='nt':
                result(lib,lib.set_auto_detach_kernel_driver(handle,1),'准备临时串口')
            result(lib,lib.claim_interface(handle,0),'占用 USB 接口 '+ident)
            try:
                yield Pipe(lib,handle,out_ep,in_ep,boot=node.identity==BOOT)
            finally:
                lib.release_interface(handle,0)
        finally:
            lib.close(handle)
