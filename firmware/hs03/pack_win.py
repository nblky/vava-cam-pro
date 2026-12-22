"""Developer-only builder: stage a pinned, isolated x64 Windows runtime."""
from pathlib import Path
import argparse
import hashlib
import re
import subprocess as sp
import tarfile
import tempfile
import zipfile


from images import IPC

CACHE = IPC / '.hs03-cross/win'
PYTHON_VERSION = '3.13.17'
USB_VERSION = '1.0.30'
USB_DLL = 'libusb-1.0.dll'
USB_DLL_SHA256 = '7cbf37e76dae9c840c7e8dbf7348ee8897dcc86c8ba45e46ada60b89411569f7'
PY_URL = f'https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip'
USB_BASE = f'https://github.com/libusb/libusb/releases/download/v{USB_VERSION}/libusb-{USB_VERSION}'
USB_BIN = USB_BASE+'.7z'
USB_SRC = USB_BASE+'.tar.bz2'

# Release checksums: python.org/downloads/release/python-31317/ and
# api.github.com/repos/libusb/libusb/releases/tags/v1.0.30 (asset digest).
PINS = {
    PY_URL: '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38',
    USB_BIN: '7fb1dfec805b97983763d7d0ae244320da12add1003d4249c96cc4d586398c79',
    USB_SRC: 'fea36f34f9156400209595e300840767ab1a385ede1dc7ee893015aea9c6dbaf',
}
# Keep python313._pth unmodified: only python313.zip and the executable
# directory are on sys.path. No site, pip, user packages or registry paths.
EMBED = (
    'python.exe', 'python3.dll', 'python313.dll', 'python313.zip', 'python313._pth',
    'vcruntime140.dll', 'vcruntime140_1.dll', 'libffi-8.dll', 'LICENSE.txt',
    '_ctypes.pyd', '_bz2.pyd', '_lzma.pyd', '_queue.pyd', '_decimal.pyd',
    '_uuid.pyd', '_socket.pyd', 'select.pyd', 'unicodedata.pyd', 'pyexpat.pyd',
)


def checked(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('Windows runtime SHA256 mismatch: '+path.name)


def fetch(url):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE/Path(url).name
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=CACHE) as d:
            tmp = Path(d)/path.name
            sp.run(['curl', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                    '--retry', '2', '--max-time', '300', '-o', tmp, url], check=True)
            checked(tmp, PINS[url])
            tmp.replace(path)
    checked(path, PINS[url])
    return path


def verify_pe(path):
    # Verify ordinary PE imports for both the CPython subset and libusb. No
    # external VC runtime installation should be required on Windows 10/11.
    data = path.read_bytes()
    offset = int.from_bytes(data[0x3c:0x40], 'little')
    if data[:2] != b'MZ' or data[offset:offset+6] != b'PE\0\0\x64\x86':
        raise ValueError('Expected Windows x64 image: '+path.name)
    system = {'kernel32.dll', 'ws2_32.dll', 'bcrypt.dll', 'advapi32.dll', 'version.dll',
              'ole32.dll', 'oleaut32.dll', 'rpcrt4.dll', 'iphlpapi.dll'}
    deps = sp.check_output(['objdump', '-p', path], text=True)
    for dll in re.findall(r'DLL Name:\s*(\S+)', deps):
        name = dll.lower()
        if name not in system and not name.startswith('api-ms-win-') and not (path.parent/name).is_file():
            raise ValueError(f'Missing dependency {dll} of {path.name}')


def stage(dest: Path):
    """Put launcher.py next to python.exe and use python.exe -I -B -X utf8 launcher.py."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    sources = {url: fetch(url) for url in PINS}
    with zipfile.ZipFile(sources[PY_URL]) as bundle:
        for name in EMBED:
            with (dest/name).open('xb') as out:
                out.write(bundle.read(name))
    member = 'VS2022/MS64/dll/'+USB_DLL
    with (dest/USB_DLL).open('xb') as out:
        sp.run(['bsdtar', '-xOf', sources[USB_BIN], member], stdout=out, check=True)
    checked(dest/USB_DLL, USB_DLL_SHA256)
    for name in (*EMBED, USB_DLL):
        if name.endswith(('.exe', '.dll', '.pyd')):
            verify_pe(dest/name)
    notices = dest/'Licenses'
    notices.mkdir(exist_ok=True)
    with tarfile.open(sources[USB_SRC], 'r:bz2') as bundle:
        for name in ('COPYING', 'AUTHORS'):
            source = bundle.extractfile(f'libusb-{USB_VERSION}/'+name)
            (notices/f'libusb-{name}.txt').write_bytes(source.read())
    (notices/sources[USB_SRC].name).write_bytes(sources[USB_SRC].read_bytes())
    (notices/'Windows.txt').write_text(
        f'CPython {PYTHON_VERSION} Windows x64 embeddable distribution (subset).\n'
        'See ../LICENSE.txt for Python and bundled component notices.\n'
        f'libusb {USB_VERSION} (LGPL-2.1-or-later) is loaded dynamically.\n'
        f'Unmodified upstream DLL: {member} (SHA256 {USB_DLL_SHA256}).\n'
        'Original source is included in this directory.\n\n'
        + ''.join(f'{url}\nSHA256 {digest}\n' for url, digest in PINS.items()),
        encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    stage(parser.parse_args().dest)
