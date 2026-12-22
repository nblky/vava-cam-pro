"""Linux x86_64/ARM64 portable CPython + libusb. No USB access.

Run --prepare once on the Apple Silicon build host. stage() is offline and
accepts only the exact interpreter archives and USB builds tested here.
"""
from pathlib import Path
import argparse
import hashlib
import os
import shutil
import subprocess as sp
import tarfile
import tempfile
import zipfile

from images import IPC

CACHE = IPC / '.hs03-cross/linux'
USB_SRC = IPC / '.venv-hs03-freeze/libusb-1.0.29.tar.bz2'
USB = 'libusb-1.0.so.0'
USB_SHA = '5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85'
PBS = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/'
PBS_SRC = 'https://codeload.github.com/astral-sh/python-build-standalone/tar.gz/refs/tags/20261215'
PBS_SHA = '05b0f102c23732e11ebeab2a65e5e16c378cd786eaf59c4337772ec15f023fb0'
PY_SHA = {
    'aarch64': '6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d',
    'x86_64': 'ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7',
}
SO_SHA = {
    'aarch64': 'c48f33db924cdff64269740381b8f3754ef5d48944f546d1d7eceba186bf78d3',
    'x86_64': 'f62469802a4ac0a60db7f2da8f5f13517ea1a08fa7bfd0247bd29bb1df550bcd',
}
ZIG_URL = ('https://files.pythonhosted.org/packages/e6/14/3587387c715175ed5bb103c94c0df554f'
           'abac5bc97de153e9eec2fa905aa/ziglang-0.13.0-py3-none-macosx_12_0_arm64.whl')
ZIG_SHA = '5408ad3a6cb342fb4e4e2351a3725adfcae82eaadebe85fdbbdad9c0ac8b1e24'
UNITS = 'core descriptor hotplug io strerror sync os/events_posix os/threads_posix os/linux_netlink os/linux_usbfs'


def checked(file, digest):
    if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        raise ValueError('Unexpected SHA256: '+str(file))
    return file


def py_url(arch):
    return PBS+f'cpython-3.13.18%2B20261215-{arch}-unknown-linux-gnu-install_only_stripped.tar.gz'


def _python(dest, arch):
    archive = checked(CACHE / f'python-{arch}.tar.gz', PY_SHA[arch])
    binary = dest/'bin/python3'
    binary.parent.mkdir(exist_ok=True)
    ext = dest/'lib/python3.13/lib-dynload'
    ext.mkdir(parents=True, exist_ok=True)
    # The uncompressed ZIP can be read before codecs and zlib are imported.
    # lib-dynload must stay on disk. No symlinks required in the distribution.
    omit = {'site-packages', 'ensurepip', 'test', 'tkinter', 'idlelib', 'turtledemo',
            'venv', 'unittest', 'lib2to3', 'ctypes/test', 'config-3.13'}
    omit_so = {'_tkinter', 'readline', '_curses', '_curses_panel', '_xxtestfuzz',
               'xxsubtype', '_sqlite3', '_dbm', 'pyexpat', '_elementtree', '_uuid'}
    with tarfile.open(archive) as src, zipfile.ZipFile(dest/'lib/python313.zip','x') as stdlib:
        for item in src:
            if not item.isfile():
                continue
            if item.name == 'python/bin/python3.13':
                binary.write_bytes(src.extractfile(item).read())
                binary.chmod(0o755)
                continue
            if not item.name.startswith('python/lib/python3.13/'):
                continue
            name = item.name.removeprefix('python/lib/python3.13/')
            if name.split('/')[0] in omit or name.startswith('_sysconfigdata_'):
                continue
            if name.startswith('lib-dynload/') and name.endswith('.so'):
                leaf = Path(name).name
                if leaf.split('.')[0] not in omit_so:
                    (ext/leaf).write_bytes(src.extractfile(item).read())
            elif name.endswith('.py'):
                stdlib.writestr(zipfile.ZipInfo(name), src.extractfile(item).read())
            elif name == 'LICENSE.txt':
                (dest/'licenses/CPython.txt').write_bytes(src.extractfile(item).read())
    if not binary.is_file() or not (dest/'licenses/CPython.txt').is_file():
        raise ValueError('Incomplete CPython runtime')


