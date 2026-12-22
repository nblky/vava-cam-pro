"""Offline RAM userspace/guard ABI tests. No USB discovery or physical NOR."""
from pathlib import Path
import struct
import subprocess as sp
import tempfile

from app_only import APP, END, BLOCK, PAIR, build_plan, check, read_target
from images import HERE, KIT, factory
from one_guard import guard_bytes, stage_guard

from hs03_backup import decode


def run(work: Path, old: bytes, new: bytes, order: list[int], *, clear_pairing=False):
    """Use a staged package, including its compiled NOR model and exact slot."""
    slot = (work / 'blocks').read_bytes()
    check(slot == new[APP:END], '打包主程序不匹配')
    plan = sp.check_output([work / 'model'], input=old + new, timeout=30)
    check(plan == guard_bytes(old, new, order, clear_pairing=clear_pairing), '模型计划不匹配')
    with tempfile.TemporaryDirectory(prefix='hs03-program-') as tmp:
        d = Path(tmp)
        sp.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                f'-DCLEAR_PAIRING={int(clear_pairing)}', HERE / 'test_one_program.c', '-o', d / 'program'], check=True)
        nor, blocks, guard, approved = (d / f for f in ('nor', 'blocks', 'guard', 'checked.plan'))
        nor.write_bytes(old)
        blocks.write_bytes(slot)
        guard.write_bytes(plan)
        approved.write_bytes(plan)

        def invoke(mode, *, fail=False, fault=None):
            result = sp.run([d / 'program', mode], cwd=d, stdout=sp.PIPE, timeout=30,
                            env={'HS03_TEST_' + fault: '1'} if fault else {})
            check(result.returncode == int(fail), f'用户态 {mode} 退出状态异常：{fault}')
            return result.stdout

        check(decode(invoke('backup')) == (bytes.fromhex('c2201740'), [old, old]),
              '用户态双读数据与原始镜像不一致')
        invoke('backup', fail=True, fault='SECOND_ID')
        if not order:
            invoke('plan', fail=True)
            invoke('write', fail=True)
            check(nor.read_bytes() == old, '相同版本发生写入')
            return

        check(invoke('plan') == plan, 'ioctl 输出不匹配')
        approved.write_bytes(plan[:-1] + bytes([plan[-1] ^ 1]))
        invoke('write', fail=True)
        forbidden = (APP - BLOCK, END, APP + 1, PAIR - BLOCK, PAIR + BLOCK)
        for offset in forbidden if clear_pairing else forbidden + (PAIR,):
            bad = plan[:4] + struct.pack('<I', offset) + plan[8:]
            guard.write_bytes(bad)
            approved.write_bytes(bad)
            invoke('write', fail=True)
        guard.write_bytes(plan)
        approved.write_bytes(plan)
        pos = order[0]
        if pos == PAIR:
            # A plan with a different desired CRC cannot change the built-in default.
            bad = plan[:12] + bytes([plan[12] ^ 1]) + plan[13:]
            guard.write_bytes(bad)
            approved.write_bytes(bad)
        else:
            with blocks.open('r+b') as f:
                f.seek(pos - APP)
                f.write(bytes([slot[pos - APP] ^ 1]))
        invoke('write', fail=True)
        check(nor.read_bytes() == old, '拒绝错误计划或载荷之前已开始写入')
        guard.write_bytes(plan)
        approved.write_bytes(plan)
        blocks.write_bytes(slot)
        check(not invoke('write', fail=True, fault='READBACK'), '回读损坏却确认写入')
        check(nor.read_bytes() == old[:pos] + new[pos:pos + BLOCK] + old[pos + BLOCK:],
              '回读损坏后继续写入或写入范围错误')
        nor.write_bytes(old)
        lines = [f'HS03-ONE verified={i} offset={p:06x}' for i, p in enumerate(order, 1)]
        check(invoke('write').decode().splitlines() == lines, '逐块回执或次序不符')
        check(nor.read_bytes() == new, '完整用户态写入结果不符')


if __name__ == '__main__':
    source = factory()
    for mode in ('custom', 'stock'):
        slot = read_target(KIT / '主程序', mode)
        target, order, _ = build_plan(source, mode, slot)
        with tempfile.TemporaryDirectory(prefix='hs03-program-stage-') as tmp:
            work = Path(tmp)
            stage_guard(work, slot)
            (work / 'blocks').write_bytes(slot)
            run(work, source, target, order)
            run(work, target, target, [])
            partial = source[:APP + BLOCK] + target[APP + BLOCK:]
            run(work, partial, target, [APP])
            print(f'{mode}: 用户态双读、计划核对、故障中止、{len(order)} 块及末块续写、零写入通过。')
        source = target
