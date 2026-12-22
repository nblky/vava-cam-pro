"""Assemble the Windows/Linux kits from the verified RAM and cross-build caches."""
import argparse
from pathlib import Path
import json
import os
import shutil
import tempfile
import zipfile

import pack_linux
import pack_win
from app_only import CLEAR_SCOPE, TARGETS, check, sha, profile_id, version

from images import HERE, IPC, KIT

CACHE = IPC/'.hs03-cross'
RAM = CACHE/'ram'
PLATFORMS = {'win64':'Windows-x64', 'x86_64':'Linux-x86_64', 'aarch64':'Linux-arm64'}
PRELUDE_SHA = 'd9199bd0427d4156d486e829a0967863dac8f1326dc8eae5459c9fbff17f8125'
ENTRIES = {'0-离线自检':'test', '1-回刷原厂固件':'stock --clear-pairing',
           '2-刷入自制固件':'custom --clear-pairing'}

WIN = r"""适用于 Windows 10/11 x64。可以双击 .cmd，或在解压目录的 PowerShell 运行下列命令。
本包不自动改驱动。两阶段的 USB 设备都必须有可供 libusb 访问的驱动（建议 WinUSB）：
  12D1:D001  HiUSBBurn，短接上电时出现。
  0525:A4A6  临时系统，收到 ACK、松开短接并传完 RAM 后出现。
首次可运行 probe 让设备逐步出现。如果工具停在某个阶段，核对设备管理器中该相机的硬件 ID 和驱动。
只对已确认是这台相机的对应接口配置 WinUSB，不要更改主机控制器、集线器或其他设备。
首次装驱动可能错过本次握手窗口。结束检测后重新运行 probe，按提示再短接一次。"""
LINUX = """在解压目录打开终端，优先使用有 USB 访问权限的普通用户。需要 glibc 2.17+、libgcc_s.so.1 和可执行的用户目录。
如果解压工具丢失执行权限，先运行 chmod +x ./*.sh bin/bin/python3
USB 权限不足时，使用 systemd-logind 的本地图形会话可选用随包的 70-hs03-usb.rules。
它只匹配两个阶段的 VID/PID。由管理员检查规则后在本机执行：
  sudo install -m 0644 70-hs03-usb.rules /etc/udev/rules.d/70-hs03-usb.rules
  sudo udevadm control --reload-rules
重新插入时生效。无本地登录会话的主机请由管理员为这两个设备授予当前用户读写权限。
确认没有其他程序使用 12d1:d001 或 0525:a4a6。"""

def launchers(kit, arch):
    win = arch=='win64'
    ext = '.cmd' if win else '.sh'
    def emit(name, body):
        path = kit/(name+ext)
        path.write_text(body,encoding='ascii',newline='\r\n' if win else '\n')
        path.chmod(0o755)

    def command(args):
        if win:
            return (r'"%~dp0bin\python.exe" -I -B -X utf8 "%~dp0bin\launcher.py" '+args+'\n')
        return ('#!/bin/sh\nset -eu\n'
                'base=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)\n'
                'exec "$base/bin/bin/python3" -E -s -S -B -X utf8 "$base/bin/launcher.py" '+args+'\n')
    start = '@echo off\nsetlocal DisableDelayedExpansion\n' if win else ''
    emit('hs03',start+command('%*' if win else '"$@"')+('exit /b %errorlevel%\n' if win else ''))
    for name, args in ENTRIES.items():
        emit(name,start+command(args)+('set "rc=%errorlevel%"\npause\nexit /b %rc%\n' if win else ''))
    if not win:
        (kit/'70-hs03-usb.rules').write_text(''.join(
            'SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="%s", '
            'ATTR{idProduct}=="%s", TAG+="uaccess"\n' % ids
            for ids in [('12d1','d001'),('0525','a4a6')]))
    text = (HERE/'cross.txt').read_text().format(platform=PLATFORMS[arch],ext=ext,
            cmd=r'.\hs03.cmd' if win else './hs03.sh',run='双击 ' if win else './',
            setup=WIN if win else LINUX,
            data=r'%LOCALAPPDATA%\HS03-USB' if win else '~/.local/share/HS03-USB')
    (kit/'使用说明.txt').write_text(text,encoding='utf-8-sig' if win else 'utf-8',
                                   newline='\r\n' if win else '\n')


