import gzip
import json
import os
import subprocess as sp
import sys
import tempfile
import zlib
from pathlib import Path
from app_only import APP, END, BLOCK, CLEAR_SCOPE, TARGETS, sha, check, build_plan, version, profile_id
from images import HERE, IPC, PAIR, legacy_plan

sys.path.insert(0,str(IPC/'scripts'))
from test_usb_ram_entry import check_sram, check_ddr
from verify_rootfs import parse_cpio
from check_usb_marker import checked_files


def build(stage, dest, *, build_log=None):
    cmd=['docker','run','--rm','--network','none','--pull','never','--platform','linux/amd64',
         '--entrypoint','python3','-e','PYTHONDONTWRITEBYTECODE=1',
         '-e','PYTHONPATH=/input/scripts:/input/experiments/spi-boot']
    for src, dst in [(IPC,'/input'),(HERE,'/src'),(dest,'/out')]:
        cmd.extend(['--mount',f'type=bind,src={src},dst={dst}'+(',readonly' if dst!='/out' else '')])
    for src,dst in [('build-work','work'),('uboot-work','uboot'),('hs03-layout','spi')]:
        cmd.extend(['--mount',f'type=volume,src=vava-openipc-{src},dst=/{dst},readonly'])
    cmd+=['vava-openipc-verify:bookworm','-B','/src/docker_build.py',stage]
    if build_log is None:
        sp.run(cmd,check=True)
    else:
        with build_log.open('x') as stream:
            result=sp.run(cmd,stdout=stream,stderr=sp.STDOUT)
        check(result.returncode==0,'RAM 构建失败，详见 '+str(build_log))


def change(text, a,b):
    check(text.count(a)==1,'工具版本变化 '+a)
    return text.replace(a,b)


def prepare(dest, old, mode, candidate, *, prior=None):
    result = build_plan(old, mode, candidate, prior=prior)
    return _package(dest, old, mode, result, app_only=True)


def prepare_legacy(dest, old, mode, candidate=None):
    result = legacy_plan(old, mode, candidate)
    return _package(dest, old, mode, result, app_only=False)


def _package(dest, old, mode, result, *, app_only):
    new, order, source = result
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
    if app_only:
        check(all(APP <= pos < END and pos % BLOCK == 0 for pos in order), '主程序范围错误')
        check(old[:APP] == new[:APP] and old[END:] == new[END:], '保护区变化')
        header = '#define WRITABLE(a) ((a)>=0x080000u && (a)<0x480000u)\n'
    else:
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
    forbidden = 'off<0x80000 || off>=0x480000' if app_only else '!WRITABLE(off)'
    model=change(model,'off<0x230000 || (off>=0x500000 && off<0x600000) || off>=0x7b0000',forbidden)
    model=change(model,'replace_block(plan[1].offset)==-EINVAL','replace_block(start==0x80000?0x90000:0x80000)==-EINVAL')
    model=model.replace('0x230000','0x80000')
    model=change(model,' && last_addr==0x80000',' && (plan[ARRAY_SIZE(plan)-1].offset!=0x80000 || last_addr==0x80000)')
    model=change(model,'assert(populated<ARRAY_SIZE(plan));','if(populated<ARRAY_SIZE(plan))')
    # With just the final header block left, an interrupted erase/program
    # cannot preserve that block. Check the actual protected regions instead.
    if app_only:
        model=change(model,'assert(!memcmp(nor+0x80000,initial+0x80000,256));',
                     'assert(!memcmp(nor,initial,0x80000) && !memcmp(nor+0x480000,initial+0x480000,CAPACITY-0x480000));')
    (dest/'replace_block.inc').write_text(code[code.index('static int replace_block'):code.index('static ssize_t update_read')])
    (dest/'model.c').write_text(model)
    sp.run(['cc','-Wall','-Wextra','-Werror','model.c','-lz','-o','model'],cwd=dest,check=True)
    sp.run([dest/'model'],input=old+new,check=True)
    build('ram',dest)
    body,cases=verify_ram(dest,blocks,init)
    plan=dict(before=before,after=after,mode=mode,order=order,source=source,ram_sha256=sha(body),cases=cases)
    if app_only:
        plan.update(scope='app-only', start=APP, end_exclusive=END, slot_sha256=sha(new[APP:END]))
    (dest/'verified.json').write_text(json.dumps(plan,indent=2)+'\n')
    return plan,body


