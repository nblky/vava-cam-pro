"""Offline: join Mac Python, Mac C, RAM init and the RAM writer over a socket."""
import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess as sp
import tempfile
from unittest.mock import patch

from app_only import APP, END, BLOCK, PAIR, CLEAR_SCOPE, EMPTY_PAIR, build_plan, check, read_target, sha, profile_id
from images import HERE, IPC, PRIVATE, factory, reads
from package_usb import compile_host, prepare_single
from one_guard import guard_bytes, stage_guard
from one_session import exchange
from test_app_only import flip
from test_one_program import run as test_program
from wired import recovery_job, SLOTS


def simulated_init(work):
    # Keep the actual protocol and checks. Only substitute boot setup,
    # the physical MTD view, paths and the final infinite parking loop.
    init=(work/'init').read_text()
    text=init[init.index('echo "HS03-ONE profile='):]
    text=text.replace('/install ', './install ').replace('/checked.plan','checked.plan')
    text=text.replace('/dev/hs03-update','nor').replace('/dev/mtd0','mapped')
    text=text.replace('check_file mapped ', 'remap; check_file mapped ')
    profile=next(line for line in init.splitlines() if line.startswith('profile='))
    return profile+'''
stop() { echo "HS03-ONE error=$1"; exit 1; }
park() { exit 0; }
remap() {
    dd if=nor of=mapped bs=65536 skip=35 count=45 2>/dev/null || exit 1
    dd if=nor bs=65536 skip=96 count=27 2>/dev/null >>mapped || exit 1
}
'''+text


def stage(work, mode, slot, packages, clear_pairing):
    if packages:
        info=prepare_single(work, mode, slot, clear_pairing=clear_pairing,
                                   build_log=work/'build.log', test_host=True)
        check(len(info['cases'])==6, 'RAM 模拟不完整')
    else:
        # Transport fixture only, never sent to a USB device.
        profile=profile_id(slot,clear_pairing)
        (work/'init').write_text((HERE/'one_init.sh').read_text().replace('@PROFILE@',profile))
        (work/'blocks').write_bytes(slot)
        stage_guard(work,slot,clear_pairing=clear_pairing)
        body=bytes(0x6000)
        info=dict(mode=mode, scope=CLEAR_SCOPE if clear_pairing else 'app-only',
                  slot_sha256=sha(slot), ram_sha256=sha(body),profile=profile)
        compile_host(work,info,body,profile=profile,test_host=True)
    sp.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',f'-DCLEAR_PAIRING={int(clear_pairing)}',
            HERE/'test_one_program.c',
            '-o',work/'install'],check=True)
    (work/'simulation.sh').write_text(simulated_init(work))
    return info