def assemble(kit, arch):
    dest = kit/'bin'
    win = arch=='win64'
    if win:
        pack_win.stage(dest)
    else:
        pack_linux.stage(dest,arch)
    notices = dest/('Licenses' if win else 'licenses')
    shutil.copyfile(CACHE/'model/zlib/LICENSE',notices/'zlib.txt')
    if not win:
        shutil.copyfile(CACHE/'model/tool/ziglang/lib/libc/musl/COPYRIGHT',notices/'musl.txt')
    for name in ('app_only.py','one_session.py','one_plan.py','cross_usb.py','cross_transport.py'):
        shutil.copyfile(HERE/name,dest/name)
    shutil.copyfile(HERE/'hs03_backup.py',dest/'hs03_backup.py')
    shutil.copyfile(HERE/'cross_runner.py',dest/'launcher.py')
    usb = pack_win.USB_DLL if win else pack_linux.USB
    files = {usb:sha((dest/usb).read_bytes())}
    specs = json.loads((RAM/'profiles.json').read_text())
    profiles = dest/'profiles'
    profiles.mkdir()
    def add(name, blob):
        (profiles/name).write_bytes(blob)
        files['profiles/'+name] = sha(blob)
    prelude = (RAM/'prelude.bin').read_bytes()
    check(sha(prelude)==PRELUDE_SHA,'异常启动文件')
    add('prelude.bin',prelude)
    check(len(specs)==4,'RAM 策略数量不符')
    model = 'model.exe' if win else 'model'
    for mode,target in TARGETS.items():
        name = 'HS03-'+target+'.bin'
        slot = (RAM/name).read_bytes()
        check(version(slot)==target,'主程序版本不匹配')
        add(name,slot)
        for clear in (True,False):
            key = mode+('-clear' if clear else '-keep')
            info = specs[key]
            image = (RAM/(key+'.ram')).read_bytes()
            check(info['mode']==mode and info['scope']==(CLEAR_SCOPE if clear else 'app-only')
                  and info['transport']=='single-ram-v3' and info['slot_sha256']==sha(slot)
                  and info['profile']==profile_id(slot,clear) and info['ram_sha256']==sha(image)
                  and len(info['cases'])==6 and all(c['result']=='passed' for c in info['cases']),
                  '预编译 RAM 策略不匹配')
            ref = KIT/'预编译/bin/profiles'/(key+'.host')
            check(ref.read_bytes().count(image)==1,'RAM 镜像与 Mac 版不一致')
            add(key+'.ram',image)
            exe = (CACHE/'model/out'/arch/key/model).read_bytes()
            check(exe.startswith(b'MZ' if win else b'\x7fELF'),'保护模型平台错误')
            add(key+'.'+model,exe)
    (dest/'release_pins.py').write_text('FILES = '+repr(files)+'\nPROFILES = '+repr(specs)+'\n')
    launchers(kit,arch)


def package(output, arch):
    title = 'HS03-USB-'+PLATFORMS[arch]+'-L5'
    archive = output/(title+'.zip')
    check(not archive.exists(),'请使用新的输出目录')
    with tempfile.TemporaryDirectory(dir=output) as temp:
        kit = Path(temp)/title
        assemble(kit,arch)
        partial = Path(temp)/archive.name
        with zipfile.ZipFile(partial,'x',compression=zipfile.ZIP_DEFLATED) as z:
            for f in sorted(kit.rglob('*')):
                check(not f.is_symlink() and not f.name.startswith('.'),'异常文件：'+f.name)
                if not f.is_file():
                    continue
                data = f.read_bytes()
                check(not any(p in data for p in (str(Path.home()).encode(),str(IPC.parent).encode())),
                      '本地路径泄露：'+f.name)
                f.chmod(0o755 if f.suffix in ('.sh','.cmd','.exe') or f.name=='python3' else 0o644)
                z.write(f,f.relative_to(kit.parent).as_posix())
        partial.replace(archive)
    digest = sha(archive.read_bytes())
    archive.with_suffix('.zip.sha256').write_text(f'{digest}  {archive.name}\n')
    print(archive.name,archive.stat().st_size,digest,flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--arch',choices=PLATFORMS)
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True,exist_ok=True)
    for arch in ([args.arch] if args.arch else PLATFORMS):
        package(args.output.resolve(),arch)
