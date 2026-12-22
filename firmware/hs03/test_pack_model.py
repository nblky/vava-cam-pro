"""Run the packaged models inside isolated containers; all fixtures are synthetic."""
from pathlib import Path
import subprocess as sp
import sys

from app_only import APP, END, PAIR, BLOCK, EMPTY_PAIR, SIZE, changed_blocks, check, read_target
from images import KIT
from one_plan import guard_bytes
from pack_model import CACHE

ARCHES = {
    'win64':('linux/amd64','hs03-winetest:bookworm','model.exe'),
    'x86_64':('linux/amd64','vava-openipc-verify:bookworm','model'),
    'aarch64':('linux/arm64','debian:bookworm-slim','model'),
}


def test(arch, root=None):
    platform, image, file = ARCHES[arch]
    if root is None:
        root = CACHE/'out'/arch
    template = bytearray(b'\xff'*SIZE)
    # Includes LF, CR, EOF and NUL bytes. A Windows text stream would fail.
    template[:APP] = bytes(range(256))*(APP//256)
    template[PAIR:PAIR+84] = bytes(range(84))
    for mode, source in [('custom','stock'),('stock','custom')]:
        template[APP:END] = read_target(KIT/'主程序',source)
        old = bytes(template)
        for clear in (True,False):
            key = mode+('-clear' if clear else '-keep')
            target = bytearray(template)
            target[APP:END] = read_target(KIT/'主程序',mode)
            if clear:
                target[PAIR:PAIR+BLOCK] = EMPTY_PAIR
            new = bytes(target)
            order = changed_blocks(old,new,clear_pairing=clear)
            check(len(order)==59+int(clear), 'wrong fixture')
            command = ['docker','run','--rm','-i','--platform',platform,'--pull','never','--network','none',
                       '--mount',f'type=bind,src={root/key},dst=/payload,readonly','-w','/payload']
            if arch=='win64':
                command.extend([image,'./'+file])
            else:
                command.extend(['--entrypoint','/payload/'+file,image])
            data = sp.check_output(command, input=old+new, timeout=90)
            expected = guard_bytes(old,new,order,clear_pairing=clear)
            check(data==expected, f'{arch} {key}: invalid plan, {len(data)} bytes')
            print(arch,key, len(order),'blocks, match',len(data),'bytes',flush=True)


if __name__=='__main__':
    for name in sys.argv[1:] or ARCHES:
        test(name)