def verify_ram(dest,blocks,init):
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
    return body,cases


def prepare_single(work, mode, slot, *, clear_pairing=False, build_log=None, test_host=False):
    """Build before connecting. The only firmware in RAM is the approved app slot."""
    from one_guard import stage_guard
    check(version(slot)==TARGETS[mode], '单次线刷目标版本不符')
    profile=profile_id(slot,clear_pairing)
    init=change((HERE/'one_init.sh').read_text(),'@PROFILE@',profile)
    (work/'init').write_text(init)
    (work/'blocks').write_bytes(slot)
    stage_guard(work,slot,clear_pairing=clear_pairing)
    build('single-clear' if clear_pairing else 'single',work,build_log=build_log)
    body,cases=verify_ram(work,slot,init)
    info=dict(mode=mode,scope=CLEAR_SCOPE if clear_pairing else 'app-only',
              start=APP,end_exclusive=END,slot_sha256=sha(slot),
              ram_sha256=sha(body),cases=cases,transport='single-ram-v3',profile=profile)
    compile_host(work,info,body,profile=profile,test_host=test_host)
    return info


def compile_host(work,plan,body,*,profile=None,test_host=False):
    pre,_=checked_files()
    check(sha(body)==plan['ram_sha256'],'传输前镜像不符')
    with (work/'fixed_marker.h').open('x') as f:
        if profile is None:
            f.write(f'#define BEFORE "{plan["before"]}"\n#define AFTER "{plan["after"]}"\n')
        else:
            f.write(f'#define HS03_PROFILE "{profile}"\n')
            f.write(f'#define HS03_CLEAR_PAIRING {int(plan["scope"]==CLEAR_SCOPE)}\n')
        f.write(f'#define HS03_FILE_SIZE {len(body)}\n')
        for k,v in dict(HEARTBEAT=1,GENERIC=0,BACKUP=0,BEATS=3,CONSOLE=0,ROOT=0,PID1=0).items(): f.write(f'#define HS03_{k} {v}\n')
        tokens=[f'\\x{v:02x}' for v in range(256)]
        for k,v in [('prelude',pre),('marker',body)]:
            f.write(f'static const unsigned char {k}[]=\n')
            for i in range(0,len(v),512): f.write('"'+''.join(tokens[x] for x in v[i:i+512])+'"\n')
            f.write(';\n')
    prefix=Path(os.environ.get('LIBUSB_PREFIX','/opt/homebrew/opt/libusb'))
    host=IPC/'scripts/hs03_spi_host.c'
    if profile is not None:
        helpers,sep,_=host.read_text().partition('int main(int argc,char **argv) {')
        check(sep and 'static bool command(' in helpers,'USB 工具版本变化')
        (work/'spi_transport.h').write_text(helpers)
        host=HERE/'one_host.c'
    programs={'test':IPC/'tests/hs03_marker.c','host':host,'watch':IPC/'scripts/hiusbburn_watch.c'}
    if profile is not None:
        # Permit a fresh USB port on another Mac, but still require the full
        # initial port chain at ACK and again on Linux re-enumeration.
        source=programs['watch'].read_text()
        source=change(source,
            'first_bus!=2 || first_depth!=2 || first_ports[0]!=1 || first_ports[1]!=1',
            'first_depth<=0 || now-s->start>=1000')
        source=change(source,
            'printf("phase=stable_single observed_ms=%lld port=2-1.1\\n",(long long)(now-s->start));',
            'printf("phase=stable_single observed_ms=%lld port=%u-",(long long)(now-s->start),first_bus);\n'
            '    for(int i=0;i<first_depth;i++) printf("%s%u",i?".":"",first_ports[i]);\n'
            '    puts("");')
        programs['watch']=work/'watch.c'
        programs['watch'].write_text(source)
    if test_host:
        programs['test_host']=HERE/'test_one_host.c'
        programs['test_link']=HERE/'test_one_link.c'
    for name,path in programs.items():
        sp.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-O2','-I'+str(prefix/'include/libusb-1.0'),
                '-I'+str(work),'-I'+str(IPC/'scripts'),path,'-L'+str(prefix/'lib'),'-lusb-1.0','-Wl,-headerpad_max_install_names','-o',work/name],check=True)
    sp.run([work/'test'],stdout=sp.DEVNULL,check=True)
    if test_host:
        sp.run([work/'test_host'],cwd=work,check=True,stdout=sp.DEVNULL,timeout=45)
