#!/usr/bin/env python3
"""HS03 Mac USB installer. No USB access unless explicitly requested."""
import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
from app_only import (APP, TARGETS, check, sha)
from images import (KIT, PRIVATE, IPC, reads, factory, identify,
                    normalized_r19, legacy_plan, PAIR)
from package_usb import prepare_legacy, compile_host
from one_session import record, recovery_job
from portable import alert, finish, DATA
from usb_marker import compile_tools, current, paired_session, stamp, REPORTS, IMAGES
from hs03_backup import save_backup

# Private, locally built release. Never accepts an arbitrary firmware file.
RELEASE=PRIVATE/'hs03-liteos-L5'
CUSTOM='f5d6e1831de8d70566c1fcc1cdeafd1b5a3c4448d9dddd68d17d89ecce69dee1'
PORT=34668544
SLOTS=KIT/'主程序'


def custom():
    from verify_app import verify
    img=(RELEASE/'app/custom.bin').read_bytes()
    check(sha(img)==CUSTOM,'自制版本不匹配')
    check(verify(img)==json.loads((RELEASE/'app/emulation.json').read_text()),'模拟结果变化')
    return img


def legacy_test():
    stock=factory(); app=custom(); r19=normalized_r19()
    for source,mode,expected,name in [(r19,'stock',stock,'stock'),(r19,'custom',app,'custom'),(app,'stock',stock,'rollback')]:
        target,order,_=legacy_plan(source,mode,app)
        rec=json.loads((RELEASE/name/'verified.json').read_text())
        check(sha(source)==rec['before'] and sha(target)==rec['after'] and target==expected and order==rec['order'],'reference image')
        check(sha((RELEASE/name/'install.ram').read_bytes())==rec['ram_sha256'] and len(rec['cases'])==6,'RAM package')
        print(f'{name} offline blocks={len(order)} OK')
    # Model an interrupted application write, an updated pairing, a different
    # device, two live R19 slots and a second stock pass with no changes.
    def flip(b,off):return b[:off]+bytes([b[off]^1])+b[off+1:]
    for source in (flip(app,APP+0x40111),flip(app,PAIR+10),flip(flip(r19,0x7b0004),0x7c0004)):
        check(legacy_plan(source,'stock')[0]==stock,'rollback')
    for addr in (0x2000,0x510010,0x560008):
        try: legacy_plan(flip(app,addr),'stock')
        except ValueError:continue
        raise ValueError('错机没有拒绝')
    check(legacy_plan(stock,'stock')[1]==[],'duplicate write')
    check(legacy_plan(app,'custom',app)[1]==[],'duplicate custom write')
    check(legacy_plan(flip(app,0x7d0010),'stock')[0]==flip(stock,0x7d0010),'radio backup overwritten')
    print('双份原厂备份、错机拒绝、保护区域、配置恢复与中断后重建检查通过。未访问 USB。')


def recovery_source(directory, mode, slot):
    # Historical app-only packager has no authority over the pairing slot.
    prior, clear = recovery_job(directory, mode, slot)
    check(not clear, '清配对任务只能用单次 RAM 工具续写')
    return prior


def connect(work,log,phase):
    def status(s):
        if s.startswith('现在请重新短接'):
            s=phase+'。现在请短接 ID 与 GND 上电，看到 ACK 松开短接，保留 USB。'
            alert(s)
        if s.startswith('已收到下载握手'):
            s='已收到 ACK，请松开 ID 与 GND，保持 USB 供电。'
            alert(s)
        log(s)
    check(current() is None,'已有下载设备。请先断开，重新启动后等 ready 提示。')
    dev=paired_session(work,status,wait_seconds=1800,install=True)
    check(dev and dev['locationID']==PORT,'需要使用之前备份相机的 USB 口')
    return dev


def bind_session(dev,report,mode,identity):
    check(current()==dev,'USB 会话变化')
    record(REPORTS/f"trial-{dev['sessionID']}.json",
           dict(device=dev,log=report.name,mode='liteos-'+mode,sha256=identity))


