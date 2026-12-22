"""Developer-only packaging for the Mac arm64 updater. Run --prepare once."""
from pathlib import Path
import argparse
import hashlib
import os
import shutil
import subprocess as sp
import tempfile


from images import IPC

ENV = IPC / '.venv-hs03-freeze'
PYTHON = ENV / 'bin/python'
USB_PREFIX = ENV / 'usb'
DYLIB = 'libusb-1.0.0.dylib'
LOCAL_ID = '@loader_path/' + DYLIB
USB_SRC = ENV / 'libusb-1.0.29'
ARCHIVE = ENV / (USB_SRC.name + '.tar.bz2')
URL = 'https://github.com/libusb/libusb/releases/download/v1.0.29/' + ARCHIVE.name
USB_SHA = '5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85'
PYI = '6.16.0'


def _check_archive():
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != USB_SHA:
        raise ValueError('libusb source digest mismatch')


def prepare():
    """Only this explicit build-machine setup step needs network access."""
    if not PYTHON.is_file():
        sp.run(['python3', '-m', 'venv', ENV], check=True)
    sp.run([PYTHON, '-I', '-m', 'pip', 'install', '--only-binary=:all:',
            'pyinstaller==' + PYI], check=True)
    if not ARCHIVE.is_file():
        sp.run(['curl', '-fLsS', '--max-time', '90', URL, '-o', ARCHIVE], check=True)
    _check_archive()
    if not USB_SRC.exists():
        sp.run(['tar', '-xjf', ARCHIVE], cwd=ENV, check=True)
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET='11.0')
    sp.run(['./configure', '--prefix=' + str(USB_PREFIX), '--disable-static',
            '--enable-shared', '--quiet', 'CFLAGS=-arch arm64 -O2',
            'LDFLAGS=-Wl,-headerpad_max_install_names'], cwd=USB_SRC, env=env, check=True)
    sp.run(['make', '-s', '-j4', 'install'], cwd=USB_SRC, env=env, check=True)


def _deps(path):
    output = sp.check_output(['otool', '-L', path], text=True)
    return [s.strip().partition(' (compatibility version')[0]
            for s in output.splitlines() if s.startswith('\t')]


def _verify(path):
    if sp.check_output(['lipo', '-archs', path], text=True).strip() != 'arm64':
        raise ValueError('Expected Mac arm64: ' + str(path))
    for dep in _deps(path):
        if dep != LOCAL_ID and not dep.startswith(('/usr/lib/', '/System/Library/')):
            raise ValueError(f'Non-portable library for {path}: {dep}')
    sp.run(['codesign', '--verify', '--strict', path], check=True)


def _sign(path):
    sp.run(['codesign', '--force', '--sign', '-', '--timestamp=none', path],
           check=True, stderr=sp.PIPE)
    _verify(path)


def bundle_usb(programs):
    """Relink staged Mac helpers to a replaceable, adjacent libusb dylib."""
    libraries = []
    for path in map(Path, programs):
        old, = [d for d in _deps(path) if Path(d).name == DYLIB]
        lib = path.parent / DYLIB
        if lib not in libraries:
            if lib.exists():
                raise FileExistsError(lib)
            shutil.copyfile(USB_PREFIX / 'lib' / DYLIB, lib)
            lib.chmod(0o755)
            sp.run(['install_name_tool', '-id', LOCAL_ID, lib], check=True)
            _sign(lib)
            libraries.append(lib)
        sp.run(['install_name_tool', '-change', old, LOCAL_ID, path], check=True)
        _sign(path)
    return libraries


def freeze(entry, output, *, paths=(), onedir=False):
    """Build one file or a directory of the same name. Return the executable."""
    entry, output = Path(entry).resolve(), Path(output).absolute()
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hs03-freeze-') as tmp:
        cmd = [PYTHON, '-I', '-m', 'PyInstaller', '--onedir' if onedir else '--onefile', '--noupx',
               '--target-arch', 'arm64', '--name', output.name,
               '--distpath', str(output.parent), '--log-level', 'WARN']
        for folder in paths:
            cmd.extend(['--paths', str(Path(folder).resolve())])
        # The offline updater uses CPython's built-in SHA-2 implementation.
        # No SSL/network, GUI or compiler support is needed in the bundle.
        for module in ('_ssl', '_hashlib', 'tkinter', 'unittest', 'pydoc', 'setuptools'):
            cmd.extend(['--exclude-module', module])
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        env['PYINSTALLER_CONFIG_DIR'] = tmp
        sp.run([*cmd, entry], cwd=tmp, env=env, check=True)
    program = output / output.name if onedir else output
    _verify(program)
    return program


def licenses(directory):
    """Include the exact libusb source, build flags and third-party notices."""
    _check_archive()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    py_license, version, pyi_license = sp.check_output([PYTHON, '-I', '-c',
        "from importlib.metadata import distribution; import sysconfig, platform; "
        "print(sysconfig.get_path('stdlib') + '/LICENSE.txt'); "
        "print(platform.python_version()); d = distribution('pyinstaller'); "
        "print(next(p.locate() for p in d.files if str(p).endswith('/licenses/COPYING.txt')))"],
        text=True).splitlines()
    for source, name in [(py_license, 'Python.txt'), (pyi_license, 'PyInstaller.txt'),
                         (USB_SRC / 'COPYING', 'libusb-LGPL.txt'),
                         (USB_SRC / 'AUTHORS', 'libusb-AUTHORS.txt'), (ARCHIVE, ARCHIVE.name)]:
        shutil.copyfile(source, directory / name)
    (directory / 'Mac.txt').write_text(
        f'Mac USB tools: CPython {version} (PSF), PyInstaller {PYI} (bootloader exception).\n'
        'The USB helpers dynamically link libusb 1.0.29 (LGPL-2.1-or-later).\n'
        f'Source included, unmodified: {URL}\nSHA256: {USB_SHA}\n'
        'Rebuild the library on macOS arm64 with Xcode command line tools:\n'
        '  export MACOSX_DEPLOYMENT_TARGET=11.0\n'
        '  ./configure --disable-static --enable-shared CFLAGS="-arch arm64 -O2" '
        'LDFLAGS="-Wl,-headerpad_max_install_names"\n'
        '  make\n'
        f'  install_name_tool -id {LOCAL_ID} libusb/.libs/{DYLIB}\n'
        f'  codesign -f -s - libusb/.libs/{DYLIB}\n'
        'The distributed library sits alongside the USB helpers.\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', required=True)
    parser.parse_args()
    prepare()
