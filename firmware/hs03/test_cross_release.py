"""Extract each new ZIP and run it read-only, offline, without a USB device."""
from pathlib import Path
import argparse
import subprocess as sp
import tempfile
import zipfile

from app_only import check, sha
from release_cross import PLATFORMS, ENTRIES

ENV = {'win64':('linux/amd64','hs03-winetest:bookworm'),
       'x86_64':('linux/amd64','ubuntu:22.04'),
       'aarch64':('linux/arm64','debian:12-slim')}


def test(output, arch):
    title = 'HS03-USB-'+PLATFORMS[arch]+'-L5'
    archive = output/(title+'.zip')
    win = arch=='win64'
    ext = '.cmd' if win else '.sh'
    digest = sha(archive.read_bytes())
    check(archive.with_suffix('.zip.sha256').read_text()==digest+'  '+archive.name+'\n','摘要不匹配')
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        root = Path(tmp)
        kit = root/title
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            check(len({i.filename for i in entries})==len(entries),'重复文件')
            for i in entries:
                path = Path(i.filename)
                check(path.parts[0]==title and '..' not in path.parts and not path.is_absolute()
                      and not set(path.parts)&{'private-backups','reports','__pycache__'}
                      and not path.name.startswith('hs03-nor-'),'分发包目录异常')
                data = z.read(i)
                file = root/path
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(data)
                file.chmod((i.external_attr>>16)&0o777)
        for name,args in ENTRIES.items():
            script = (kit/(name+ext)).read_text()
            check('launcher.py" '+args+'\n' in script,'入口选项错误')
        platform,image = ENV[arch]
        mount = '/相机 工具'
        run = ['docker','run','--rm','--platform',platform,'--pull','never','--network','none',
               '--mount',f'type=bind,src={kit},dst={mount},readonly','-w',mount]
        if win:
            run += [image,'cmd.exe','/d','/c','hs03.cmd','test']
        else:
            run += ['--entrypoint',mount+'/0-离线自检.sh',image]
        def invoke():
            p = sp.run(run,stdout=sp.PIPE,stderr=sp.STDOUT,timeout=150)
            text = p.stdout.decode('utf-8','replace')
            print(arch,p.returncode,text[-900:],flush=True)
            return p.returncode,text
        rc,text = invoke()
        check(rc==0 and text.count('60 OK')==2 and text.count('59 OK')==2
              and '离线自检通过' in text,'离线自检异常')
        with (kit/'bin/profiles/stock-clear.ram').open('r+b') as f:
            f.seek(-1,2)
            value = f.read(1)[0]^1
            f.seek(-1,2)
            f.write(bytes([value]))
        rc,text = invoke()
        check(rc and '文件校验失败' in text and 'stock-clear.ram' in text,'损坏文件未按预期拦截')
        print('PASS',title,digest,flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--arch',choices=PLATFORMS)
    args = parser.parse_args()
    for arch in ([args.arch] if args.arch else PLATFORMS):
        test(args.output.resolve(),arch)
