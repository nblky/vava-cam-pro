import gzip
import json
import struct
import zlib
from images import APP, END, PAIR, HERE, decode, factory, sha, check
from package_usb import build
from inspect_deflate import inspect_gzip


def make_app(dest):
    orig=factory()
    app=bytearray(decode(orig))
    check(not any(orig[PAIR+8:PAIR+12]),'Unexpected 02.conf version')
    dest.mkdir(mode=0o700,exist_ok=True)
    (dest/'page.gz').write_bytes(gzip.compress((HERE/'index.html').read_bytes(),mtime=0))
    build('app',dest)
    changes=[]
    for section, offset, limit in [('pair',0x20990,0x20be4),('extension',0x4e7480,0x4e8000),('web',0x699040,0x69a000)]:
        data=(dest/f'{section}.bin').read_bytes()
        check(0<len(data)<=limit-offset and (section=='pair' or not any(app[offset:limit])),section)
        app[offset:offset+len(data)]=data
        changes.append([section,hex(offset),len(data)])
    syms={f[2]:int(f[0],16) for line in (dest/'liteos.nm').read_text().splitlines() if len(f:=line.split())==3}
    check(syms['endpoint']==0x404e7480 and struct.unpack_from('<II',app,0x20990)==(0xe51ff004,syms['portal']|1),'ARM/Thumb entry')
    for pos in (0x1e67c,0x26100):
        check(struct.unpack_from('<I',app,pos)[0]==0xeb000000+((0x46a92c-pos-8)//4),'IP call')
        struct.pack_into('<I',app,pos,0xfa000000+((0x4e7480-pos-8)//4))
        changes.append(['endpoint',hex(pos),4])
    # ARM calls into the former scan worker. BLX includes destination bit 1.
    for pos,expected,name,thumb in (
        (0x2a44c,(0xe5832034,0xe583203c,0xe5832028),'pairing_rf',False),
        (0x2ac28,(0xe30d1624,0xe3090580,0xe344104f),'before_sta',False),
        (0x23a60,(0xe5d03000,0xe3530000,0x1a000008),'pair_request',False),
        (0x22e6c,(0xeb002051,0xeaffffcc,0xe92d4830),'disconnect_if_active',False),
        (0x2a9d0,(0xeb0d5dbf,0xeb00037d,0xe1a04000),'static_ap_up',True),
    ):
        check(struct.unpack_from('<3I',app,pos)==expected,name+' site')
        target=syms[name]-0x40000000
        check(0x20998<=target<0x20be4 and target%(2 if thumb else 4)==0,name+' destination')
        delta=target-pos-8
        op=(0xfa000000 | ((delta&2)<<23)) if thumb else 0xeb000000
        struct.pack_into('<I',app,pos,op | ((delta>>2)&0xffffff))
        changes.append([name,hex(pos),4])
    # Suppress the stock connection traces containing credentials. Some
    # strings share their suffix with other log statements.
    for offset in (0x4fa714,0x4fbdc8,0x4fbcf8,0x4fb718,0x4fa978,0x4fc59c,0x4fe380,0x4fc00c,0x4fc0c8,0x4fbfc0,0x4fc100):
        stop=app.index(0,offset)
        check(b'%s' in app[offset:stop], 'log mismatch')
        app[offset:stop]=bytes(stop-offset)
        changes.append(['log',hex(offset),stop-offset])
    gz=zlib.compress(bytes(app),level=9,wbits=29)
    raw,info=inspect_gzip(gz,output_limit=len(app))
    check(raw==app and info['max_distance']<=8192,'DEFLATE window')
    wrapped=struct.pack('<II8s',len(gz),len(app),b'gziphead')+gz
    check(len(wrapped)<=END-APP,'4MiB application limit')
    image=orig[:APP]+wrapped.ljust(END-APP,b'\xff')+orig[END:]
    check(decode(image)==app,'embedded application')
    (dest/'application.gziphead').write_bytes(wrapped)
    (dest/'custom.bin').write_bytes(image)
    (dest/'application.json').write_text(json.dumps(dict(changes=changes,raw_sha256=sha(app),flash_sha256=sha(image),wrapped_bytes=len(wrapped),deflate=info),indent=2)+'\n')
    return image
