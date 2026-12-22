"""Install the two Mac launchers and a private copy of the reviewed sources."""
import os
from pathlib import Path
import shutil
from app_only import TARGETS, check, extract, read_target, sha
from images import HERE, KIT, PRIVATE, factory


def install():
    os.umask(0o077)
    dest=KIT
    dest.mkdir(mode=0o700,exist_ok=True)
    # Install only the two known program partitions. The original SPI dumps
    # and all camera-specific data stay in the private backup directory.
    slots = dest/'主程序'
    slots.mkdir(mode=0o700, exist_ok=True)
    digests = []
    for mode, data in [('stock', factory()),
                       ('custom', (PRIVATE/'hs03-liteos-L5/app/custom.bin').read_bytes())]:
        name, slot = extract(data)
        check(name == TARGETS[mode], '归档版本错误')
        path = slots/f'HS03-{name}.bin'
        if not path.exists():
            with path.open('xb') as stream:
                stream.write(slot)
        check(read_target(slots, mode) == slot, '本地文件写入校验失败')
        digests.append(f'{sha(slot)}  {path.name}\n')
    (slots/'SHA256SUMS').write_text(''.join(digests))
    src=dest/'src'
    src.mkdir(mode=0o700,exist_ok=True)
    if not HERE.samefile(src):
        for f in HERE.iterdir():
            if f.suffix in ('.py','.h','.c','.ld','.S','.html','.sh') or f.name in ('init','cross.txt','portable.txt'):
                shutil.copyfile(f,src/f.name)
    readme, manual = HERE/'README.md', dest/'线刷说明.md'
    if readme.is_file():
        if not manual.exists() or not readme.samefile(manual):
            shutil.copyfile(readme,manual)
    else:
        check(manual.is_file(), '未找到源 README.md 或已安装的线刷说明.md')
    launchers(dest,'预编译/')
    print(dest)

def launchers(dest, prefix=''):
    for mode,name in [('stock','1-回刷原厂固件'),('custom','2-刷入自制固件')]:
        path=dest/(name+'.command')
        path.write_text('''#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
if [[ "$(uname -m)" != arm64 && "$(sysctl -in hw.optional.arm64)" != 1 ]]; then
  echo '这个工具包需要 Apple 芯片 Mac。'
  exit 1
fi
echo '目标：@TARGET@，仅限原厂布局 8 MiB VA-HS03。'
echo '本次会清除相机保存的 Wi-Fi 名称、密码及基站绑定，包括 L5 服务器地址。'
echo '保留机身身份、校准和其他设置。准备期间请先不要上电。'
echo '看到 ready 和短接提示后，短接 ID 与 GND 上电一次。收到 ACK 立即松开短接。'
echo '保持 USB 连接和供电。等到“写入和两轮整片回读通过”或“内容相同”后，断电再正常上电。'
exec "./@PREFIX@bin/hs03/hs03" '''.replace('@PREFIX@',prefix).replace('@TARGET@',TARGETS[mode])+mode+' --clear-pairing\n')
        path.chmod(0o700)

if __name__=='__main__':install()
