#!/usr/bin/env python3
"""Start or stop the local camera server on macOS. No boot-time registration."""
import argparse
import datetime
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import time
import urllib.request

ROOT = Path.home()/'Library/Application Support/VAVA Local'
STATE = ROOT/'data/state'
BINARY = ROOT/'app/bin/vava-server'
CAMERAS = STATE/'cameras'
PID = ROOT/'server.pid'
WEB = 'http://127.0.0.1:18080/'


def local_time_offset_seconds():
    """Return the Mac's current UTC offset, including daylight-saving rules."""
    offset = datetime.datetime.now().astimezone().utcoffset()
    if offset is None:
        raise RuntimeError('无法读取本机时区')
    seconds = int(offset.total_seconds())
    if not -86400 <= seconds <= 86400:
        raise RuntimeError('本机时区偏移超出摄像头协议范围')
    return seconds


def status():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(CAMERAS/'control.sock'))
        client.sendall(b'status\n')
        with client.makefile('rb') as response:
            data=json.loads(response.readline(131072))
    if not data.get('ok') or not data['network'].get('local_pairing'):
        raise RuntimeError('本地服务状态异常')
    return data


def running():
    if not PID.exists():
        return None
    pid=int(PID.read_text().strip())
    if pid<2:
        raise RuntimeError('进程编号异常')
    check=subprocess.run(['/bin/ps','-ww','-p',str(pid),'-o','command='],text=True,stdout=subprocess.PIPE)
    if check.returncode or not check.stdout.startswith(str(BINARY)+' --local '):
        return None
    return pid


def ready(pid,bind):
    if running()!=pid or status()['network']['camera_bind']!=bind:
        return False
    # Always check this Mac, including on hosts with an HTTP proxy configured.
    web=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with web.open(WEB+'api/v1/setup',timeout=2) as reply:
        return json.load(reply).get('ok') is True


def start():
    bind=str(ipaddress.IPv4Address((ROOT/'camera-ip').read_text().strip()))
    pid=running()
    if pid:
        try:
            if not ready(pid,bind):
                raise SystemExit('当前服务的相机地址或网页状态与配置不符。请检查 camera-ip。')
        except (ValueError,OSError,RuntimeError) as error:
            raise SystemExit('进程正在运行，网页或相机服务暂不可用，请稍后重试。') from error
    else:
        env={'PATH':'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
             'VAVA_MODE':'local','VAVA_DATA_DIR':str(STATE.parent),'VAVA_SERVER_BIN':str(BINARY),
             'VAVA_WEB_DIR':str(ROOT/'app/share/vava-server/web'),'VAVA_CAMERA_BIND':bind,
             'VAVA_RTSP_PORT':'18554','VAVA_WEB_PORT':'18080','VAVA_WEB_BIND':'127.0.0.1',
             'VAVA_TIME_OFFSET_SECONDS':str(local_time_offset_seconds())}
        env['VAVA_FFMPEG']=shutil.which('ffmpeg',path=env['PATH']) or '/usr/local/bin/ffmpeg'
        if (ROOT/'initial-password').is_file():
            env['VAVA_ADMIN_PASSWORD_FILE']=str(ROOT/'initial-password')
        with (ROOT/'service.log').open('ab') as log:
            server=subprocess.Popen([ROOT/'app/libexec/vava-server-run'],cwd=ROOT,env=env,
                stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
            PID.write_text(str(server.pid)+'\n')
        for _ in range(100):
            if server.poll() is not None:
                PID.unlink(missing_ok=True)
                raise SystemExit(f'服务启动失败，请检查有线地址及端口占用。日志在 {ROOT}/service.log')
            try:
                if ready(server.pid,bind):
                    break
            except (ValueError,OSError,RuntimeError):
                pass
            time.sleep(.1)
        else:
            server.terminate()
            server.wait(timeout=10)
            PID.unlink(missing_ok=True)
            raise SystemExit('本机服务启动超时')
    print('VAVA Home 已启动',WEB,flush=True)


def stop():
    pid=running()
    if not pid:
        print('本机服务未运行。')
        return
    state=status()
    if (state['pair_window_ms'] or state['pairing']['active'] or state['removal']['active'] or
        any(c['viewers'] or c['live_requested'] or c['recording']['active'] or c['recording']['finishing']
            for c in state['devices'])):
        raise SystemExit('仍在观看、录像、配对或移除设备，请结束后再停止服务。')
    if pid!=running():
        raise SystemExit('服务进程已变化。')
    os.kill(pid,signal.SIGTERM)
    for _ in range(120):
        if not running():
            PID.unlink(missing_ok=True)
            print('本机服务已停止。')
            return
        time.sleep(.1)
    raise SystemExit('服务还在退出，请稍后查看状态。')


def power_status(cam):
    age=cam.get('heartbeat_age_ms',-1)
    samples=cam.get('battery_samples') or []
    last=samples[0] if samples else {}
    if age>=0:
        level,supply=cam.get('battery_raw'),cam.get('power_raw')
        estimate=cam.get('charge_percent')
        when=f'{age//1000} 秒前'
    elif age==-1 and cam.get('paired') and last.get('at_ms'):
        level,supply=last.get('percent'),last.get('power_raw')
        estimate=last.get('charge_percent')
        when=datetime.datetime.fromtimestamp(last['at_ms']/1000).strftime('%m-%d %H:%M:%S')
    else:
        return '暂无上报'
    percent=f'{level}%' if type(level) is int and 0<=level<=100 else '未知'
    if supply==1 and type(level) is int and 0<=level<100 and type(estimate) is int and 0<=estimate<100:
        percent=f'{estimate}%（充电表，相机上报 {percent}）'
    power={0:'电池供电',1:'外接电源'}.get(supply,'供电未知')
    return f'{percent}（{when}上报，{power}）'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('open','start','stop','status','copy-password'))
    args=parser.parse_args()
    os.umask(0o077)
    if not BINARY.is_file():
        raise SystemExit('尚未安装本地服务，见 docs/LOCAL_SERVER.md。')
    with (ROOT/'launcher.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if args.action=='stop':
            stop()
        elif args.action=='copy-password':
            password=ROOT/'initial-password'
            if not password.is_file():
                raise SystemExit('本机使用网页创建的账户，没有生成初始密码。')
            subprocess.run(['/usr/bin/pbcopy'],input=password.read_bytes().strip(),check=True)
            print('初始密码已复制，用户名为 admin。如果您已经修改过密码，请用新密码登录。')
        elif args.action=='status':
            if not running():
                raise SystemExit('本机服务未运行。')
            print('VAVA Home', WEB)
            for cam in status()['devices']:
                print('摄像头',cam['slot']+1,cam['state'],'观看数',cam['viewers'],'电量',power_status(cam))
        else:
            start()
            if args.action=='open':
                if (ROOT/'initial-password').is_file():
                    print('用户名 admin，首次登录可双击“复制VAVA初始密码.command”。')
                subprocess.run(['/usr/bin/open',WEB],check=True)


if __name__=='__main__':
    main()
