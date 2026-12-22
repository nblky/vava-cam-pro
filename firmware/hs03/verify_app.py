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
from verify_hs03_ota_setup import invoke,word,u32,setup_config,PAIR as FILE,DATA,cstr


def frame(cmd,slot):
    b=struct.pack('<III',cmd,0,slot).ljust(120,b'\0')
    return word(0xeb000001)+word(zlib.crc32(b))+b


def ap_profile(app):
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
        elif pc==0x403290a4:raise AssertionError('unexpected AP key')
        elif pc==0x40329130:ret(a if string(b) in string(a) else 0)
    check(invoke(u,0x40020990,hook,end=0x403eab84)==0x403eab84,'hostapd start')
    conf=base+0x3000; bss=base+0x4000
    u.mem_write(conf,word(conf+0x200));u.mem_write(conf+0x200,word(bss))
    u.mem_write(conf+8,word(1));u.mem_write(bss+0x8c,word(base+0x5000))
    u.reg_write(A.UC_ARM_REG_R5,conf)
    check(invoke(u,0x40315d84,hook,end=0x40315f60)==0x40315f60,'BSS setup')
    check(string(bss+0xc8)==b'HS03-Local' and not u32(u,bss+0x108),'AP SSID/passphrase')
    check(u32(u,conf+0xc)&65535==101,'fallback beacon interval')
    check(not any(u32(u,bss+x) for x in (0x100,0x1a0,0x248)),'open visible AP')
    return [u32(u,bss+x) for x in (0x1a4,0x1a8,0x1c8,0x1b4)]


def radio_callback(app,case):
    u=arm(app);calls=[]
    u.mem_write(0x407d2d40,word(DATA))
    def hook(pc,ret,a,b,c,d):
        if pc==0x40476108:
            check(cstr(u,a)=='wlan0','netif');ret(0 if case=='no_nic' else DATA)
        elif pc in (0x40460704,0x40460748):raise AssertionError('DHCP server called')
        elif pc in (0x40460544,0x4039824c,0x404604cc,0x40460684,0x40460604):
            check(a==DATA,'netif address')
            if pc==0x4039824c:check(b==1,'IP ready')
            if pc==0x404604cc:check(not any(u32(u,x) for x in (b,c,d)),'IP reset')
            calls.append(pc);ret(-1 if case=='up_fail' else 0)
        elif pc==0x4002b7d0:ret()
    if case=='home':
        check(invoke(u,0x4002a7f8,hook,(1,),end=0x4041c76c)==0x4041c76c,'home DHCP callback')
    else:
        check(invoke(u,0x4002a994,hook,(int(case=='down'),))==HALT,'AP callback')
    check(calls=={'up':[0x40460544,0x4039824c], 'down':[0x404604cc], 'no_nic':[],
                  'up_fail':[0x40460544], 'home':[0x40460684,0x40460604]}[case],case+' radio')


