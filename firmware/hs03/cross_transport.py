"""VA-HS03 fixed RAM download & direct USB transport for Windows and Linux."""
from contextlib import contextmanager
import re
import secrets
import struct
import time

from app_only import check
from cross_usb import BOOT, RAM
from hs03_backup import TOTAL
from one_session import transact


def handshake(pipe, first):
    nonce = secrets.token_bytes(4)
    pipe.send(b'\xfe'+nonce+nonce, 150 if first else 600)
    data = pipe.read(512,250 if first else 1000)
    if first and data in (b'start download process.', b'start download process.\0'):
        data = pipe.read(512,250)
    check(data==b'\xaa\0','未收到下载握手 ACK')


def download(pipe, prelude, image, log):
    check(len(prelude)==64 and 0x6000<len(image)<0xf00000,'RAM 数据长度有误')
    handshake(pipe,False)
    pipe.send(b'\xab\0\x07usbdown',600)
    until = time.monotonic()+5
    for _ in range(24):
        if time.monotonic()>=until:
            handshake(pipe,False)
            break
        reply = pipe.read(512,250)
        if reply:
            check(reply==b'\xaa\0' or reply.rstrip(b'\0\r\n') in (b'[EOT](OK)',b' [EOT](OK)'),
                  'DDR 启动请求未被接受')
            break
    else:
        raise ValueError('DDR 初始化无响应')
    for name, data, address in (('DDR',prelude,0x04013000), ('训练',image[:0x6000],0x04010500),
                                ('临时系统',image,0x41000000)):
        log(f'传输{name}，{len(data)} 字节。')
        pipe.send(struct.pack('>BII',0xfe,len(data),address),600)
        check(pipe.read()==b'\xaa\0', name+'开始确认失败')
        for i in range(0,len(data),511):
            pipe.send(b'\xda'+data[i:i+511],600)
        pipe.send(b'\xed',600)
        check(pipe.read()==b'\xaa\0', name+'结束确认失败')
        if address==0x04010500:
            time.sleep(.3)


def fresh(bus,log):
    check(bus.scan() is None,'下载或临时设备已连接，请先断开相机，重新运行后等待提示。')
    log('session=0 ready')
    log('现在请短接 ID 与 GND 上电一次。收到 ACK 后松开短接。')
    limit = time.monotonic()+1800
    while time.monotonic()<limit:
        first = bus.scan()
        if first:
            break
        time.sleep(.04)
    else:
        raise ValueError('等待下载设备超时，请检查数据线和 USB 驱动。')
    check(first.identity==BOOT,'未发现下载模式设备')
    # Some cameras briefly enumerate once before the real download interface.
    start = time.monotonic()
    while time.monotonic()-start < .7:
        time.sleep(.025)
        node = bus.scan()
        if node != first:
            limit = time.monotonic()+1.2
            while node is None and time.monotonic()<limit:
                time.sleep(.025)
                node = bus.scan()
            check(node and node.identity==BOOT and node.path==first.path,
                  '第二次枚举未出现在原 USB 口')
            return node
    check(time.monotonic()-start < 1,'USB 枚举窗口已过，请重新运行。')
    return first


@contextmanager
def boot(bus,prelude,image,log):
    dev = fresh(bus,log)
    with bus.claim(dev) as pipe:
        handshake(pipe,True)
        log('已收到 ACK，请立即松开 ID 与 GND，保留 USB 连接和供电。')
        deadline = time.monotonic()+6
        while time.monotonic()<deadline:
            time.sleep(.15)
            check(bus.scan()==dev,'握手后 USB 设备或端口变化')
        download(pipe,prelude,image,log)
    log('正在等待同一 USB 口的临时系统 0525:A4A6，无需再次上电。')
    limit = time.monotonic()+65
    while time.monotonic()<limit:
        node = bus.scan()
        if node and node.identity==RAM:
            check(node.path==dev.path,'临时系统 USB 物理端口变化')
            with bus.claim(node) as pipe:
                yield pipe, dict(port=dev.path, boot=dev.address, ram=node.address,
                                 sessionID=secrets.token_hex(16))
            return
        check(node is None or node==dev,'下载后发现其他 USB 设备')
        time.sleep(.1)
    raise ValueError('未找到临时 USB 设备 0525:A4A6，请检查驱动和权限。')


class Direct:
    def __init__(self,pipe,log):
        self.pipe, self.log = pipe,log
        self.pending = bytearray()
        self.deadline = time.monotonic()+120

    def send(self,line):
        check(not self.pending,'出现提前发送的相机回执')
        self.pipe.send((line+'\n').encode('ascii'))
        self.deadline = time.monotonic()+(420 if line.startswith('INSTALL ') else 120)

    def expect(self,expected,*,startup=False):
        booting = startup and expected.startswith('HS03-ONE profile=')
        while time.monotonic()<self.deadline:
            if b'\n' not in self.pending:
                block = self.pipe.read()
                self.pending.extend(block)
                check(len(self.pending)<8192,'USB 状态行超长')
                continue
            line, _, self.pending = self.pending.partition(b'\n')
            if line.endswith(b'\r'):
                line = line[:-1]
            if booting and not line.startswith(b'HS03-ONE '):
                continue
            if re.fullmatch(rb'HS03-ONE error=[a-z0-9_-]{1,48}',line):
                raise ValueError('相机端检查失败：'+line.decode('ascii').split('=')[1])
            check(line==expected.encode('ascii'),'USB 回执顺序或内容不符：'+expected.split('=')[0])
            if not expected.startswith('HS03-ONE backup='):
                self.log(expected)
            if expected.startswith(('HS03-ONE profile=', 'HS03-ONE backup=',
                                    'HS03-ONE ready=', 'HS03-ONE complete=')):
                self.finish()
            return
        raise ValueError('USB 超时：'+expected.split('=')[0])

    def receive(self,token,path):
        self.send('READ '+token)
        deadline = time.monotonic()+150
        idle = time.monotonic()+18
        with path.open('xb') as stream:
            remaining = TOTAL
            while remaining:
                check(time.monotonic()<min(deadline,idle),'USB 备份传输超时')
                block = self.pipe.read(16384,1500)
                if block:
                    check(len(block)<=remaining,'USB 备份数据超出预期')
                    check(stream.write(block)==len(block),'USB 备份落盘不完整')
                    remaining -= len(block)
                    idle = time.monotonic()+10
        self.log('双份备份传输完成，正在核对内容。')

    def finish(self):
        check(not self.pending,'USB 回执后存在额外数据')


def transact_usb(pipe,work,root,report,dev,info,slot,prior,log):
    link = Direct(pipe,log)
    return transact(work,root,report,dev,info,secrets.token_hex(16),slot,prior,log,
                    lambda: None,link.send,link.expect,link.finish,receive=link.receive)
