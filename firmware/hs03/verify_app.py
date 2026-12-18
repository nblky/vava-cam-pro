"""Run the actual unpacked ARM/Thumb task with modeled LiteOS and radio I/O."""
import gzip
from ipaddress import IPv4Address
from pathlib import Path
import struct
import sys
import zlib
from images import HERE, PROJECT, PAIR, check, decode, factory, sha
sys.path.insert(0,str(PROJECT/'固件分析/tools'))
from verify_hs03_agent_address import arm,A,HALT,UC_HOOK_CODE,PATHS,endpoint,STOCK
from verify_hs03_ota_setup import invoke,ap_callback,word,u32,setup_config,PAIR as FILE,pair_flow


def frame(cmd,slot):
    b=struct.pack('<III',cmd,0,slot).ljust(120,b'\0')
    return word(0xeb000001)+word(zlib.crc32(b))+b


def ap_profile(app, key=b'12345678'):
    # Follow the actual worker through the vendor command and start routine.
    # Stop at thread creation and execute its BSS configuration separately.
    u=arm(app)
    u.reg_write(A.UC_ARM_REG_FPEXC,0x40000000)
    u.reg_write(A.UC_ARM_REG_C1_C0_2,0xf00000)
    u.mem_write(0x4069c238,word(0))
    base=0x40c10000
    def string(p):return bytes(u.mem_read(p,128)).split(b'\0')[0]
    def hook(pc,ret,a,b,c,d):
        if pc in (0x4002b7f4,0x403e9660,0x4032849c,0x40460684,0x40419010,0x40329068): ret()
        elif pc==0x40401f84:ret(base)
        elif pc==0x40476108:ret(base+0x2000)
        elif pc==0x404604cc:
            check([u32(u,x) for x in (b,c,d)]==[0x012ba8c0,0xffffff,0x012ba8c0],'AP IPv4');ret()
        elif pc==0x404016ec:ret(int(string(a)))
        elif pc in (0x40414978,0x40329180):ret(len(string(a)))
        elif pc in (0x4032902c,0x403290e0,0x40414260):u.mem_write(a,bytes(u.mem_read(b,c)));ret(a)
        elif pc==0x404145a4:u.mem_write(a,bytes([b])*c);ret(a)
        elif pc==0x403290a4:ret(a)  # immutable duplicate of passphrase
        elif pc==0x40329130:ret(0)  # no optional HT flags
    check(invoke(u,0x40020990,hook,end=0x403eab84)==0x403eab84,'hostapd start')
    conf=base+0x3000; bss=base+0x4000
    u.mem_write(conf,word(conf+0x200));u.mem_write(conf+0x200,word(bss))
    u.mem_write(conf+8,word(1));u.mem_write(bss+0x8c,word(base+0x5000))
    u.reg_write(A.UC_ARM_REG_R5,conf)
    check(invoke(u,0x40315d84,hook,end=0x40315f60)==0x40315f60,'BSS setup')
    check(string(bss+0xc8)==b'HS03-Setup' and string(u32(u,bss+0x108))==key,'AP SSID/passphrase')
    return [u32(u,bss+x) for x in (0x1a4,0x1a8,0x1c8,0x1b4)]


