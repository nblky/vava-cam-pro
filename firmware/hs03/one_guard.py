"""One-boot HS03 guard: bind the target up front and audit the live plan on the Mac."""
from pathlib import Path
import subprocess as sp
import zlib

from app_only import BLOCK, EMPTY_PAIR, TARGETS, check, version
from images import HERE, IPC
from one_plan import guard_bytes, model_guard


def _replace(code, original, replacement):
    check(code.count(original) == 1, '底层 SPI 工具版本变化：' + original)
    return code.replace(original, replacement)


def stage_guard(dest: Path, slot: bytes, *, clear_pairing=False):
    check(version(slot) in TARGETS.values(), '非线刷目标')
    check(type(clear_pairing) is bool, '无效的配对清理选项')
    crcs = [zlib.crc32(slot[i:i + BLOCK]) for i in range(0, len(slot), BLOCK)]
    (dest / 'plan.h').write_text(
        f'#define CLEAR_PAIRING {int(clear_pairing)}\n'
        '#define PAIR_OFFSET 0x520000u\n'
        f'#define EMPTY_PAIR_CRC 0x{zlib.crc32(EMPTY_PAIR):08x}u\n'
        '#define WRITABLE(a) (((a)>=0x080000u && (a)<0x480000u) || (CLEAR_PAIRING && (a)==PAIR_OFFSET))\n'
        'static const u32 slot_crc[] = {\n' +
        ''.join(f'    0x{crc:08x}u,\n' for crc in crcs) + '};\n')

    # Reuse the original SPI code exactly for JEDEC/SR, erase and programming.
    code = (IPC / 'experiments/spi-boot/hs03_update.c').read_text()
    guard = (HERE / 'one_guard.h').read_text()
    code = _replace(code, '#include "spi_io.h"', '#include "spi_io.h"\n' + guard)
    code = _replace(code, '!( (off>=0x230000 && off<0x500000) || (off>=0x600000 && off<0x7b0000))',
                    '!WRITABLE(off)')
    code = _replace(code, 'index_next>=ARRAY_SIZE(plan)', 'index_next>=guard.count')
    code = code.replace('plan[index_next]', 'guard.item[index_next]')
    code = _replace(code, 'if (ready_chip()) return -ENODEV;',
                    'if (off == PAIR_OFFSET && !empty_pair(target)) return -EINVAL;\n'
                    '    if (ready_chip()) return -ENODEV;')
    code = _replace(code, 'crc=crc32_le(crc,f->buffer,CHUNK);',
                    'if (off == PAIR_OFFSET && !safe_pair_page(f->buffer, i)) return -ESTALE;\n'
                    '        crc=crc32_le(crc,f->buffer,CHUNK);')
    code = code.replace('SquashFS superblock', 'application header')
    code = _replace(code, '.llseek=seek_update', '.llseek=seek_update,.unlocked_ioctl=update_ioctl')
    code = _replace(code, 'rc=ready_chip();', 'rc=ready_chip();\n    if (!rc) rc=scan_app();')
    (dest / 'hs03_update.c').write_text(code)

    # Keep the simulator's bounds independent of the guard and compare its
    # entire plan against the host's byte-by-byte diff before allowing INSTALL.
    model = (IPC / 'tests/hs03_spi_model.c').read_text().split('#include "replace_block.inc"')[0]
    model = _replace(model, '(((a)>=0x230000 && (a)<0x500000) || ((a)>=0x600000 && (a)<0x7b0000))',
                     '(((a)>=0x080000 && (a)<0x480000) || (CLEAR_PAIRING && (a)==0x520000))')
    model += guard + '\n' + code[code.index('static int replace_block'):code.index('static ssize_t update_read')]
    model += (HERE / 'one_abi.h').read_text()
    (dest / 'model.c').write_text(model)
    sp.run(['cc', '-Wall', '-Wextra', '-Werror', 'model.c', '-lz', '-o', 'model'],
           cwd=dest, check=True)
