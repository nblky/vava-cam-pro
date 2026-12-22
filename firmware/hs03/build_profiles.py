"""Build and exercise the four RAM/host pairs. No camera or USB access."""
import json
import os
from pathlib import Path
import shutil

from app_only import CLEAR_SCOPE, TARGETS, sha, check
from freeze_mac import USB_PREFIX, bundle_usb
from test_one_session import run


def build_profiles(stage: Path):
    stage.mkdir(mode=0o700)
    os.environ.update(MACOSX_DEPLOYMENT_TARGET='11.0', LIBUSB_PREFIX=str(USB_PREFIX))
    profiles = {}
    hosts = []

    def export(work, info, slot):
        mode = info['mode']
        name = mode + ('-clear' if info['scope'] == CLEAR_SCOPE else '-keep')
        body = (work/'install.ram').read_bytes()
        check(sha(body) == info['ram_sha256'] and (work/'host').read_bytes().count(body)==1,
              'USB 发送器没有包含唯一的已验证 RAM 镜像')
        # Whitelist only reusable files, never the simulation directory or live plans.
        for program in ('host', 'model'):
            shutil.copy(work/program, stage/(name+'.'+program))
        hosts.append(stage/(name+'.host'))
        if not (stage/'watch').exists():
            shutil.copy(work/'watch', stage/'watch')
        (stage/('HS03-'+TARGETS[mode]+'.bin')).write_bytes(slot)
        profiles[name] = info

    for clear in (True, False):
        run(True, clear_pairing=clear, export=export)
    bundle_usb([stage/'watch', *hosts])
    files = {p.name:sha(p.read_bytes()) for p in stage.iterdir()}
    (stage/'profiles.json').write_text(json.dumps(dict(files=files, profiles=profiles),
                                                    indent=2, sort_keys=True)+'\n')


if __name__ == '__main__':
    import sys
    os.umask(0o077)
    build_profiles(Path(sys.argv[1]).resolve())