def scenario(app,case):
    u=arm(app)
    u.reg_write(A.UC_ARM_REG_FPEXC,0x40000000)
    u.reg_write(A.UC_ARM_REG_C1_C0_2,0xf00000)
    memory=0x40c10000
    ssid='测试+cam'; password='A+B&=0123'; host='192.168.118.150'
    previous=bytes(76)+word(1)+word(1)
    old=word(zlib.crc32(previous[4:]))+previous[4:]
    u.mem_write(0x40824040,old)
    u.mem_write(0x4069c238,word(0))  # 0x40022e00, before creating the thread
    u.mem_write(0x40812748,word(1));u.mem_write(0x407d28d4,word(1))
    u.mem_write(0x407d28b0,b'CAM-SIM\0');u.mem_write(0x4083a3f8,word(0xfffffff0))
    pm=[]; enabled=case!='no_phone'
    u.mem_write(0x40812b24,word(enabled))
    calls=[]; slots={FILE:old}; config=setup_config(u,slots,calls)
    body=b'ssid=%E6%B5%8B%E8%AF%95%2Bcam&key=A%2BB%26%3D0123&agent=192.168.118.150'
    get=b'GET / HTTP/1.1\r\nHost: 192.168.43.1\r\n\r\n'
    post=b'POST /join HTTP/1.1\r\nHost: 192.168.43.1\r\nOrigin: http://192.168.43.1\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body
    if case=='origin':post=post.replace(b'http://192.168.43.1',b'http://example.invalid')
    if case=='bad_length':post=post.replace(b'Content-Length: ',b'Content-Length: 1000')
    if case=='short_body':post=post[:-4]
    if case=='bad_ip':post=post.replace(b'192.168.118.150',b'203.000.113.150')
    rx={257:get,258:post,259:frame(401,2),260:frame(2,0)}
    if case=='agent_reject':rx[260]=frame(2,0)[:12]+word(1)+bytes(112)
    if case=='bad_crc':rx[259]=rx[259][:-1]+b'\x01'
    tx={i:b'' for i in rx};opened=[];result=[];heap=[];joined=[];accepts=[]
    def tick(n):u.mem_write(0x4083a3f8,word(u32(u,0x4083a3f8)+n))
    def buf(addr,n):return bytes(u.mem_read(addr,n))
    def string(addr):return buf(addr,32).split(b'\0')[0]
    def hook(cpu,pc,size,data):
        a,b,c,d=[cpu.reg_read(A.UC_ARM_REG_R0+i) for i in range(4)]
        def ret(n=0):
            cpu.reg_write(A.UC_ARM_REG_R0,n&0xffffffff)
            cpu.reg_write(A.UC_ARM_REG_PC,cpu.reg_read(A.UC_ARM_REG_LR))
        if pc in (0x404091dc,0x40418c64,0x40418d38,0x4001c11c,0x40460684,0x40460748,0x404677dc,0x4030aa1c,0x40316f34,0x40467a08):ret()
        elif pc==0x40401f84:heap.append(a);ret(memory)
        elif pc==0x40401f50:check(not any(buf(a,heap[0])),'workspace not cleared');ret()
        elif pc==0x40414260:cpu.mem_write(a,buf(b,c));ret(a)
        elif pc==0x404145a4:cpu.mem_write(a,bytes([b])*c);ret(a)
        elif pc==0x40419010:tick(a//10);ret()
        elif pc==0x40476108:check(string(a)==b'wlan0','nic');ret(memory+0x2000)
        elif pc==0x4030ab38:cpu.mem_write(0x40812748,word(case=='sta_busy'));ret()
        elif pc==0x40396ccc:
            pm.append(a);cpu.mem_write(0x40812b24,word(a));ret()
        elif pc==0x4002ba80:
            check(not u32(u,0x40812b24),'AP entered with PM enabled')
            check(a==7 and not u32(u,0x40812748) and string(u32(u,b+4))==b'HS03-Setup' and string(u32(u,b+16))==b'wpa2' and string(u32(u,b+24))==b'12345678','AP args')
            cpu.mem_write(0x40812758,word(case!='ap_fail'));ret()
        elif pc==0x40468b60:
            check((a,b,c)==(2,1,0),'socket')
            opened.append([256,259,260][len(opened)]);ret(opened[-1])
        elif pc==0x4046967c:
            check(b==1 and c in (20,21) and u32(u,d) in (1,2,4),'socket timeout');ret()
        elif pc in (0x40467630,0x404678c0):
            target=('192.168.43.1',80) if pc==0x40467630 else (host,16154)
            check((str(IPv4Address(buf(b+4,4))),int.from_bytes(buf(b+2,2),'big'))==target,'socket destination')
            ret(-1 if case=='offline' and pc==0x404678c0 else 0)
        elif pc==0x40467288:
            if len(accepts)==2 or case=='no_phone':tick(100);ret(-1)
            else:
                cpu.mem_write(b+4,IPv4Address('192.168.43.2').packed);accepts.append(True);ret(256+len(accepts))
        elif pc==0x404681a8:
            chunk=rx[a][:min(11,c)];rx[a]=rx[a][len(chunk):]
            if chunk:cpu.mem_write(b,chunk)
            ret(len(chunk))
        elif pc==0x40468450:
            size=min(c,83);tx[a]+=buf(b,size);ret(size)
        elif pc==0x4002aefc:
            check((string(a),string(b))==(ssid.encode(),password.encode()),'form decoding');joined.append(True)
            cpu.mem_write(0x407d2d44,bytes([case!='dhcp_fail']));ret()
        elif pc==0x4001e4b8:ret(0x407d28b0)
        elif pc==0x40402138:ret(200)
        elif pc==0x40029db0:ret()
        elif pc==0x4002e510:result.append(a);ret()
        elif pc==0x4002e75c:ret()
        elif pc in (0x4001be58,0x4001becc,0x4001c064):
            config(pc,ret,a,b,c,d)
            if case=='readback' and pc==0x4001c064:cpu.mem_write(b,bytes(4))
    u.hook_add(UC_HOOK_CODE,hook)
    u.emu_start(0x40020990,HALT,count=500000)
    check(u.reg_read(A.UC_ARM_REG_PC)==HALT and result==[int(case=='ok')],f'{case} result {result}')
    check(pm==([0,1] if enabled and case!='sta_busy' else []),'PM restore '+case)
    if case not in ('sta_busy','ap_fail','no_phone'):
        check(gzip.decompress(tx[257].split(b'\r\n\r\n')[1])==(HERE/'index.html').read_bytes(),'web page')
    if case=='ok':
        check(tx[258].startswith(b'HTTP/1.1 202') and len(joined)==1,'HTTP')
        check([int.from_bytes(tx[fd][p+8:p+12],'little') for fd in (259,260) for p in (0,128)]==[400,402,1,3],'sequence')
        saved=slots[FILE];check(saved[8:12]==IPv4Address(host).packed and saved[12:16]==word(2) and saved[16:48].rstrip(b'\0')==ssid.encode() and saved[48:80].rstrip(b'\0')==password.encode() and saved[80:]==word(1),'config')
        return saved
    check(slots[FILE]==old and calls.count('write '+FILE)==(2 if case=='readback' else 0),case+' retained config')


def verify(image):
    app=decode(image)
    cases=['ok','no_phone','origin','bad_length','short_body','bad_ip','dhcp_fail','agent_reject','bad_crc','offline','readback','sta_busy','ap_fail']
    profile=ap_profile(app)
    check(profile==[2,2,16,16],'WPA2 PSK unicast/group CCMP')
    for event,error in ((0,0),(0,1),(1,0)):ap_callback(app,event,error)
    config=scenario(app,'ok')
    for case in cases[1:]:scenario(app,case)
    for paired in (False,True):
        for cmd,value,ready in ((19,0,True),(18,1,False),(18,0,False)):
            pair_flow(app,cmd,value,ready,paired)
    loaded=app.ljust(0x824040,b'\0')+config
    for start,ref,port,role in PATHS:
        if port:
            for data,ip in ((app,STOCK),(loaded,'192.168.118.150')):
                endpoint(data,start,ref,port,role,ip)
    return dict(content_sha256=sha(app),worker_cases=cases,ap_profile=profile,ap_callbacks=3,boot_cases=6,network_paths=16,
                limits='Emulated only. OS, sockets, radio, STA, serial, storage and MCU are modeled.')
