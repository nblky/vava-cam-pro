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
from images import (PRIVATE, IPC, reads, check, factory, sha, identify,
                    normalized_r19, build_plan, APP, PAIR)
from package_usb import prepare, compile_host
from usb_marker import compile_tools, current, paired_session, stamp, REPORTS, IMAGES
from hs03_backup import save_backup

# Private, locally built release. Never accepts an arbitrary firmware file.
RELEASE=PRIVATE/'hs03-liteos-L3'
CUSTOM='38e17d93f1bb45f40ba7cb00984b24cfe9c632ad4a5ad64fa0fa68efa6fa2da2'
PORT=34668544


def custom():
    from verify_app import verify
    img=(RELEASE/'app/custom.bin').read_bytes()
    check(sha(img)==CUSTOM,'自制版本不匹配')
    check(verify(img)==json.loads((RELEASE/'app/emulation.json').read_text()),'模拟结果变化')
    return img


def selftest():
    stock=factory(); app=custom(); r19=normalized_r19()
    for source,mode,expected,name in [(r19,'stock',stock,'stock'),(r19,'custom',app,'custom'),(app,'stock',stock,'rollback')]:
        target,order,_=build_plan(source,mode,app)
        rec=json.loads((RELEASE/name/'verified.json').read_text())
        check(sha(source)==rec['before'] and sha(target)==rec['after'] and target==expected and order==rec['order'],'reference image')
        check(sha((RELEASE/name/'install.ram').read_bytes())==rec['ram_sha256'] and len(rec['cases'])==6,'RAM package')
        print(f'{name} offline blocks={len(order)} OK')
    # Model an interrupted application write, an updated pairing, a different
    # device, two live R19 slots and a second stock pass with no changes.
    def flip(b,off):return b[:off]+bytes([b[off]^1])+b[off+1:]
    for source in (flip(app,APP+0x40111),flip(app,PAIR+10),flip(flip(r19,0x7b0004),0x7c0004)):
        check(build_plan(source,'stock')[0]==stock,'rollback')
    for addr in (0x2000,0x510010,0x560008):
        try: build_plan(flip(app,addr),'stock')
        except ValueError:continue
        raise ValueError('错机没有拒绝')
    check(build_plan(stock,'stock')[1]==[],'duplicate write')
    check(build_plan(app,'custom',app)[1]==[],'duplicate custom write')
    check(build_plan(flip(app,0x7d0010),'stock')[0]==flip(stock,0x7d0010),'radio backup overwritten')
    print('双份原厂备份、错机拒绝、保护区域、配置恢复与中断后重建检查通过。未访问 USB。')


def alert(text):
    if sys.platform=='darwin':
        sp.Popen(['/usr/bin/osascript','-e',f'display notification "{text}" with title "HS03 USB"'],
                 stdout=sp.DEVNULL,stderr=sp.DEVNULL,stdin=sp.DEVNULL)


def transport(work,log,mode,report,plan=None):
    writing=plan is not None
    phase='第二次，准备写入'+('原厂固件' if mode=='stock' else '自制固件') if writing else '第一次，只读备份'
    def status(s):
        if s.startswith('现在请重新短接'):
            s=phase+'。现在请短接 ID 与 GND 重新上电，看到 ACK 松开短接，保留 USB。'
            alert(s)
        if s.startswith('已收到下载握手'):
            alert('已收到 ACK，请松开 ID 与 GND，保持 USB 供电。')
        log(s)
    check(current() is None,'已有下载设备。请先断开，重新启动后等 ready 提示。')
    dev=paired_session(work,status,wait_seconds=1800,install=True)
    check(dev and dev['locationID']==PORT,'需要使用之前备份相机的 USB 口')
    name='host' if writing else 'marker'
    identity=plan['ram_sha256'] if writing else IMAGES['backup'][1]
    complete=False; sent=False; verified=[]
    with sp.Popen([work/name,'--marker'],cwd=work,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as proc:
        for line in proc.stdout:
            s=line.strip(); log(s)
            if s=='waiting_for_session_check=1':
                try:
                    check(current()==dev,'USB 会话变化')
                    with (REPORTS/f"trial-{dev['sessionID']}.json").open('x') as f:
                        json.dump(dict(device=dev,log=report.name,mode='liteos-'+(mode if writing else 'read'),sha256=identity),f)
                    proc.stdin.write('paired\n')
                finally:proc.stdin.close()
            if s=='install_sent=1':
                sent=True
                status('写入已开始。直到两轮回读完成前，请保持供电，不按 Reset。')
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
    source=reads(dest); record=json.loads((dest/'verified.json').read_text())
    check(record['jedec']=='c22017' and record['sr1']=='0x40' and record['sha256']==[sha(source)]*2,'SPI 芯片或文件不匹配')
    log('原机核对通过，当前布局 '+identify(source,factory()))
    return dest,source


def execute(mode,report,log):
    factory()
    candidate=custom() if mode=='custom' else None
    log({'stock':'目标为本机原厂 1.4.0.54，包括备份时的配对信息。','custom':'目标为本机 LiteOS 自制版 L3，配对热点免密，手动 IP。','backup':'只读备份。'}[mode])
    dest,source=capture(report,log)
    if mode=='backup':return
    log('第一次完成。请保持连接，等待第二次上电提示。')
    result=prepare(dest/mode,source,mode,candidate)
    if result is None:
        log('内容相同，无需写入。可以正常上电。');return
    plan,body=result
    log(f'目标 {mode}，共 {len(plan["order"])} 块，整片预期 SHA256 {plan["after"]}')
    with tempfile.TemporaryDirectory(prefix='hs03-write-') as name:
        work=Path(name)
        compile_host(work,plan,body)
        check(reads(dest)==source,'现场备份变化')
        transport(work,log,mode,report,plan)
    log('写入和两轮整片回读通过。请解除短接，断电后正常上电。')
    if mode=='custom':
        print('先忽略旧的 HS03-Setup。按配对键约 5 秒后松开，连接免密热点 HS03-Setup。')
        print('手机手动设 192.168.43.2/24，网关 192.168.43.1，打开 http://192.168.43.1/')
        print('热点开放约两分钟，表单明文传输，请在可信环境操作。',flush=True)
    (dest/'written.json').write_text(json.dumps(dict(target=mode,sha256=plan['after'],at=stamp()),indent=2)+'\n')
    alert('写入和双回读通过，可以正常上电。')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',choices=['test','backup','stock','custom'],default='test')
    mode=parser.parse_args().mode
    os.umask(0o077)
    if mode=='test':selftest();return
    report=REPORTS/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+f'-liteos-{mode}-{os.getpid()}.log')
    with (PRIVATE/'hs03-wired.lock').open('a') as lock, report.open('x') as stream:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def log(s):
            line=stamp()+' '+s
            print(line,flush=True);print(line,file=stream,flush=True)
        log('log='+str(report))
        try:execute(mode,report,log)
        except Exception as error:
            log('stopped='+str(error));raise

if __name__=='__main__':main()