def stage(dest: Path, arch: str):
    if arch not in PY_SHA:
        raise ValueError('Unsupported Linux architecture')
    dest = Path(dest)
    notices = dest/'licenses'
    notices.mkdir(parents=True, exist_ok=True)
    _python(dest,arch)
    shutil.copyfile(checked(CACHE/f'usb-{arch}'/USB, SO_SHA[arch]), dest/USB)
    with tarfile.open(checked(CACHE/'pbs-src.tar.gz', PBS_SHA)) as src:
        for item in src:
            if item.isfile() and item.name.startswith('python-build-standalone-20261215/LICENSE'):
                (notices/('PBS-'+Path(item.name).name)).write_bytes(src.extractfile(item).read())
    shutil.copyfile(checked(USB_SRC,USB_SHA),notices/USB_SRC.name)
    with tarfile.open(USB_SRC) as src:
        for name in ('COPYING','AUTHORS'):
            (notices/('libusb-'+name+'.txt')).write_bytes(src.extractfile('libusb-1.0.29/'+name).read())
    (notices/'Linux.txt').write_text(
        f'CPython 3.13.18, Linux {arch}, packaged subset of Astral python-build-standalone.\n'
        f'{py_url(arch)}\nSHA256: {PY_SHA[arch]}\nLicense texts from {PBS_SRC}.\n'
        f'libusb 1.0.29, LGPL 2.1 or later. Unmodified source archive included.\n'
        f'SHA256: {USB_SHA}\nDynamically loaded as {USB} alongside this runtime.\n'
        'Rebuild on Linux from extracted source with ./configure --disable-udev --disable-static '
        '--enable-shared and make, then copy libusb/.libs/libusb-1.0.so.0 into this directory.\n'
        f'Cross-build: Zig 0.13.0 cc -target {arch}-linux-gnu.2.17 -fPIC -fvisibility=hidden '
        f'-O2 -s -shared -Wl,-soname,{USB} -I. -Ilibusb -pthread '
        + ' '.join('libusb/'+unit+'.c' for unit in UNITS.split()) + f' -o {USB}\n',
        encoding='utf-8')

def _download(path, url, digest):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as bucket:
            tmp = Path(bucket)/'download'
            sp.run(['curl','-fsSL','--max-time','180','--retry','2',url,'-o',tmp],check=True)
            checked(tmp,digest).replace(path)
    return checked(path,digest)


def _compile(arch, zig, src, out):
    out.mkdir(parents=True,exist_ok=True)
    target = arch+'-linux-gnu.2.17'
    env = dict(os.environ,CC=f'{zig} cc -target {target}',ZIG_GLOBAL_CACHE_DIR=str(CACHE/'zig-cache'),
               ZIG_LOCAL_CACHE_DIR=str(out/'zig-cache'),CFLAGS='-O2 -g0',LDFLAGS='-s')
    # Use the release's unmodified configure probes. Apple's libtool cannot
    # create ELF shared objects; use the target linker through Zig directly.
    with (out/'build.log').open('w') as stream:
        sp.run([src/'configure','--host='+arch+'-linux-gnu','--disable-udev','--enable-shared',
                '--disable-static','--quiet'],cwd=out,env=env,check=True,stdout=stream,stderr=sp.STDOUT)
        sp.run([zig,'cc','-target',target,'-fPIC','-fvisibility=hidden','-O2','-s','-shared',
                '-Wl,-soname,'+USB,'-I.','-I',src/'libusb','-pthread',
                *[src/'libusb'/(s+'.c') for s in UNITS.split()],'-o',USB],
               cwd=out,env=env,check=True,stdout=stream,stderr=sp.STDOUT)
    checked(out/USB, SO_SHA[arch])


def prepare():
    CACHE.mkdir(parents=True, exist_ok=True)
    for arch, digest in PY_SHA.items():
        _download(CACHE/f'python-{arch}.tar.gz',py_url(arch),digest)
    _download(CACHE/'pbs-src.tar.gz',PBS_SRC,PBS_SHA)
    _download(USB_SRC,'https://github.com/libusb/libusb/releases/download/v1.0.29/'+USB_SRC.name,USB_SHA)
    wheel = _download(CACHE/'zig.whl',ZIG_URL,ZIG_SHA)
    with tempfile.TemporaryDirectory(prefix='hs03-linux-') as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(wheel) as z:
            z.extractall(root)
        zig = root/'ziglang/zig'
        zig.chmod(0o700)
        with tarfile.open(USB_SRC) as archive:
            archive.extractall(root,filter='data')
        for arch in PY_SHA:
            out = root/arch
            _compile(arch,zig,root/'libusb-1.0.29',out)
            cache = CACHE/f'usb-{arch}'
            cache.mkdir(exist_ok=True)
            if (cache/USB).is_file() and (cache/USB).read_bytes()==(out/USB).read_bytes():
                continue
            shutil.copyfile(out/USB,cache/USB)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare',action='store_true',required=True)
    parser.parse_args()
    prepare()
