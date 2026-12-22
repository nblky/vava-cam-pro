"""Validate two fixed HS03 NOR streams. Never print NOR contents."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

SIZE = 8 << 20
PAGE = 4096
PASS = 16 + SIZE + (SIZE//PAGE)*8
TOTAL = 2*PASS+8


def check(ok, why):
    if not ok:
        raise ValueError(why)


def decode(stream):
    copies=[]
    for turn in (1,2):
        pos=(turn-1)*PASS
        header=stream[pos:pos+16]
        check(len(header)==16, f'Pass {turn} missing header')
        tag,info,seq=struct.unpack('<8s4sI',header)
        check(tag!=b'HS03ERR!',f'NOR open/read failed, errno={seq}')
        check(tag==b'HS03NOR1' and seq==turn, 'Wrong NOR frame header')
        check(info[0] not in (0,255) and info[2]==0x17 and not (info[3]&3),
              f'Unexpected JEDEC={info[:3].hex()} SR1={info[3]:02x}')
        check(info==stream[8:12], 'JEDEC ID or status changed between passes')
        pos+=16
        image=bytearray()
        for off in range(0,SIZE,PAGE):
            frame=stream[pos:pos+8+PAGE]
            check(len(frame)==8+PAGE,f'Pass {turn} incomplete at {off:#x}')
            offset,crc=struct.unpack_from('<II',frame)
            check(offset==off and zlib.crc32(frame[8:])==crc, f'Pass {turn} offset/CRC error at {off:#x}')
            image.extend(frame[8:])
            pos+=8+PAGE
        copies.append(bytes(image))
    check(len(stream)==TOTAL and stream[-8:]==b'HS03DONE','Missing exact NOR trailer')
    check(copies[0]==copies[1],'Different NOR data on the two passes')
    return info,copies


def save_backup(path, root, report, dev, identity, log, *, pinned_board=False):
    info,copies=decode(path.read_bytes())
    if pinned_board:
        # Same 3856-byte HS03 register table, without a project directory.
        check(hashlib.sha256(copies[0][64:64+3856]).hexdigest() ==
              '2ec30020077a5f947852c1c7d7db0a6c351eeba0837572034e50f07f41f491cf',
              'Unexpected HS03 board table')
    else:
        board=(root/'reports/uboot-board/vava-hs03.reg').read_bytes()
        check(len(board)>3800 and copies[0][64:64+len(board)]==board, 'Unexpected HS03 board table')
    check(len({copies[0][i:i+PAGE] for i in range(0,SIZE,PAGE)})>128, 'Unexpected repeated pages')
    dest=root/'private-backups'/report.stem
    dest.mkdir(mode=0o700,parents=True)
    hashes=[]
    for i,data in enumerate(copies,1):
        out=dest/f'hs03-nor-{i}.bin'
        with os.fdopen(os.open(out,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        check(out.read_bytes()==data,'Backup file readback mismatch')
        hashes.append(hashlib.sha256(data).hexdigest())
    meta=dict(jedec=info[:3].hex(),sr1=hex(info[3]),bytes_per_copy=SIZE,sha256=hashes,
              session=dev,loader_sha256=identity,log=report.name,identical=True,board_table_match=True)
    (dest/'verified.json').write_text(json.dumps(meta,indent=2)+'\n')
    log(f'backup={dest} jedec={info[:3].hex()} sr1=0x{info[3]:02x} sha256={hashes[0]}')
    log('result=two_nor_reads_verified')


def test_arm_sender(cmd):
    info=bytes.fromhex('ef401700')
    data=hashlib.shake_256(b'hs03 simulated pages').digest(SIZE)
    def send(second):
        with tempfile.TemporaryFile() as src:
            src.write(info+data+info+second)
            src.seek(0)
            return subprocess.check_output(cmd,stdin=src,timeout=60)
    wire=send(data)
    check(decode(wire)==(info,[data,data]),'Two-pass simulation differs')
    for bad in (wire[:-1],wire[:200]+b'\x00\xff'+wire[202:],wire[:16]+wire[4120:],
                send(bytes(SIZE)),wire[:10]+b'\x18'+wire[11:]):
        try:
            decode(bad)
        except ValueError:
            continue
        raise ValueError('Accepted bad NOR stream')
    for wrong in (bytes.fromhex('ef401800'),bytes.fromhex('ef401702'),bytes.fromhex('ffffff00')):
        result=subprocess.run(cmd,input=wrong,capture_output=True,timeout=10)
        check(result.returncode and len(result.stdout)==16,'Expected early refusal')
    print('ARM NOR stream: two identical 8 MiB passes accepted, 8 invalid cases rejected')
