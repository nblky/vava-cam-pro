"""Exercise a moved copy of the release without any USB enumeration."""
from pathlib import Path
import os
import subprocess as sp
import sys
import tempfile
import time
import zipfile

from app_only import check


def validate(archive):
    with zipfile.ZipFile(archive) as z:
        check(z.testzip() is None, 'ZIP 校验失败')
        for name in z.namelist():
            check(not name.startswith('/') and '..' not in Path(name).parts
                  and 'private-backups' not in name and not name.endswith(('.log','.wire','.ram','.json'))
                  and 'hs03-nor-' not in name and 'reports/' not in name, '异常文件：'+name)
    with tempfile.TemporaryDirectory(prefix='HS03 离线验证 ') as tmp:
        dest = Path(tmp)
        sp.run(['/usr/bin/ditto','-x','-k',archive,dest],check=True)
        kit = dest/archive.stem
        exe = kit/'bin/hs03/hs03'
        scripts = list(kit.glob('*.command'))
        check(len(scripts)==2 and all(os.access(p, os.X_OK) for p in scripts),'缺少可执行入口')
        for script in scripts:
            sp.run(['/bin/bash','-n',script],check=True)
        env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_CTYPE':'UTF-8'}
        def offline():
            return sp.run([exe,'test'],cwd=dest,env=env,capture_output=True,text=True,timeout=120)
        start = time.monotonic()
        result=offline()
        check(result.returncode==0 and result.stdout.count(' OK')==4, result.stderr+result.stdout)
        print(result.stdout, '耗时 %.2fs'%(time.monotonic()-start),flush=True)
        host=kit/'bin/profiles/stock-clear.host'
        with host.open('r+b') as stream:
            stream.seek(10500)
            b=stream.read(1)
            stream.seek(10500)
            stream.write(bytes([b[0]^1]))
        broken=offline()
        check(broken.returncode!=0 and '文件校验不通过' in broken.stderr, '未拒绝损坏的 USB 发送器')
        print('移动解压、最小系统环境、4 个预编译目标、损坏拦截通过。')


if __name__=='__main__':
    validate(Path(sys.argv[1]).resolve())
