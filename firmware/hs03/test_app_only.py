"""Local offline verification. Never calls USB discovery or the transport."""
import argparse
import os
from pathlib import Path
import struct
import tempfile
import zlib
from app_only import APP, END, BLOCK, EMPTY_PAIR, PAIR, build_plan, check, extract, read_target, sha
from images import PROJECT, KIT, PRIVATE, factory, normalized_r19


def flip(data, pos):
    return data[:pos] + bytes([data[pos] ^ 1]) + data[pos+1:]


def reject(call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError('未拒绝错误输入')


def pairing_test(old, stock, l5):
    def pair_record(data, flag):
        payload = struct.pack('<III32s32sI', 0, 0x0101a8c0, 2, b'example', b'synthetic', flag)
        return data[:PAIR]+struct.pack('<I',zlib.crc32(payload))+payload+data[PAIR+84:]

    def clear(data, prior=None):
        return build_plan(data,'custom',l5,clear_pairing=True,prior=prior)[:2]

    check(EMPTY_PAIR == bytes.fromhex('e618238e')+bytes(80)+b'\xff'*(BLOCK-84), '空配对记录错误')
    old = pair_record(old, 1)
    empty = old[:PAIR]+EMPTY_PAIR+old[PAIR+BLOCK:]
    target = empty[:APP]+l5+empty[END:]
    app_order = list(range(0x420000,APP-1,-BLOCK))
    full = [PAIR]+app_order
    check(clear(old)==(target,full) and clear(empty)==(target,app_order), '配对与主程序写入范围')
    check(clear(pair_record(target,0))==(target,[PAIR]), '未配对标志下也应清除残留设置')
    check(clear(target)==(target,[]), '重复清除不应擦写')
    check(build_plan(old,'stock',stock,clear_pairing=True)[:2]==(empty,[PAIR]), '同版本只清配对')
    check(build_plan(pair_record(target,1),'stock',stock,clear_pairing=True)[:2]==(empty,full),
          '回刷应恢复未配对状态')

    # Invalid or unfamiliar records must never be treated as permission to erase.
    for bad in (flip(old,PAIR),pair_record(old,2),flip(old,PAIR+84),flip(old,PAIR+BLOCK-1)):
        reject(clear,bad)
        reject(clear,empty,bad)

    erased = old[:PAIR]+b'\xff'*BLOCK+old[PAIR+BLOCK:]
    torn = erased[:PAIR]+EMPTY_PAIR[:45]+erased[PAIR+45:]
    for candidate in (erased,torn):
        reject(clear,candidate)
        check(clear(candidate,old)==(target,full), '配对块断电续写')
        reject(clear,flip(candidate,PAIR+84),old)
        reject(clear,flip(candidate,app_order[0]),old)
        reject(clear,candidate,empty)
    check(clear(empty,old)==(target,app_order), '续写不应重复清除配对块')
    check(clear(target,old)==(target,[]), '完成后不应重写')
    pos = app_order[20]
    mid = empty[:pos]+b'\xff'*(BLOCK//2)+target[pos+BLOCK//2:]
    check(clear(mid,old)==(target,app_order[20:]), '混合任务主程序续写')
    for addr in (PAIR-1,PAIR,PAIR+BLOCK,0x560038,0x5c0004,0x7d0000,app_order[22]):
        reject(clear,flip(mid,addr),old)
    reject(clear,pair_record(old,0),old)
    reject(clear,flip(old,app_order[0]),old)
    print('通过配对块单独清除、双向 60 块、零写入、断电续写、错序、错机及异常记录拒绝。')


def selftest(folder):
    stock, l5 = (read_target(folder, mode) for mode in ('stock', 'custom'))
    samples = [factory()]
    for name in ('vava摄像头固件备份.bin', 'vavabak.bin'):
        file = PROJECT/'原厂固件'/name
        if file.is_file():
            samples.append(file.read_bytes())
    # Synthetic per-unit data and a non-erased adjacent area must survive both ways.
    other = samples[0]
    for addr in (END, 0x510010, PAIR+8, 0x560038, 0x6a1000, 0x7c0010, 0x7d0000):
        other = flip(other, addr)
    for old in samples + [other]:
        check(extract(old) == ('1.4.0.54', stock), '原厂分区不符')
        new, order, _ = build_plan(old, 'custom', l5)
        check(new == old[:APP]+l5+old[END:] and order == list(range(0x420000, APP-1, -BLOCK)), '升级保护范围')
        restored, back, _ = build_plan(new, 'stock', stock)
        check(restored == old and back == order, '回退应逐字节相同')
        check(not build_plan(new, 'custom', l5)[1] and not build_plan(old, 'stock', stock)[1], '重复写入')
    for bad in (old[:-1], flip(old, 0), flip(old, APP+64), flip(old, 0x560000),
                flip(old, 0x600000), normalized_r19()):
        reject(build_plan, bad, 'custom', l5)
    for bad in (stock, flip(l5, 0x12345), new):
        reject(build_plan, old, 'custom', bad)
    for pos in (order[0], order[29], order[-1]):
        mid = old[:pos] + b'\xff'*(BLOCK//2) + new[pos+BLOCK//2:END] + old[END:]
        reject(build_plan, mid, 'custom', l5)
        check(build_plan(mid, 'custom', l5, prior=old)[:2] == (new, order[order.index(pos):]), '续写计划异常')
        reject(build_plan, flip(mid, PAIR), 'custom', l5, prior=old)
        reject(build_plan, flip(mid, END-1), 'custom', l5, prior=old)
    print(f'通过 {len(samples)} 份原厂样本、模拟不同机身、双向 59 块、重复零写入、错误拒绝及中断续写。')
    pairing_test(samples[0],stock,l5)


def verify_packages(folder):
    from package_usb import prepare, compile_host
    from wired import recovery_source
    stock, l5 = (read_target(folder, mode) for mode in ('stock', 'custom'))
    # Use an original resource set that differs from the development camera.
    path = PROJECT/'原厂固件/vava摄像头固件备份.bin'
    old = path.read_bytes() if path.is_file() else factory()
    new = old[:APP]+l5+old[END:]
    paired = flip(new, PAIR+8)
    mid = b''.join((old[:APP], bytes([255]) * BLOCK, new[APP+BLOCK:]))
    with tempfile.TemporaryDirectory(dir=PRIVATE, prefix='app-only-test-') as name:
        work = Path(name)
        for i in (1, 2):
            (work/f'hs03-nor-{i}.bin').write_bytes(old)
        for case, source, mode, slot, expected in [
                ('custom', old, 'custom', l5, new),
                ('stock', paired, 'stock', stock, flip(old, PAIR+8)),
                ('resume', mid, 'custom', l5, new)]:
            prior = recovery_source(work, mode, slot) if case == 'resume' else None
            plan, body = prepare(work/case, source, mode, slot, prior=prior)
            check(plan['after'] == sha(expected) and plan['before'] == sha(source), '安装器摘要错误')
            check(plan['scope'] == 'app-only' and plan['order'][-1] == APP, '安装器范围错误')
            check(len(plan['cases']) == 6, '未完成内存启动模拟')
            with tempfile.TemporaryDirectory() as host:
                compile_host(Path(host), plan, body)
            print(f'{case} 通过 NOR 写入、RAM 封装、主机传输程序离线验证', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packages', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    folder = KIT/'主程序'
    if args.packages:
        verify_packages(folder)
    else:
        selftest(folder)
