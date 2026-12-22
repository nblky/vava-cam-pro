#!/usr/bin/env python3
"""Rebuild independently. No connection to the camera and no release activation."""
import json
import os
from pathlib import Path
import tempfile
from custom import make_app
from images import PRIVATE, normalized_r19, factory, check, sha
from package_usb import compile_host, prepare_legacy
from verify_app import verify


def main():
    os.umask(0o077)
    out=Path(tempfile.mkdtemp(dir=PRIVATE,prefix='liteos-rebuild-'))
    print(out,flush=True)
    image=make_app(out/'app')
    (out/'app/emulation.json').write_text(json.dumps(verify(image),indent=2))
    stock, r19=factory(), normalized_r19()
    for label,src,mode,expected in [('stock',r19,'stock',stock),('custom',r19,'custom',image),('rollback',image,'stock',stock)]:
        plan,body=prepare_legacy(out/label,src,mode,image if mode=='custom' else None)
        check(plan['after']==sha(expected),'target mismatch')
        with tempfile.TemporaryDirectory() as work:compile_host(Path(work),plan,body)
    print('offline verified',sha(image))

if __name__=='__main__':main()
