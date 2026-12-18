"""Device-specific HS03 image preparation. Never import or distribute private flash contents."""
import hashlib
import os
from pathlib import Path
import struct
import zlib

HERE = Path(__file__).resolve().parent
PROJECT = Path(os.environ.get('HS03_PROJECT','/Volumes/workspace/VAVA项目'))
IPC = PROJECT / 'openipc-vava'
PRIVATE = IPC / 'private-backups'
SOURCE = PRIVATE / '20261217-191938-backup-59773'
STOCK = '8608959fc16b3fb1beb13f8947e4c469fda9ab07960c303e8b2d8830c54ac2f6'
R19 = '674748bf918e4a4ee2a132cd95d1d57fb79dd8722e0b01400b185c0ad93d5190'
LITE = 'eb1e59ccccb412cbe6daa65e118a5d55e4417d77b4982e9c06a29ccd9dae0e23'
APP_VERSIONS = {
    'fb4ea89ca1f395d654e08d574cc27c77ac34a79bde9117a7c749c1125006b155':'L1',
    '575c1b575a43efdc4d790e26663d6e423e161e15b5b58ad2bf90a56e81d0eca2':'L2',
    'a9f0b78de3e4186aa1138125651088538099919a050f15a646fdd8d0ce4e13dd':'L3',
    'a5587b3ae2cfb59911830ef40967a13f88fd7d9a2f9732be8f617b1edf9da747':'L4',
    '6aa328ce6809f35413422ce6eb4e8703b59147c0e6f672001bb12d183b24d4d7':'L5',
}
BLOCK, SIZE, APP, END = 65536, 0x800000, 0x80000, 0x480000
PAIR = 0x520000
RES, LIMIT = 0x600000, 0x7d0000


def check(condition, why):
    if not condition:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def reads(directory):
    a,b = [(directory/f'hs03-nor-{i}.bin').read_bytes() for i in (1,2)]
    check(len(a)==SIZE and a==b, 'SPI 两份回读不一致')
    return a


def decode(data):
    n, raw, tag = struct.unpack_from('<II8s', data, APP)
    check(tag == b'gziphead' and 16+n<=END-APP and raw==7190508, '应用头异常')
    stream = zlib.decompressobj(31)
    result = stream.decompress(data[APP+16:APP+16+n],raw+1)
    check(stream.eof and not stream.unused_data and len(result)==raw, '应用解压失败')
    check(not data[APP+16+n:0x500000].strip(b'\xff'), '应用尾部异常')
    return result


def factory():
    data = reads(SOURCE)
    check(sha(data)==STOCK and sha(decode(data))==LITE, '本机原始备份不符')
    check(not data[0x7b0000:LIMIT].strip(b'\xff'), '出厂配置区不符')
    return data


def normalized_r19():
    saved = IPC/'reports/spi-r19-installed'
    app = (saved/'app.gziphead').read_bytes()
    root = (saved/'rootfs.squashfs').read_bytes().ljust(0x480000,b'\xff')
    nor = bytearray(factory())
    nor[APP:0x230000] = app.ljust(0x1b0000,b'\xff')
    nor[0x230000:0x500000] = root[:0x2d0000]
    nor[RES:0x7b0000] = root[0x2d0000:]
    check(sha(nor)==R19, 'R19 归档不符')
    return bytes(nor)


def identify(data, original):
    check(len(data)==SIZE and data[:APP]==original[:APP], '前级引导与原机不匹配')
    for pos in (0x510000,0x560000):
        check(data[pos:pos+BLOCK]==original[pos:pos+BLOCK], '机身标识不匹配')
    if sha(data[:0x7b0000]+b'\xff'*0x20000+data[LIMIT:]) == R19:
        return 'R19'
    if data[APP:0x500000] == original[APP:0x500000]:
        return 'stock'
    return APP_VERSIONS.get(sha(data[APP:0x500000]),'modified-or-incomplete')


def build_plan(snapshot, mode, candidate=None):
    original = factory()
    source = identify(snapshot,original)
    check(mode in ('stock','custom'), '未知线刷目标')
    new = bytearray(snapshot)
    # Restore this camera's files, including the entire 0x1c0000 /app partition.
    # A stock rollback also puts back this camera's original binding. Never
    # restore someone else's calibration, identity, radio backup or MCU.
    if mode=='stock':
        new[PAIR:PAIR+BLOCK] = original[PAIR:PAIR+BLOCK]
    else:
        check(candidate is not None and len(candidate)==SIZE and candidate[:APP]==original[:APP]
              and candidate[END:]==original[END:], '改版只允许修改原厂应用区')
        check(sha(decode(candidate))!=LITE, '改版应用为空')
    image = candidate if mode=='custom' else original
    new[APP:0x500000] = image[APP:0x500000]
    new[RES:LIMIT] = original[RES:LIMIT]
    # Only erase the second R19 config slot when it is known to belong to R19.
    if source!='R19' and snapshot[0x7c0000:0x7c0004] not in (b'HCF1',b'HCF2'):
        new[0x7c0000:LIMIT] = snapshot[0x7c0000:LIMIT]
    order = [p for p in reversed(range(0,SIZE,BLOCK)) if new[p:p+BLOCK]!=snapshot[p:p+BLOCK]]
    check(all(APP<=p<0x500000 or RES<=p<LIMIT or (p==PAIR and mode=='stock') for p in order), '保护区变化')
    check(not order or APP not in order or order[-1]==APP, '提交次序异常')
    check(len(new)==SIZE and decode(new)==decode(image), '应用嵌入错误')
    return bytes(new), order, source