def boot_flow(app,case,paired):
    # Execute the MCU dispatcher and the actual network initialization, down
    # to thread creation. Only the OS, radio, and unrelated tasks are mocked.
    u=arm(app);events=[]
    u.mem_write(0x40824090,word(paired))
    u.mem_write(0x407d2d34,word(case=='wake'))
    def hook(pc,ret,a,b,c,d):
        if pc in (0x4002c8e4,0x40460b6c,0x404d9e58,0x40497220,0x40022e74,
                  0x4002a45c,0x4002a4f8,0x4002a5c8,0x4002a71c,0x40380d4c,0x4002a580,
                  0x4001f590,0x4001f828,0x40007a44,0x4002ea24,0x403961e0,0x40380fd0):ret()
        elif pc==0x40396438:u.mem_write(a,word(2 if case=='wake' else 0));ret()
        elif pc==0x4038094c:
            early=case in ('button','pending','both')
            check([u32(u,0x40812b6c+x) for x in range(0x28,0x40,4)]==[1,1,1 if early else 10,int(not early),1,1],'RF profile '+case)
            check(u32(u,0x40812744)==0x4002a7f8 and u32(u,0x40812754)==0x4002a994,'callbacks')
            u.mem_write(a,word(DATA+512));events.append('driver');ret()
        elif pc==0x4030aa1c:
            check((cstr(u,a),cstr(u,b),c)==('wlan0','hisi',0),'STA args')
            u.mem_write(0x40812748,word(1));events.append('sta');ret()
        elif pc==0x403eba6c:check(a==4000,'boot timeout');ret(400)
        elif pc==0x4041c40c:
            check((a,b)==(0x408241cc,400),'boot wait')
            if case=='during_sta':u.mem_write(0x407d2e98,word(1))
            events.append('wait');ret(1)
        elif pc==0x4041a510:
            check(c==0x40020990 and d==0x4069c238,'worker');events.append('portal');ret()
        elif pc in (0x4002f234,0x4002afb8,0x4002aefc,0x4002e5c0):
            events.append({0x4002f234:'hold',0x4002afb8:'disconnect',0x4002aefc:'home',0x4002e5c0:'idle'}[pc]);ret()
        elif pc in (0x4001ac0c,0x4001becc,0x40309cf8,0x4002e75c):raise AssertionError('unexpected boot operation')
    def packet(cmd,val):
        u.mem_write(DATA,bytes([0,0,cmd,val]))
        check(invoke(u,0x4002f288,hook,(0,DATA,0))==HALT,'MCU packet')
    if case=='button':packet(0x12,1)
    elif case=='pending':packet(0x13,0)
    elif case=='both':packet(0x13,0);packet(0x12,1)
    else:packet(0x12,0)
    check(not events,'premature dispatch')
    check(invoke(u,0x4002adac,hook)==HALT and u32(u,0x407d2d3c)==1,'network boot')
    if case=='late':packet(0x13,0)
    expected=['driver']
    sta=case in ('normal','late','during_sta')
    if sta:expected+=['sta','wait']
    if case in ('normal','late','wake'):expected+=['home' if paired else 'idle']
    if case not in ('normal','wake'):
        expected+=['hold']*3+(['disconnect'] if sta and paired else [])+['portal']
    check(events==expected and not u32(u,0x407d2e98),f'boot {case} paired={paired} {events}')
    check(u.reg_read(A.UC_ARM_REG_SP)==0x40f00000,'boot stack')


TEST_AGENT = '192.168.100.150'


