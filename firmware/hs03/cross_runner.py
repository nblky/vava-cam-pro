"""Portable HS03 runner. Executed by the bundled, isolated Python runtime."""
import argparse
from contextlib import contextmanager
import datetime
import os
from pathlib import Path
import subprocess
import tempfile

from app_only import (APP, END, SIZE, PAIR, BLOCK, CLEAR_SCOPE, EMPTY_PAIR, TARGETS,
                      check, sha, version, profile_id, changed_blocks)
from cross_transport import Direct, boot, transact_usb
from cross_usb import Backend, library
from one_plan import model_guard
from one_session import record, recovery_job
from release_pins import FILES, PROFILES

WIN = os.name == 'nt'
ROOT = Path(__file__).resolve().parent
LIB = 'libusb-1.0.dll' if WIN else 'libusb-1.0.so.0'
MODEL = 'model.exe' if WIN else 'model'


def data_root():
    if WIN:
        return Path(os.environ['LOCALAPPDATA'])/'HS03-USB'
    return Path.home()/'.local/share/HS03-USB'


def checked(name):
    path = ROOT/name
    check(path.is_file() and not path.is_symlink(), '文件缺失：'+name)
    data = path.read_bytes()
    check(sha(data)==FILES[name], '文件校验失败，请重新解压：'+name)
    return data


def stage(work,mode,clear,resume=None):
    slot = checked('profiles/HS03-'+TARGETS[mode]+'.bin')
    check(version(slot)==TARGETS[mode],'错误的主程序版本')
    prior = None
    if resume:
        prior, clear = recovery_job(resume,mode,slot)
    key = mode+('-clear' if clear else '-keep')
    info = PROFILES[key]
    image = checked('profiles/'+key+'.ram')
    check(info['transport']=='single-ram-v3' and info['mode']==mode
          and info['scope']==(CLEAR_SCOPE if clear else 'app-only')
          and info['profile']==profile_id(slot,clear) and info['slot_sha256']==sha(slot)
          and info['ram_sha256']==sha(image),'RAM 目标或配对权限不符')
    model = checked('profiles/'+key+'.'+MODEL)
    with (work/MODEL).open('xb') as f:
        f.write(model)
    (work/MODEL).chmod(0o700)
    check((work/MODEL).read_bytes()==model,'写入校验组件失败')
    fixture = bytearray(b'\xff'*SIZE)
    fixture[APP:END] = slot
    fixture[PAIR:PAIR+BLOCK] = EMPTY_PAIR
    model_guard(work,bytes(fixture),bytes(fixture),[],clear_pairing=clear)
    return info,slot,prior,image


@contextmanager
def exclusive(folder):
    with (folder/'hs03.lock').open('a+b') as f:
        f.seek(0)
        try:
            if WIN:
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise ValueError('无法锁定线刷任务，请先关闭其他刷机工具。') from None
        yield


def stamp():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def install(root,lib,prelude,args,report,log):
    log('请先不要上电。正在校验预编译文件。')
    with tempfile.TemporaryDirectory(dir=root/'private-backups',prefix='work-') as tmp:
        work = Path(tmp)
        if args.mode=='probe':
            info,_,_,image = stage(work,'stock',False)
            log('仅检测下载和临时系统两个 USB 接口，不发送擦写指令。')
            with Backend(lib) as bus, boot(bus,prelude,image,log) as (pipe,dev):
                Direct(pipe,log).expect('HS03-ONE profile='+info['profile'],startup=True)
                log('USB 两阶段检测通过：'+dev['port']+'。本次未擦写，请解除短接并断电。')
            return
        info,slot,prior,image = stage(work,args.mode,args.clear_pairing,args.resume)
        action = ('清除相机 Wi-Fi、基站绑定和 L5 地址' if info['scope']==CLEAR_SCOPE
                  else '保留相机配对记录')
        log(f'目标 {version(slot)}，{action}。只接一台相机。')
        entered = False
        try:
            with Backend(lib) as bus, boot(bus,prelude,image,log) as (pipe,dev):
                log('USB 物理端口已确认：'+dev['port'])
                entered = True
                # transact logs the write status itself, including on interruption.
                dest,plan = transact_usb(pipe,work,root,report,dev,info,slot,prior,log)
        except BaseException:
            if not entered:
                log('未发送写入指令，本次未擦写。')
            raise
        if plan['order']:
            try:
                record(dest/'written.json',dict(target=args.mode,sha256=plan['after'],
                                                at=stamp(),scope=plan['scope']))
            except OSError as err:
                log('回读通过，未能保存完成记录：'+str(err))
            log('写入和两轮整片回读通过。请解除短接，断电后正常上电。')
        else:
            log('内容相同，无需写入。请解除短接，断电后正常上电。')
        if plan['scope']==CLEAR_SCOPE:
            log('已确认相机配对为空，请重新配网。')
            if args.mode=='custom':
                log('按配对键约 5 秒松开，连接 HS03-Local。手机手动设置 192.168.43.2/24，'
                    '网关 192.168.43.1，访问 http://192.168.43.1/')


