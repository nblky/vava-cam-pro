"""Offline container stage. Reuse the camera's verified RAM transport only."""
import gzip
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from package import dtb, handoff, run, sha, src, out, PREFIX
from package_usb_ram_entry import TRAIN, build_prefix
from build_integrated_image import make_cpio
from verify_rootfs import parse_cpio


def ram(*, single=False, clear_pairing=False):
    r19=Path('/input/reports/spi-r19-installed')
    z=Path('/spi/kernel/arch/arm/boot/zImage').read_bytes()
    assert sha(z)=='ffbfb12c4e34f67a163cd106fa6ac01d5528adf3980eaf1c431f48eda19677ab'
    assert Path('/spi/kernel/.config').read_bytes()==(r19/'kernel.config').read_bytes()
    assert Path('/spi/kernel/Module.symvers').read_bytes()==(r19/'Module.symvers').read_bytes()
    (out/'zImage').write_bytes(z)
    module=Path('/tmp/module'); module.mkdir()
    for f in ('plan.h','hs03_update.c'):
        shutil.copyfile(out/f,module/f)
    shutil.copyfile(src/'spi_io.h',module/'spi_io.h')
    shutil.copyfile('/spi/kernel/drivers/mfd/hs03_fmc.h',module/'hs03_fmc.h')
    (module/'Makefile').write_text('obj-m += hs03_update.o\n')
    subprocess.run(['make','-s','-C','/spi/kernel','M='+str(module),'ARCH=arm','CROSS_COMPILE='+PREFIX,'modules'],check=True)
    program='/src/one_program.c' if single else '/src/program.c'
    flags=[]
    if single:
        assert f'#define CLEAR_PAIRING {int(clear_pairing)}' in (module/'plan.h').read_text().splitlines()
        flags.append(f'-DCLEAR_PAIRING={int(clear_pairing)}')
    run(PREFIX+'gcc','-static','-Os','-s','-Wall','-Wextra','-Werror','-I',module,*flags,program,'-o','install')
    tree=parse_cpio(gzip.decompress((r19/'heartbeat.cpio.gz').read_bytes()))
    payload={'blocks':(out/'blocks').read_bytes(),'install':Path('install').read_bytes(),'hs03_update.ko':(module/'hs03_update.ko').read_bytes()}
    payload['payload.sha256']=''.join(sha(v)+'  /'+k+'\n' for k,v in payload.items()).encode()
    payload['init']=(out/'init').read_bytes()
    entries={d:dict(mode=stat.S_IFDIR|0o755) for d in ('.','dev','bin','lib','proc','sys')}
    entries['dev/console']=dict(mode=stat.S_IFCHR|0o600,rdev=(5,1))
    for name in ['bin/busybox','lib/libc.so']:
        payload[name]=tree['/'+name]['data']
        path=Path(name);path.parent.mkdir(exist_ok=True);path.write_bytes(payload[name]);path.chmod(0o755)
    Path('lib/ld-musl-arm.so.1').symlink_to('libc.so')
    run('qemu-arm','-L','.', 'bin/busybox','ash','-n',out/'init')
    for k,v in payload.items():
        entries[k]=dict(mode=stat.S_IFREG|(0o400 if k in ('blocks','hs03_update.ko','payload.sha256') else 0o755), data=v)
    for k in 'cat mount sleep stty insmod sha256sum sh'.split():
        assert '/bin/'+k in tree
        entries['bin/'+k]=dict(mode=stat.S_IFLNK|0o777,data=b'/bin/busybox')
    entries['lib/ld-musl-arm.so.1']=dict(mode=stat.S_IFLNK|0o777,data=b'libc.so')
    raw=make_cpio(entries)
    assert len(raw)<9*1024*1024
    rd=gzip.compress(raw,compresslevel=5,mtime=0)
    dt=dtb('boot.dtb',len(rd)); body,syms,layout=handoff(z,dt,rd)
    head,prefix,_=build_prefix(body)
    image=head.ljust(TRAIN,b'\0')+body
    assert len(image)<0xf00000
    (out/'install.ram').write_bytes(image)
    (out/'heartbeat.cpio.gz').write_bytes(rd)
    (out/'ram.json').write_text(json.dumps(dict(sha256=sha(image),bytes=len(image),probe='spi-boot',layout=layout,prefix_symbols=prefix,handoff_symbols=syms),indent=2))


if __name__=='__main__':
    os.chdir('/tmp')
    if sys.argv[1]=='ram': ram()
    elif sys.argv[1]=='single': ram(single=True)
    elif sys.argv[1]=='single-clear': ram(single=True,clear_pairing=True)
    elif sys.argv[1]=='app':
        subprocess.run(['/bin/bash','/src/link.sh',PREFIX],check=True)
    else: raise ValueError('stage')
