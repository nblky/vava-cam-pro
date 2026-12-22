"""Cross-build the exact one_guard NOR simulator. Never opens a hardware device."""
from pathlib import Path
import os
import subprocess as sp
import sys
import tempfile

from app_only import check, read_target, sha
from one_guard import stage_guard
from images import KIT, IPC

CACHE = IPC / '.hs03-cross/model'
ZIG = CACHE / 'tool/ziglang/zig'
ZLIB = CACHE / 'zlib'
TARGETS = {'x86_64':'x86_64-linux-musl', 'aarch64':'aarch64-linux-musl', 'win64':'x86_64-windows-gnu'}
ZLIB_FILES = {
    'LICENSE':'845efc77857d485d91fb3e0b884aaa929368c717ae8186b66fe1ed2495753243',
    'crc32.c':'8fd16f0a7714d51c89c2eb37eb98ec15e8a4dc57ba343e7b7398b19144039fda',
    'crc32.h':'9a2223575183ac2ee8a247f20bf3ac066e8bd0140369556bdbdffc777435749e',
    'gzguts.h':'716fa648aca1bb06c219d7b97ad4846d8479206143bc39557bfd8283f5783e04',
    'zconf.h':'44e543ff4514c7a9a01d648019c2c9a81d1105cbfa3c77f1faf6cd86eafa8abd',
    'zlib.h':'8a5579af72ea4f427ff00a4150f0ccb3fc5c1e4379f726e101133b1ab9fc600c',
    'zutil.h':'dddb2dc7a1dc339ecf2c8e089b366f08bb731c0839c7110240d17ce731bb4fea',
}


def prepare():
    CACHE.mkdir(parents=True, exist_ok=True)
    if not ZIG.is_file():
        sp.run([sys.executable, '-m', 'pip', 'install', '--target', CACHE/'tool',
                '--only-binary=:all:', '--no-deps', 'ziglang==0.13.0'], check=True)
    check(sp.check_output([ZIG,'version']).strip()==b'0.13.0', 'unexpected cross compiler')
    if not ZLIB.exists():
        ZLIB.mkdir()
        sp.run(['docker','run','--rm','--network','none','--pull','never','--platform','linux/amd64',
                '--mount','type=volume,src=vava-openipc-build-work,dst=/work,readonly',
                '--mount',f'type=bind,src={ZLIB},dst=/out',
                '--workdir','/work/output/vava/build/libzlib-1.3.1',
                '--entrypoint','cp','vava-openipc-verify:bookworm',*ZLIB_FILES,'/out'],check=True)
    for name, digest in ZLIB_FILES.items():
        check(sha((ZLIB/name).read_bytes())==digest, 'zlib source changed: '+name)


def build(dest: Path, arch: str, slot: bytes, clear_pairing: bool):
    prepare()
    target = TARGETS[arch]
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    filename = 'model.exe' if arch=='win64' else 'model'
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(CACHE/'zigcache'),
               ZIG_LOCAL_CACHE_DIR=str(CACHE/'ziglocal'))
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        work = Path(tmp)
        stage_guard(work, slot, clear_pairing=clear_pairing)
        source = (work/'model.c').read_text()
        check(source.count('int main(void)\n{')==1, 'model entry changed')
        if arch=='win64':
            source = '''#include <fcntl.h>
#include <io.h>
#include <errno.h>
#ifndef ESTALE
#define ESTALE 116
#endif
''' + source.replace('int main(void)\n{','''int main(void)
{
    if (_setmode(_fileno(stdin), _O_BINARY) < 0 ||
        _setmode(_fileno(stdout), _O_BINARY) < 0) return 2;''')
        (work/'portable.c').write_text('#ifdef NDEBUG\n#error Assertions are mandatory\n#endif\n'+source)
        sp.run([ZIG, 'cc','-target',target,'-O2','-UNDEBUG','-s','-static','-std=c11',
                '-I', ZLIB, 'portable.c', ZLIB/'crc32.c','-o',filename],
               env=env,cwd=work,check=True)
        image = (work/filename).read_bytes()
        check(image.startswith(b'MZ' if arch=='win64' else b'\x7fELF') and
              str(IPC).encode() not in image, 'cross binary format or path leak')
        out = dest/filename
        out.write_bytes(image)
        out.chmod(0o755)
        return out


if __name__ == '__main__':
    for platform in sys.argv[1:] or TARGETS:
        for mode in ('custom','stock'):
            slot = read_target(KIT/'主程序', mode)
            for clear in (True,False):
                key = mode+('-clear' if clear else '-keep')
                binary = build(CACHE/'out'/platform/key, platform, slot, clear)
                print(platform, key, binary.stat().st_size, flush=True)