def selftest(private):
    # Exercise the packaged executables on actual slot differences, without USB.
    with tempfile.TemporaryDirectory(dir=private,prefix='hs03-test-') as tmp:
        d = Path(tmp)
        with exclusive(d):
            record(d/'check.json',dict(ok=True))
        for mode in TARGETS:
            other = 'custom' if mode=='stock' else 'stock'
            previous = checked('profiles/HS03-'+TARGETS[other]+'.bin')
            for clear in (True,False):
                sub = d/(mode+str(clear))
                sub.mkdir()
                info,slot,_,_ = stage(sub,mode,clear)
                new = bytearray(b'\xff'*SIZE)
                new[APP:END] = slot
                new[PAIR:PAIR+BLOCK] = EMPTY_PAIR
                old = bytearray(new)
                old[APP:END] = previous
                old[PAIR] ^= 1
                if not clear:
                    new[PAIR] = old[PAIR]
                order = changed_blocks(old,new,clear_pairing=clear)
                check(len(order)==59+int(clear) and order[-1]==APP,'差异块自检失败')
                model_guard(sub,bytes(old),bytes(new),order,clear_pairing=clear)
                print(version(slot),info['scope'],len(order),'OK',flush=True)
    print('离线自检通过，未访问 USB。',flush=True)


def main():
    parser = argparse.ArgumentParser(description='VA-HS03 原厂布局线刷。默认仅离线自检。')
    parser.add_argument('mode',nargs='?',choices=['test','probe',*TARGETS],default='test',
                        help='test 离线自检；probe 接机检测，仅读取 RAM 启动回执；stock 回刷原厂；custom 刷入 L5')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--clear-pairing',action='store_true',help='清除相机 Wi-Fi 和配对记录')
    group.add_argument('--resume',type=Path,help='首次线刷备份目录，自动沿用配对策略')
    args = parser.parse_args()
    if args.mode not in TARGETS and (args.clear_pairing or args.resume):
        parser.error('检测模式不能指定写入选项')
    os.umask(0o077)
    root = data_root()
    private = root/'private-backups'
    private.mkdir(mode=0o700,parents=True,exist_ok=True)
    checked(LIB)
    lib = library(ROOT/LIB)
    prelude = checked('profiles/prelude.bin')
    check(len(prelude)==64,'启动文件长度异常')
    if args.mode=='test':
        return selftest(private)
    logs = root/'reports/hiusbburn'
    logs.mkdir(mode=0o700,parents=True,exist_ok=True)
    report = logs/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+
                   f'-liteos-{args.mode}-{os.getpid()}.log')
    with exclusive(private),report.open('x',encoding='utf-8') as stream:
        def log(s):
            line = stamp()+' '+s
            print(line,file=stream,flush=True)
            print(line,flush=True)
        log('日志：'+str(report))
        try:
            install(root,lib,prelude,args,report,log)
        except KeyboardInterrupt:
            log('操作中断。若已开始写入，请保持供电并保留日志和首次备份。')
            raise SystemExit(1) from None
        except Exception as err:
            log('停止：'+str(err))
            raise SystemExit(1) from None


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,KeyError,AttributeError,subprocess.SubprocessError) as err:
        raise SystemExit('停止：'+str(err)) from None
    except KeyboardInterrupt:
        raise SystemExit('操作中断。') from None
