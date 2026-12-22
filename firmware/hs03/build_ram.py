"""Developer only: retain the verified ARM files for non-Mac transports."""
import json
import os
from pathlib import Path
import sys

from app_only import CLEAR_SCOPE, TARGETS, check, sha, profile_id
from images import KIT
from test_one_session import run
from check_usb_marker import checked_files


def build(dest):
    os.umask(0o077)
    dest.mkdir(mode=0o700,parents=True)
    prelude, _ = checked_files()
    (dest/'prelude.bin').write_bytes(prelude)
    specs = {}
    def export(work, info, slot):
        clear = info['scope'] == CLEAR_SCOPE
        mode = info['mode']
        key = mode + ('-clear' if clear else '-keep')
        body = (work/'install.ram').read_bytes()
        check(sha(body)==info['ram_sha256'] and info['profile']==profile_id(slot,clear)
              and (work/'host').read_bytes().count(body)==1, '未绑定 RAM 镜像')
        (dest/(key+'.ram')).write_bytes(body)
        (dest/('HS03-'+TARGETS[mode]+'.bin')).write_bytes(slot)
        specs[key] = info
        ref = KIT/'预编译/bin/profiles'/(key+'.host')
        if ref.exists():
            print(key,'matches Mac payload:',ref.read_bytes().count(body)==1,flush=True)
    for clear in (True,False):
        run(True,clear_pairing=clear,export=export)
    (dest/'profiles.json').write_text(json.dumps(specs,indent=2,sort_keys=True)+'\n')


if __name__ == '__main__':
    build(Path(sys.argv[1]))
