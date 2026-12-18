"""Install the two Mac launchers and a private copy of the reviewed sources."""
import os
from pathlib import Path
import shutil
from images import HERE, PROJECT


def install():
    os.umask(0o077)
    dest=PROJECT/'HS03原厂线刷'
    dest.mkdir(mode=0o700,exist_ok=True)
    src=dest/'src'
    src.mkdir(mode=0o700,exist_ok=True)
    for f in HERE.iterdir():
        if f.suffix in ('.py','.h','.c','.ld','.S','.html','.sh') or f.name=='init':
            shutil.copyfile(f,src/f.name)
    shutil.copyfile(HERE/'README.md',dest/'线刷说明.md')
    for mode,name in [('stock','1-回刷原厂固件'),('custom','2-刷入自制固件')]:
        path=dest/(name+'.command')
        path.write_text('''#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export HS03_PROJECT="$(cd .. && pwd)"
echo '请先等第一次 ready。第一次只读备份，第二次才会写入。'
exec "$HS03_PROJECT/openipc-vava/.venv-loader/bin/python" -B src/wired.py '''+mode+'\n')
        path.chmod(0o700)
    print(dest)

if __name__=='__main__':install()