def transport(work,log,mode,report,plan=None):
    # Dedicated read-only loader and the original unit's legacy migration only.
    writing=plan is not None
    phase='R19 迁移第二次，准备写入'+TARGETS[mode] if writing else '只读备份'
    dev=connect(work,log,phase)
    name='host' if writing else 'marker'
    identity=plan['ram_sha256'] if writing else IMAGES['backup'][1]
    complete=False; sent=False; verified=[]
    with sp.Popen([work/name,'--marker'],cwd=work,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as proc:
        for line in proc.stdout:
            s=line.strip(); log(s)
            if s=='waiting_for_session_check=1':
                try:
                    bind_session(dev,report,mode if writing else 'read',identity)
                    proc.stdin.write('paired\n')
                finally:proc.stdin.close()
            if s=='install_sent=1':
                sent=True
                log('写入已开始。直到两轮回读完成前，请保持供电，不按 Reset。')
            if writing and s.startswith('HS03-UPDATE verified='):
                verified.append(int(s.split('offset=')[1],16))
            if writing and s=='HS03-UPDATE complete='+plan['after']:complete=True
    check(proc.returncode==0 and (not writing or (sent and complete and verified==plan['order'])),
          '写入结果未确认，请保持供电并检查日志。' if sent else 'USB 传输或回读未完成，请保留日志。')
    return dev


def capture(report,log):
    with tempfile.TemporaryDirectory(prefix='hs03-read-') as name:
        work=Path(name)
        compile_tools(work,'backup',log)
        dev=transport(work,log,'capture',report)
        save_backup(work/'nor.wire',IPC,report,dev,IMAGES['backup'][1],log)
    dest=PRIVATE/report.stem
    source=reads(dest); meta=json.loads((dest/'verified.json').read_text())
    check(meta['jedec']=='c22017' and meta['sr1']=='0x40' and meta['sha256']==[sha(source)]*2,'SPI 芯片或文件不匹配')
    log('双份回读和芯片校验通过，备份保存在 '+str(dest))
    return dest,source


def migrate_legacy(mode, report, log):
    original = factory()
    candidate = custom() if mode == 'custom' else None
    log('本机专用 R19 布局迁回，涉及原厂资源区，须两次上电。目标 '+TARGETS[mode])
    dest, source = capture(report, log)
    check(identify(source, original) == 'R19', '该迁移命令只适用于本机已知 R19 布局')
    plan,body=prepare_legacy(dest/mode, source, mode, candidate)
    log(f'目标 {TARGETS[mode]}，共 {len(plan["order"])} 块，整片预期 SHA256 {plan["after"]}')
    with tempfile.TemporaryDirectory(prefix='hs03-write-') as name:
        work=Path(name)
        compile_host(work,plan,body)
        check(reads(dest)==source,'现场备份变化')
        transport(work,log,mode,report,plan)
    return dest,plan


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',choices=['test','backup','stock','custom'],default='test')
    options=parser.add_mutually_exclusive_group()
    options.add_argument('--clear-pairing',action='store_true',help='清除相机 Wi-Fi 和配对记录；续写自动沿用首次任务选择')
    options.add_argument('--resume', type=Path, help='中断前首次线刷的备份目录')
    options.add_argument('--migrate-r19', action='store_true', help='仅旧测试机 R19 迁回原厂布局，涉及多个分区')
    args=parser.parse_args()
    mode=args.mode
    if (args.resume or args.migrate_r19 or args.clear_pairing) and mode not in TARGETS:
        parser.error('清配对、续写与迁移只可用于 stock 或 custom')
    os.umask(0o077)
    if mode=='test':
        from test_app_only import selftest
        selftest(SLOTS)
        legacy_test()
        return
    if mode in TARGETS and not args.migrate_r19:
        program=KIT/'预编译/bin/hs03/hs03'
        if not program.is_file():
            parser.error('缺少预编译线刷工具，请重新解压完整发行包。')
        os.execv(program, [str(program), *sys.argv[1:]])
    report=REPORTS/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+f'-liteos-{mode}-{os.getpid()}.log')
    # Share the lock with every copy of the standalone release.
    (DATA/'private-backups').mkdir(mode=0o700,parents=True,exist_ok=True)
    with (DATA/'private-backups/hs03-wired.lock').open('a') as lock, report.open('x') as stream:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def log(s):
            line=stamp()+' '+s
            print(line,flush=True);print(line,file=stream,flush=True)
        log('log='+str(report))
        try:
            if mode=='backup':
                capture(report,log)
            else:
                dest,plan=migrate_legacy(mode,report,log)
                finish(mode,dest,plan,log)
        except (OSError,ValueError,sp.SubprocessError) as error:
            log('stopped='+str(error))
            raise SystemExit(1) from None

if __name__=='__main__':main()