def scenario(app,case,*,browser_request=None,replies=None):
    u=arm(app)
    u.reg_write(A.UC_ARM_REG_FPEXC,0x40000000)
    u.reg_write(A.UC_ARM_REG_C1_C0_2,0xf00000)
    memory=0x40c10000
    ssid='测试+cam'; password='A+B&=0123'; host=TEST_AGENT
    previous=bytes(76)+word(1)+word(1)
    old=word(zlib.crc32(previous[4:]))+previous[4:]
    u.mem_write(0x40824040,old)
    u.mem_write(0x4069c238,word(0))  # 0x40022e00, before creating the thread
    late=case in ('late_ok','sta_busy')
    u.mem_write(0x40812748,word(late));u.mem_write(0x407d28d4,word(1))
    u.mem_write(0x407d28b0,b'CAM-SIM\0');u.mem_write(0x4083a3f8,word(0xfffffff0))
    early=case in ('ok','no_phone','ap_fail')
    u.mem_write(0x40812b9c,word(1 if early else 10)+word(not early))
    pm=[]; enabled=not early
    u.mem_write(0x40812b24,word(enabled))
    calls=[]; slots={FILE:old}; config=setup_config(u,slots,calls)
    body=b'ssid=%E6%B5%8B%E8%AF%95%2Bcam&key=A%2BB%26%3D0123&agent='+host.encode('ascii')
    get=b'GET / HTTP/1.1\r\nHost: 192.168.43.1\r\n\r\n'
    post=b'POST /join HTTP/1.1\r\nHost: 192.168.43.1\r\nOrigin: http://192.168.43.1\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body
    if browser_request is not None:post=browser_request
    if case=='charset':post=post.replace(b'urlencoded\r\n',b'urlencoded; charset=UTF-8\r\n')
    if case=='wrong_type':post=post.replace(b'urlencoded\r\n',b'urlencoded-extra\r\n')
    if case=='null_origin':post=post.replace(b'Origin: http://192.168.43.1',b'Origin: null')
    if case=='no_origin':post=post.replace(b'Origin: http://192.168.43.1\r\n',b'')
    if case=='double_origin':post=post.replace(b'Origin:',b'Origin: null\r\nOrigin:')
    if case=='bad_host':post=post.replace(b'Host: 192.168.43.1',b'Host: example.invalid')
    if case=='origin':post=post.replace(b'http://192.168.43.1',b'http://example.invalid')
    if case=='bad_length':post=post.replace(b'Content-Length: ',b'Content-Length: 1000')
    if case=='short_body':post=post[:-4]
    if case=='bad_ip':post=post.replace(host.encode('ascii'),b'203.000.113.150')
    rx={257:get,258:post,259:frame(401,2),260:frame(2,0)}
    if case=='agent_reject':rx[260]=frame(2,0)[:12]+word(1)+bytes(112)
    if case=='bad_crc':rx[259]=rx[259][:-1]+b'\x01'
    forbidden=('origin','null_origin','no_origin','double_origin')
    malformed=('bad_host','wrong_type','bad_length','short_body','bad_ip')
    tx={i:b'' for i in rx};opened=[];result=[];heap=[];joined=[];accepts=[];radio=[];ack=[]
    def tick(n):u.mem_write(0x4083a3f8,word(u32(u,0x4083a3f8)+n))
    def buf(addr,n):return bytes(u.mem_read(addr,n))
    def string(addr):return buf(addr,32).split(b'\0')[0]
    def hook(cpu,pc,size,data):
        a,b,c,d=[cpu.reg_read(A.UC_ARM_REG_R0+i) for i in range(4)]
        def ret(n=0):
            cpu.reg_write(A.UC_ARM_REG_R0,n&0xffffffff)
            cpu.reg_write(A.UC_ARM_REG_PC,cpu.reg_read(A.UC_ARM_REG_LR))
        if pc in (0x404091dc,0x40418c64,0x40418d38,0x4001c11c,0x404677dc,0x40467a08):ret()
        elif pc in (0x40460704,0x40460748):raise AssertionError('unexpected lease server')
        elif pc==0x40460684:check(late,'unexpected DHCP stop');radio.append('dhcp_off');ret()
        elif pc==0x40401f84:heap.append(a);ret(memory)
        elif pc==0x40401f50:check(not any(buf(a,heap[0])),'workspace not cleared');ret()
        elif pc==0x40414260:cpu.mem_write(a,buf(b,c));ret(a)
        elif pc==0x404145a4:cpu.mem_write(a,bytes([b])*c);ret(a)
        elif pc==0x40419010:tick(a//10);ret()
        elif pc==0x40476108:check(string(a)==b'wlan0','nic');ret(memory+0x2000)
        elif pc==0x4030ab38:
            check(radio==['dhcp_off'],'stop order');radio.append('sta_off')
            cpu.mem_write(0x40812748,word(case=='sta_busy'));ret()
        elif pc==0x40396ccc:
            pm.append(a)
            if case=='pm_fail' and a==0:ret(-1)
            else:cpu.mem_write(0x40812b24,word(a));ret()
        elif pc==0x4002ba80:
            check(bool(u32(u,0x40812b24))==(case=='pm_fail'),'AP PM state')
            interval=b'103' if case=='pm_fail' else b'100' if early else b'102' if late else b'101'
            check(a==6 and not u32(u,0x40812748) and [string(u32(u,b+i*4)) for i in range(a)]==[b'6',b'HS03-Local',b'0',b'[HT20]',b'none',interval],'AP args')
            check(radio==(['dhcp_off','sta_off'] if late else []),'STA to AP')
            radio.append('ap')
            cpu.mem_write(0x40812758,word(case!='ap_fail'));ret()
        elif pc==0x40316f34:
            if ack:check((u32(u,0x4083a3f8)-ack[-1])&0xffffffff>=150,'AP stopped before receipt could drain')
            radio.append('ap_off');cpu.mem_write(0x40812758,word(case=='ap_busy'));ret()
        elif pc==0x4030aa1c:
            check(radio[-1]=='ap_off' and not u32(u,0x40812758) and (string(a),string(b),c)==(b'wlan0',b'hisi',0),'restart STA')
            check(u32(u,0x408241cc)==0x408241cc,'completion init');radio.append('sta');ret()
        elif pc==0x403eba6c:check(a==4000,'timeout');ret(400)
        elif pc==0x4041c40c:
            check((a,b)==(0x408241cc,400) and radio[-1]=='sta','wait for STA');radio.append('wait');ret(case!='sta_timeout')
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
            if len(accepts)==2 or case=='no_phone' or (case=='pm_fail' and accepts):tick(100);ret(-1)
            else:
                cpu.mem_write(b+4,IPv4Address('192.168.43.2').packed);accepts.append(True);ret(256+len(accepts))
        elif pc==0x404681a8:
            chunk=rx[a][:min(11,c)];rx[a]=rx[a][len(chunk):]
            if chunk:cpu.mem_write(b,chunk)
            ret(len(chunk))
        elif pc==0x40468450:
            if a==258 and case=='send_failed':ret(-1);return
            if a==258:ack.append(u32(u,0x4083a3f8))
            size=min(c,83);tx[a]+=buf(b,size);ret(size)
        elif pc==0x4002aefc:
            check(radio[-1]=='wait' and buf(0x407d2d1c,1)==b'\x01' and case!='sta_timeout','station ready')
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
    if replies is not None:replies.update(tx)
    success=case in ('ok','late_ok','charset')
    check(u.reg_read(A.UC_ARM_REG_PC)==HALT and result==[int(success)],f'{case} result {result}')
    check(pm==([] if case=='sta_busy' else [1] if early else [0,1]),'PM restore '+case)
    check(u32(u,0x40812ba0)==1 and u32(u,0x40812b9c)==10,'RF defaults restored')
    if case not in ('sta_busy','ap_fail','no_phone'):
        check(gzip.decompress(tx[257].split(b'\r\n\r\n',1)[1])==(HERE/'index.html').read_bytes(),'web page')
    if case in forbidden+malformed+('send_failed',):
        check(not joined and 'sta' not in radio and len(opened)==1,case+' unexpected station switch')
    if len(accepts)==2 and case!='send_failed':
        code=403 if case in forbidden else 400 if case in malformed else 202
        check(tx[258].startswith(f'HTTP/1.1 {code} '.encode()) and tx[258].endswith(b'Content-Length: 0\r\nConnection: close\r\n\r\n') and tx[258].count(b'HTTP/')==1,case+' HTTP response')
    if case=='no_phone':check(radio==['ap','ap_off'] and 12000<=((u32(u,0x4083a3f8)-0xfffffff0)&0xffffffff)<12500,'setup timeout')
    if success:
        check(tx[258].startswith(b'HTTP/1.1 202') and len(joined)==1,'HTTP')
        check([int.from_bytes(tx[fd][p+8:p+12],'little') for fd in (259,260) for p in (0,128)]==[400,402,1,3],'sequence')
        saved=slots[FILE];check(saved[8:12]==IPv4Address(host).packed and saved[12:16]==word(2) and saved[16:48].rstrip(b'\0')==ssid.encode() and saved[48:80].rstrip(b'\0')==password.encode() and saved[80:]==word(1),'config')
        return saved
    check(slots[FILE]==old and calls.count('write '+FILE)==(2 if case=='readback' else 0),case+' retained config')


def verify(image):
    app=decode(image)
    cases=['ok','late_ok','no_phone','origin','null_origin','no_origin','double_origin','charset','wrong_type','bad_host','bad_length','short_body','bad_ip','send_failed','dhcp_fail','agent_reject','bad_crc','offline','readback','sta_busy','ap_fail','ap_busy','sta_timeout','pm_fail']
    profile=ap_profile(app)
    check(profile==[0,4,1,1],'open BSS, no WPA or ciphers')
    callbacks=['up','down','no_nic','up_fail','home']
    for case in callbacks:radio_callback(app,case)
    config=scenario(app,'ok')
    for case in cases[1:]:scenario(app,case)
    boots=['normal','button','pending','both','during_sta','late','wake']
    for paired in (False,True):
        for case in boots:boot_flow(app,case,paired)
    loaded=app.ljust(0x824040,b'\0')+config
    for start,ref,port,role in PATHS:
        if port:
            for data,ip in ((app,STOCK),(loaded,TEST_AGENT)):
                endpoint(data,start,ref,port,role,ip)
    return dict(content_sha256=sha(app),worker_cases=cases,ap_profile=profile,radio_callbacks=callbacks,boot_cases=boots,paired_states=2,network_paths=16,
                limits='Emulated only. OS, sockets, radio, STA, serial, storage and MCU are modeled.')