def simulate(work, info, old, slot, *, prior=None, fault=None):
    token=secrets.token_hex(16)
    source=flip(old,0x560000) if fault=='model' else old
    clear=info['scope']==CLEAR_SCOPE
    new,order,_=build_plan(old,info['mode'],slot,prior=prior,clear_pairing=clear)
    nor=work/'nor'
    nor.write_bytes(source)
    plan=guard_bytes(old,new,order,clear_pairing=clear)
    (work/'guard').write_bytes(flip(plan,8) if fault=='plan' else plan)
    (work/'nor.wire').unlink(missing_ok=True)
    (work/'checked.plan').unlink(missing_ok=True)
    report=work/(f'test-{fault or len(order)}-{sha(old)[:12]}.log')
    dest=work/'private-backups'/report.stem
    env=os.environ.copy()
    if fault=='readback':
        env['HS03_TEST_READBACK']='1'
    logs=[]
    def log(line):
        logs.append(line)
        if line=='backup_received=1':
            if fault=='truncated':
                with (work/'nor.wire').open('r+b') as f:
                    f.truncate(2048)
            if fault=='stale':
                nor.write_bytes(flip(old,0x5c0004))
        if line.startswith('HS03-ONE ready=') and fault=='local':
            (dest/'hs03-nor-2.bin').write_bytes(flip(old,0x5c0004))

    def bind():
        if fault=='session':
            raise ValueError('USB 会话变化')

    a,b=socket.socketpair()
    with a,b,sp.Popen(['/bin/bash','simulation.sh'],cwd=work,stdin=a,stdout=a,env=env) as ram, \
            sp.Popen([work/'test_link',str(b.fileno())],cwd=work,pass_fds=(b.fileno(),),
                     stdin=sp.PIPE,stdout=sp.PIPE,text=True) as host:
        a.close()
        b.close()
        try:
            with patch('os.fsync',side_effect=OSError('simulated disk full') if fault=='disk' else os.fsync):
                _,job=exchange(host,work,work,report,{'sessionID':1},info,token,slot,prior,log,bind)
        except (ValueError,OSError) as exc:
            if not fault:
                raise AssertionError(logs[-5:]) from exc
            check(fault=='readback' or 'install_sent=1' not in logs, '写前拒绝失效')
            if fault in ('stale','plan','readback'):
                code={'stale':'flash_mismatch','plan':'plan_mismatch','readback':'program'}[fault]
                check('HS03-ONE error='+code in logs, '未命中预期的相机端拒绝：'+fault)
        else:
            check(not fault and job['order']==order and job['after']==sha(new), '计划或异常处理有误')
            check(reads(dest)==source and logs.count('install_sent=1')==int(bool(order)), '备份或写入次数错误')
        finally:
            host.stdin.close()
            host.wait(timeout=10)
            ram.wait(timeout=10)
    expected=new if not fault else source
    if fault=='stale':
        expected=flip(old,0x5c0004)
    if fault=='readback':
        pos=order[0]
        expected=old[:pos]+new[pos:pos+BLOCK]+old[pos+BLOCK:]
    check(nor.read_bytes()==expected, '故障后数据不符：'+str(fault))
    return dest


def run(packages, *, clear_pairing=True, export=None):
    old=factory()
    for mode in ('custom','stock'):
        slot=read_target(SLOTS,mode)
        new,order,_=build_plan(old,mode,slot,clear_pairing=clear_pairing)
        with tempfile.TemporaryDirectory(dir=PRIVATE,prefix='one-test-') as tmp:
            work=Path(tmp)
            (work/'reports').symlink_to(IPC/'reports',target_is_directory=True)
            info=stage(work,mode,slot,packages,clear_pairing)
            test_program(work,old,new,order,clear_pairing=clear_pairing)
            dest=simulate(work,info,old,slot)
            prior,policy=recovery_job(dest,mode,slot)
            check(prior==old and policy==clear_pairing,'续写策略不一致')
            mid=old[:APP]+bytes([255])*BLOCK+new[APP+BLOCK:]
            simulate(work,info,mid,slot,prior=prior)
            simulate(work,info,new,slot)
            if clear_pairing:
                check(order[0]==PAIR and new[PAIR:PAIR+BLOCK]==EMPTY_PAIR,'配对重置错误')
                # Same firmware, only the pair record needs resetting. Also exercise
                # recovery of a power loss between erasing and programming 02.conf.
                paired=old[:APP]+slot+old[END:]
                reset=simulate(work,info,paired,slot)
                check(recovery_job(reset,mode,slot)==(paired,True),'仅清配对恢复记录错误')
                erased=old[:PAIR]+b'\xff'*BLOCK+old[PAIR+BLOCK:]
                simulate(work,info,erased,slot,prior=prior)
                print('通过同版本单块清配对、配对擦除中断续写及恢复记录检查。')
            if mode=='custom':
                for fault in ('session','truncated','disk','model','plan','stale','local','readback'):
                    simulate(work,info,old,slot,fault=fault)
                print('通过会话变化、截断、落盘失败、错机、计划不符、配置变化、备份变化和写后回读错误拦截。')
            if export:
                export(work, info, slot)
            print(f'{mode}: 单次 RAM 流程 {len(order)} 块、末块续写、同版本零写入通过。',flush=True)
        old=old[:APP]+slot+old[END:]


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packages',action='store_true')
    parser.add_argument('--keep-pairing',action='store_true')
    os.umask(0o077)
    args=parser.parse_args()
    run(args.packages,clear_pairing=not args.keep_pairing)
