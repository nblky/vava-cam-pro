#!/usr/bin/env python3
"""HS03 stock/L5 program slots. Standard library only. Running this file never opens USB."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import zlib

BLOCK, SIZE = 0x10000, 0x800000
APP, END = 0x080000, 0x480000
PAIR = 0x520000
CLEAR_SCOPE = 'app-clear-pairing'
# 02.conf: little-endian CRC32, 80 bytes of settings, then erased padding.
EMPTY_PAIR = (struct.pack('<I', zlib.crc32(bytes(80))) + bytes(80)).ljust(BLOCK, b'\xff')
BOOT_SHA = '903551e815150784a0a53ccec6334c36b03983639573af9ec7db729ddd34ef8d'
# Hash just the 4 MiB application, including the erased tail. No device data.
VERSIONS = {
    'c694850907c5d513e697d27861d680d165a51c747e5b071fd6970b50e2429904': '1.4.0.54',
    '5f0d581ae9743b34056aad11f42ac5f48dfc41768d595d8b715f9d59c8a0e99c': 'L1',
    'f5e3daacfa18ee293237d831d85f2147854ae3af024848183b5a5177f75509ee': 'L2',
    '54f477455e09d395096bcdd3d05a69f07f4bd2777ccddc59319dd28bb2052dbf': 'L3',
    '2362a280c8df3812c813ffeab166f9919c158a40d478055c4faf53520cb3ab06': 'L4',
    '8b92fab23a7b8551cd632ab9cd55224b591acc667df9ca72558b7bf665902f6f': 'L5',
}
TARGETS = {'stock': '1.4.0.54', 'custom': 'L5'}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def reads(directory):
    a,b = [(directory/f'hs03-nor-{i}.bin').read_bytes() for i in (1,2)]
    check(len(a)==SIZE and a==b, 'SPI 两份回读不一致')
    return a


def profile_id(slot, clear_pairing):
    """Public target/permission label. The session nonce is independent."""
    version(slot)
    return sha(b'HS03-ONE-v3:' + bytes([clear_pairing]) + slot)[:32]


def layout(data):
    check(len(data) == SIZE, '需要完整的 8 MiB SPI 回读')
    check(sha(data[:APP]) == BOOT_SHA, '引导程序与已验证的 HS03 版本不匹配')
    check(data[0x560000:0x560008] == b'VA-HS03\0', '机型不匹配，需要 VA-HS03')
    check(data[0x600000:0x600002] == b'\x85\x19', '缺少原厂 JFFS2 资源标记，不能只刷主程序')


def version(slot):
    check(len(slot) == END - APP, '主程序区必须恰好为 4 MiB')
    name = VERSIONS.get(sha(slot))
    check(name, '未识别的主程序版本或数据损坏，已停止。请保留双份备份。')
    return name


def read_target(folder, mode):
    expected = TARGETS[mode]
    slot = (folder / f'HS03-{expected}.bin').read_bytes()
    check(version(slot) == expected, '主程序版本和目标不符')
    return slot


def extract(data):
    layout(data)
    slot = data[APP:END]
    name = version(slot)
    size, raw, tag = struct.unpack_from('<II8s', slot)
    check(tag == b'gziphead' and size + 16 <= len(slot) and raw == 7190508, '应用头异常')
    check(len(zlib.decompress(slot[16:16+size], 31)) == raw, '解压长度异常')
    check(not slot[16+size:].strip(b'\xff'), '主程序尾部异常')
    return name, slot


def changed_blocks(old, new, *, clear_pairing=False):
    order = [p for p in range(END - BLOCK, APP - 1, -BLOCK)
             if old[p:p+BLOCK] != new[p:p+BLOCK]]
    if clear_pairing and old[PAIR:PAIR+BLOCK] != new[PAIR:PAIR+BLOCK]:
        order.insert(0, PAIR)
    return order


def check_pairing(original, current):
    """Validate the original record. Only a resume may have a torn first page."""
    def valid_crc(record):
        return struct.unpack_from('<I', record)[0] == zlib.crc32(record[4:84])

    check(original[84:] == current[84:] == EMPTY_PAIR[84:], '02.conf 尾部有未知数据，拒绝清除')
    check(valid_crc(original) and struct.unpack_from('<I', original, 80)[0] in (0, 1),
          '02.conf 校验或配对标志异常，拒绝清除')
    if current not in (original, EMPTY_PAIR):
        # Erasing can only set bits; programming can only clear bits in the
        # erased page. A different valid record is a re-pair, not a torn write.
        check(not valid_crc(current) and any(
            all((x & y) == y for x, y in zip(current[:84], candidate[:84]))
            for candidate in (original, EMPTY_PAIR)), '02.conf 不符合中断时的擦写状态')


def build_plan(snapshot, mode, slot, *, prior=None, clear_pairing=False):
    """Accept a known source or the interrupted prefix of a verified previous plan."""
    layout(snapshot)
    check(mode in TARGETS and version(slot) == TARGETS[mode], '主程序目标错误')
    if prior is None:
        source = version(snapshot[APP:END])
    else:
        source, _ = extract(prior)
    original = snapshot if prior is None else prior
    pair = original[PAIR:PAIR+BLOCK]
    if clear_pairing:
        check_pairing(pair, snapshot[PAIR:PAIR+BLOCK])
        pair = EMPTY_PAIR
    new = original[:APP] + slot + original[END:PAIR] + pair + original[PAIR+BLOCK:]
    check(len(new) == SIZE and new[:APP] == snapshot[:APP] and new[END:PAIR] == snapshot[END:PAIR]
          and new[PAIR+BLOCK:] == snapshot[PAIR+BLOCK:]
          and (clear_pairing or new[PAIR:PAIR+BLOCK] == snapshot[PAIR:PAIR+BLOCK]),
          '与中断前的设备或保护区内容不符')
    if prior is not None:
        order = changed_blocks(prior, new, clear_pairing=clear_pairing)
        # Descending NOR writes. At most one block may be partially erased/programmed.
        expected = bytearray(prior)
        for pos in order:
            if snapshot[pos:pos+BLOCK] != new[pos:pos+BLOCK]:
                expected[pos:pos+BLOCK] = snapshot[pos:pos+BLOCK]
                break
            expected[pos:pos+BLOCK] = new[pos:pos+BLOCK]
        check(snapshot == expected, '当前内容不符合上次写入顺序，已停止')
        source += '（续写）'
    order = changed_blocks(snapshot, new, clear_pairing=clear_pairing)
    check(not order or APP not in order or order[-1] == APP, '写入顺序异常')
    return new, order, source


def main():
    parser = argparse.ArgumentParser(description='离线检查 HS03 原厂布局，按需导出 4 MiB 主程序。全程不访问 USB。')
    parser.add_argument('backup', type=Path, help='8 MiB SPI 备份')
    parser.add_argument('--extract', type=Path, metavar='FILE', help='另存主程序到新文件')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        name, slot = extract(args.backup.read_bytes())
        print(f'VA-HS03  {name}  0x{APP:06x}–0x{END-1:06x}  {len(slot)} bytes  SHA256 {sha(slot)}')
        if args.extract:
            with args.extract.open('xb') as output:
                output.write(slot)
            check(args.extract.read_bytes() == slot, '导出回读失败')
            print('已导出', args.extract)
    except (OSError, ValueError, zlib.error) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
