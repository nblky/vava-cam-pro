"""Host-side plan checks shared by the standalone runner and the build tests."""
from pathlib import Path
import os
import struct
import subprocess as sp
import zlib

from app_only import APP, END, BLOCK, SIZE, PAIR, EMPTY_PAIR, changed_blocks, check


def guard_bytes(old: bytes, new: bytes, order: list[int], *, clear_pairing=False) -> bytes:
    """The exact little-endian output of ioctl 0x4802, including zero padding."""
    check(len(old) == len(new) == SIZE and old[:APP] == new[:APP]
          and old[END:PAIR] == new[END:PAIR] and old[PAIR+BLOCK:] == new[PAIR+BLOCK:],
          '单次线刷的保护区不一致')
    if clear_pairing:
        check(not old[PAIR+84:PAIR+BLOCK].strip(b'\xff'), '配对槽尾部存在未知内容')
        check(new[PAIR:PAIR+BLOCK] == EMPTY_PAIR, '配对槽仅允许恢复原厂未配对记录')
    else:
        check(old[PAIR:PAIR+BLOCK] == new[PAIR:PAIR+BLOCK], '未授权改写配对槽')
    check(order == changed_blocks(old, new, clear_pairing=clear_pairing), '单次线刷的差异块或顺序不符')
    data = bytearray(784)
    struct.pack_into('<I', data, 0, len(order))
    for i, pos in enumerate(order):
        before = zlib.crc32(old[pos:pos + BLOCK])
        after = zlib.crc32(new[pos:pos + BLOCK])
        check(before != after, '差异块 CRC 相同，不能安全建立内核写入计划')
        struct.pack_into('<III', data, 4 + i * 12, pos, before, after)
    return bytes(data)


def model_guard(dest: Path, old: bytes, new: bytes, order: list[int], *, clear_pairing=False):
    expected = guard_bytes(old, new, order, clear_pairing=clear_pairing)
    result = sp.run([dest / ('model.exe' if os.name=='nt' else 'model')], input=old + new, stdout=sp.PIPE, timeout=30, check=True)
    check(result.stdout == expected, '模拟内核的差异块或 CRC 与主机不符')
