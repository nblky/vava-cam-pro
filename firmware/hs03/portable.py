"""Offline Mac installer. The signed launcher embeds the approved file manifest."""
import argparse
import datetime
import fcntl
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import tempfile

from app_only import (APP, END, SIZE, PAIR, BLOCK, EMPTY_PAIR, CLEAR_SCOPE, TARGETS,
                      check, profile_id, sha, version)
from one_plan import model_guard
from one_session import exchange, record, recovery_job
from portable_usb import current, paired_session, stamp

LIB = 'libusb-1.0.0.dylib'
DATA = Path.home()/'Library/Application Support/HS03-USB'


def checked(folder, pins, name):
    path = folder/name
    check(path.is_file() and not path.is_symlink(), '缺少原始文件：'+name)
    data = path.read_bytes()
    check(sha(data) == pins[name], '文件校验不通过，请重新解压原始工具包：'+name)
    return data


def stage(folder, manifest, work, mode, clear, resume=None):
    pins = manifest['files']
    slot = checked(folder, pins, 'HS03-'+TARGETS[mode]+'.bin')
    check(version(slot) == TARGETS[mode], '主程序版本与目标不符')
    prior = None
    if resume:
        prior, clear = recovery_job(resume, mode, slot)
    name = mode + ('-clear' if clear else '-keep')
    info = manifest['profiles'][name]
    check(info['transport'] == 'single-ram-v3' and info['mode'] == mode
          and info['scope'] == (CLEAR_SCOPE if clear else 'app-only')
          and info['slot_sha256'] == sha(slot) and info['profile'] == profile_id(slot, clear),
          '预编译程序与目标或配对策略不符')
    # Run only verified bytes. The working directory, nor.wire and all backups
    # stay outside the distributable folder, including on read-only volumes.
    for src, dst in [(LIB, LIB), ('watch', 'watch'), (name+'.host', 'host'), (name+'.model', 'model')]:
        path = work/dst
        with path.open('xb') as f:
            f.write(checked(folder, pins, src))
        path.chmod(0o700)
        check(sha(path.read_bytes()) == pins[src], '暂存校验失败：'+src)

    # Both helpers reject this argument before calling libusb_init. Confirm
    # dyld and code loading work before asking for the short boot window.
    for helper in ('watch', 'host'):
        result = sp.run([work/helper, '--offline'], capture_output=True, timeout=60)
        check(result.returncode == 2, '无法启动 USB 组件：'+helper)
    fixture = bytearray(b'\xff'*SIZE)
    fixture[APP:END] = slot
    fixture[PAIR:PAIR+BLOCK] = EMPTY_PAIR
    model_guard(work, bytes(fixture), bytes(fixture), [], clear_pairing=clear)
    return info, slot, prior


def alert(message):
    try:
        sp.Popen(['/usr/bin/osascript','-e',f'display notification "{message}" with title "HS03 USB"'],
                 stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    except OSError:
        pass  # Terminal instructions are authoritative.


def finish(mode, dest, plan, log):
    if not plan['order']:
        log('内容相同，无需写入。请解除短接，断电后正常上电。')
    else:
        try:
            record(dest/'written.json', dict(target=mode, sha256=plan['after'], at=stamp(),
                                             scope=plan.get('scope', 'legacy-r19')))
        except OSError as error:
            log('回读已通过，但未能保存完成记录 written.json，请保留日志：'+str(error))
        log('写入和两轮整片回读通过。请解除短接，断电后正常上电。')
    if plan.get('scope') == CLEAR_SCOPE:
        log('已确认相机配对记录为原厂未配对状态。正常上电后请重新配网。')
        if mode == 'custom':
            log('按配对键约 5 秒后松开，连接免密热点 HS03-Local。')
            log('手机手动设 192.168.43.2/24，网关 192.168.43.1，打开 http://192.168.43.1/')
    alert('校验通过，可以解除短接，断电后正常上电。')


def install(folder, manifest, args, report, log):
    mode = args.mode
    log('正在校验预编译组件，请先不要上电。')
    with tempfile.TemporaryDirectory(dir=DATA/'private-backups', prefix='work-') as tmp:
        work = Path(tmp)
        info, slot, prior = stage(folder, manifest, work, mode, args.clear_pairing, args.resume)
        action = ('清除相机 Wi-Fi 和基站绑定（含 L5 服务地址）'
                  if info['scope'] == CLEAR_SCOPE else '保留相机配对记录')
        log(f'预编译组件校验通过。目标 {TARGETS[mode]}，{action}。')

        def status(line):
            if line.startswith('现在请重新短接'):
                line = '现在请短接 ID 与 GND 上电一次。收到 ACK 松开短接，保持 USB 供电。'
                alert(line)
            elif line.startswith('已收到下载握手'):
                alert(line)
            log(line)

        dev = paired_session(work, status)
        def bind():
            check(current() == dev, 'USB 会话变化')
            record(report.parent/f"trial-{dev['sessionID']}.json",
                   dict(device=dev, log=report.name, mode='liteos-'+mode, sha256=info['ram_sha256']))

        with sp.Popen([work/'host','--marker'], cwd=work, stdin=sp.PIPE,
                      stdout=sp.PIPE, text=True) as proc:
            dest, plan = exchange(proc, work, DATA, report, dev, info, secrets.token_hex(16),
                                  slot, prior, log, bind)
    finish(mode, dest, plan, log)


def selftest(folder, manifest):
    for mode in TARGETS:
        for clear in (True, False):
            with tempfile.TemporaryDirectory(prefix='hs03-selftest-') as tmp:
                work = Path(tmp)
                info, slot, _ = stage(folder, manifest, work, mode, clear)
                print(f"{version(slot)} {info['scope']} OK", flush=True)
    print('离线自检通过，未访问 USB。', flush=True)


def main(manifest):
    parser = argparse.ArgumentParser(description='VA-HS03 原厂布局线刷。默认仅离线自检。')
    parser.add_argument('mode', nargs='?', choices=['test', *TARGETS], default='test')
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--clear-pairing', action='store_true', help='清除 Wi-Fi 和相机配对记录')
    options.add_argument('--resume', type=Path, help='首次线刷备份目录，自动沿用配对策略')
    args = parser.parse_args()
    os.umask(0o077)
    folder = Path(sys.executable).resolve().parents[1]/'profiles'
    if args.mode == 'test' and (args.clear_pairing or args.resume):
        parser.error('自检模式不能指定写入选项')
    try:
        if args.mode == 'test':
            selftest(folder, manifest)
            return
        logs = DATA/'reports/hiusbburn'
        private = DATA/'private-backups'
        for d in (DATA, logs, private):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        report = logs/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+
                       f'-liteos-{args.mode}-{os.getpid()}.log')
        with (private/'hs03-wired.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('另一项线刷正在运行，请等待其完成。') from None
            with report.open('x') as stream:
                def log(s):
                    line = stamp()+' '+s
                    print(line, flush=True)
                    print(line, file=stream, flush=True)
                log('日志：'+str(report))
                try:
                    install(folder, manifest, args, report, log)
                except (ValueError, OSError, KeyError, sp.SubprocessError) as error:
                    log('停止：'+str(error))
                    raise SystemExit(1) from None
    except (ValueError, OSError, KeyError, sp.SubprocessError) as error:
        raise SystemExit('停止：'+str(error)) from None
    except KeyboardInterrupt:
        raise SystemExit('操作中断。若已开始写入，请保持供电并保留日志。') from None
