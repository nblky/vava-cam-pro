"""Build a clean standalone folder + ZIP from verified offline profiles."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from app_only import sha, check, TARGETS, CLEAR_SCOPE, version, profile_id
from freeze_mac import freeze, licenses, DYLIB
from images import HERE, IPC
from local_tools import launchers

TITLE = 'HS03-USB-Mac-arm64-L5'


def assemble(profiles, kit):
    # Only take an explicit set of reviewed payloads. Never zip the project.
    manifest = json.loads((profiles/'profiles.json').read_text())
    wanted = {'watch', DYLIB}
    for mode, target in TARGETS.items():
        name = f'HS03-{target}.bin'
        slot = (profiles/name).read_bytes()
        check(version(slot)==target, '未核准的主程序')
        wanted.add(name)
        for clear in (True, False):
            key = mode + ('-clear' if clear else '-keep')
            wanted.update([key+'.host', key+'.model'])
            info = manifest['profiles'][key]
            check(info['mode']==mode and info['profile']==profile_id(slot,clear)
                  and info['scope']==(CLEAR_SCOPE if clear else 'app-only')
                  and info['slot_sha256']==sha(slot) and len(info['cases'])==6
                  and all(c['result']=='passed' for c in info['cases']), '未通过 RAM 模拟')
    check(set(manifest['files'])==wanted and len(manifest['profiles'])==4, '打包目录有误')
    dest = kit/'bin/profiles'
    dest.mkdir(parents=True)
    for name in sorted(wanted):
        data = (profiles/name).read_bytes()
        check(sha(data)==manifest['files'][name], '预编译文件已变化：'+name)
        (dest/name).write_bytes(data)
    with tempfile.TemporaryDirectory(prefix='hs03-entry-') as tmp:
        entry = Path(tmp)/'launcher.py'
        entry.write_text('from portable import main\nmain('+repr(manifest)+')\n')
        program = freeze(entry, kit/'bin/hs03', paths=[HERE, IPC/'scripts'], onedir=True)
    launchers(kit)
    licenses(kit/'Licenses')
    shutil.copyfile(HERE/'portable.txt', kit/'使用说明.txt')
    return program


def package(profiles, output):
    os.umask(0o077)
    output.mkdir(parents=True, exist_ok=True)
    kit = output/TITLE
    archive = output/(TITLE+'.zip')
    check(not kit.exists() and not archive.exists(), '请使用新的输出目录')
    program = assemble(profiles,kit)
    for path in kit.rglob('*'):
        if path.is_symlink():
            check(path.resolve(strict=True).is_relative_to(kit.resolve()), '外部链接：'+path.name)
        elif path.is_file():
            data = path.read_bytes()
            check(not any(s in data for s in [str(Path.home()).encode(),str(IPC.parent).encode()]),
                  '发现本机路径：'+path.name)
    sp.run([program, 'test'], cwd=output, check=True, timeout=120,
           env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_CTYPE':'UTF-8'})
    sp.run(['/usr/bin/ditto','-c','-k','--norsrc','--keepParent',kit,archive],check=True)
    digest=sha(archive.read_bytes())
    (output/(archive.name+'.sha256')).write_text(f'{digest}  {archive.name}\n')
    print(f'{archive} {archive.stat().st_size} bytes SHA256 {digest}')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profiles', type=Path)
    parser.add_argument('output', type=Path)
    args=parser.parse_args()
    package(args.profiles.resolve(),args.output.resolve())
