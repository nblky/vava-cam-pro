import gzip
import json
import os
import subprocess as sp
import sys
import tempfile
import zlib
from pathlib import Path
from images import (HERE, IPC, PRIVATE, BLOCK, APP, PAIR, sha, check, build_plan)

sys.path.insert(0,str(IPC/'scripts'))
from test_usb_ram_entry import check_sram, check_ddr
from verify_rootfs import parse_cpio
from check_usb_marker import checked_files


def build(stage, dest):
    cmd=['docker','run','--rm','--network','none','--pull','never','--platform','linux/amd64',
         '--entrypoint','python3','-e','PYTHONDONTWRITEBYTECODE=1',
         '-e','PYTHONPATH=/input/scripts:/input/experiments/spi-boot']
    for src, dst in [(IPC,'/input'),(HERE,'/src'),(dest,'/out')]:
        cmd.extend(['--mount',f'type=bind,src={src},dst={dst}'+(',readonly' if dst!='/out' else '')])
    for src,dst in [('build-work','work'),('uboot-work','uboot'),('hs03-layout','spi')]:
        cmd.extend(['--mount',f'type=volume,src=vava-openipc-{src},dst=/{dst},readonly'])
    sp.run(cmd+['vava-openipc-verify:bookworm','-B','/src/docker_build.py',stage],check=True)


def change(text, a,b):
    check(text.count(a)==1,'工具版本变化 '+a)
    return text.replace(a,b)


def prepare(dest,old,mode,candidate=None):
    new, order, source = build_plan(old,mode,candidate)
    print(f'{source} → {mode}，变化 {len(order)} 块',flush=True)
    if not order: return None
    dest.mkdir(mode=0o700)
    mapped=lambda p:sha(p[0x230000:0x500000]+p[0x600000:0x7b0000])
    before,after=sha(old),sha(new)
    init=(HERE/'init').read_text().replace('@BEFORE@',before).replace('@AFTER@',after)
    init=init.replace('@MAP_BEFORE@',mapped(old)).replace('@MAP_AFTER@',mapped(new))
    (dest/'init').write_text(init)
    blocks=b''.join(new[p:p+BLOCK] for p in order)
    (dest/'blocks').write_bytes(blocks)
    permit_pair=' || (a)==0x520000u' if mode=='stock' and PAIR in order else ''
    header='#define WRITABLE(a) (((a)>=0x80000u && (a)<0x500000u) || ((a)>=0x600000u && (a)<0x7d0000u)'+permit_pair+')\n'
    header+='static const struct {unsigned offset,before,after;} plan[]={\n'
    for pos in order:
        header+='{%#x,%#x,%#x},\n'%(pos,zlib.crc32(old[pos:pos+BLOCK]),zlib.crc32(new[pos:pos+BLOCK]))
    (dest/'plan.h').write_text(header+'};\n')
    code=(IPC/'experiments/spi-boot/hs03_update.c').read_text()
    code=change(code,'!( (off>=0x230000 && off<0x500000) || (off>=0x600000 && off<0x7b0000))','!WRITABLE(off)')
    code=code.replace('SquashFS superblock','application header')
    (dest/'hs03_update.c').write_text(code)
    model=(IPC/'tests/hs03_spi_model.c').read_text()
    model=change(model,'(((a)>=0x230000 && (a)<0x500000) || ((a)>=0x600000 && (a)<0x7b0000))','WRITABLE(a)')
    model=change(model,'off<0x230000 || (off>=0x500000 && off<0x600000) || off>=0x7b0000','!WRITABLE(off)')
    model=change(model,'replace_block(plan[1].offset)==-EINVAL','replace_block(start==0x80000?0x90000:0x80000)==-EINVAL')
    model=model.replace('0x230000','0x80000')
    model=change(model,' && last_addr==0x80000',' && (plan[ARRAY_SIZE(plan)-1].offset!=0x80000 || last_addr==0x80000)')
    model=change(model,'assert(populated<ARRAY_SIZE(plan));','if(populated<ARRAY_SIZE(plan))')
    (dest/'replace_block.inc').write_text(code[code.index('static int replace_block'):code.index('static ssize_t update_read')])
    (dest/'model.c').write_text(model)
    sp.run(['cc','-Wall','-Wextra','-Werror','model.c','-lz','-o','model'],cwd=dest,check=True)
    sp.run([dest/'model'],input=old+new,check=True)
    build('ram',dest)
    record=json.loads((dest/'ram.json').read_text())
    body=(dest/'install.ram').read_bytes(); rd=(dest/'heartbeat.cpio.gz').read_bytes()
    check(sha(body)==record['sha256'] and body.endswith(rd) and body.count((dest/'zImage').read_bytes())==1,'RAM 封装校验')
    tree=parse_cpio(gzip.decompress(rd))
    check(tree['/blocks']['data']==blocks and tree['/init']['data']==init.encode(),'RAM 内容校验')
    check({k for k in tree if k.endswith('.ko')}=={'/hs03_update.ko'},'RAM 模块检查')
    for name in ('/blocks','/install','/hs03_update.ko'):
        check((sha(tree[name]['data'])+'  '+name+'\n').encode() in tree['/payload.sha256']['data'],'载荷摘要错误')
    cases=[check_sram(body,record['prefix_symbols'],'accept_sram')]
    for case,opts in [('accept_ddr',{}),('reject_usb_reset_timeout',dict(usb='stuck')),('reject_usb_running',dict(usb='running')),('reject_kernel',dict(flip=0x11000)),('reject_initrd',dict(flip=len(body)-1))]:
        cases.append(check_ddr(body,record,dest,case,**opts))
    plan=dict(before=before,after=after,mode=mode,order=order,source=source,ram_sha256=sha(body),cases=cases)
    (dest/'verified.json').write_text(json.dumps(plan,indent=2)+'\n')
    return plan,body


def compile_host(work,plan,body):
    pre,_=checked_files()
    check(sha(body)==plan['ram_sha256'],'传输前镜像不符')
    with (work/'fixed_marker.h').open('x') as f:
        f.write(f'#define BEFORE "{plan["before"]}"\n#define AFTER "{plan["after"]}"\n#define HS03_FILE_SIZE {len(body)}\n')
        for k,v in dict(HEARTBEAT=1,GENERIC=0,BACKUP=0,BEATS=3,CONSOLE=0,ROOT=0,PID1=0).items(): f.write(f'#define HS03_{k} {v}\n')
        tokens=[f'\\x{v:02x}' for v in range(256)]
        for k,v in [('prelude',pre),('marker',body)]:
            f.write(f'static const unsigned char {k}[]=\n')
            for i in range(0,len(v),512): f.write('"'+''.join(tokens[x] for x in v[i:i+512])+'"\n')
            f.write(';\n')
    prefix=Path('/opt/homebrew/opt/libusb')
    for name,path in [('test','tests/hs03_marker.c'),('host','scripts/hs03_spi_host.c'),('watch','scripts/hiusbburn_watch.c')]:
        sp.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-O2','-I'+str(prefix/'include/libusb-1.0'),'-I'+str(work),IPC/path,'-L'+str(prefix/'lib'),'-lusb-1.0','-o',work/name],check=True)
    sp.run([work/'test'],stdout=sp.DEVNULL,check=True)
