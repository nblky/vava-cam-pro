"""Offline: exercise the Windows/Linux transport against the actual RAM protocol."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess as sp
import tempfile
from unittest.mock import patch
import zlib

from app_only import APP, END, PAIR, BLOCK, SIZE, CLEAR_SCOPE, build_plan, check, profile_id, read_target, sha, reads
from images import HERE, IPC, PRIVATE, factory
from one_guard import guard_bytes, stage_guard
from test_one_session import simulated_init
from test_app_only import flip
from one_session import recovery_job
from cross_transport import transact_usb


class SocketPipe:
    """Fragment status and backup reads, preserving command boundaries."""
    def __init__(self, sock, fault):
        self.sock = sock
        self.fault = fault
        self.commands = []
        self.received = 0

    def send(self, data, timeout=2000):
        assert data.endswith(b'\n') and data.count(b'\n') == 1
        self.commands.append(data.split()[0])
        self.sock.settimeout(timeout / 1000)
        self.sock.sendall(data)

    def read(self, size=512, timeout=1000):
        self.sock.settimeout(timeout / 1000)
        backup = self.commands[-1:] == [b'READ']
        if backup and self.received > 100_000 and self.fault == 'disconnect':
            raise OSError('simulated USB disconnect')
        data = self.sock.recv(min(size, 4081 if backup else 7))
        if not data:
            raise OSError('simulation closed')
        if backup:
            if self.fault == 'crc' and self.received <= 200 < self.received + len(data):
                data = flip(data, 200-self.received)
            self.received += len(data)
        return data


def fixture(boot, slot):
    # No Wi-Fi, identity or other per-device settings from a real camera.
    nor = bytearray(b'\xff' * SIZE)
    nor[:APP] = boot
    nor[APP:END] = slot
    nor[0x560000:0x560008] = b'VA-HS03\0'
    nor[0x600000:0x600002] = b'\x85\x19'
    settings = struct.pack('<III32s32sI', 0, 0, 2, b'example', b'synthetic', 1)
    nor[PAIR:PAIR+84] = struct.pack('<I', zlib.crc32(settings)) + settings
    return bytes(nor)


def exercise(work, info, old, slot, *, prior=None, fault=None):
    clear = info['scope']==CLEAR_SCOPE
    new, order, _ = build_plan(old, info['mode'], slot, prior=prior, clear_pairing=clear)
    plan = guard_bytes(old, new, order, clear_pairing=clear)
    (work/'guard').write_bytes(flip(plan,8) if fault=='plan' else plan)
    (work/'nor.wire').unlink(missing_ok=True)
    (work/'checked.plan').unlink(missing_ok=True)
    nor = work/'nor'
    nor.write_bytes(old)
    report = work/f"cross-{fault or len(order)}-{sha(old)[:12]}.log"
    dest = work/'private-backups'/report.stem
    env = os.environ.copy()
    if fault=='readback':
        env['HS03_TEST_READBACK']='1'
    logs = []

    def log(line):
        logs.append(line)
        if fault=='stale' and line.startswith('双份 8 MiB'):
            nor.write_bytes(flip(old,0x5c0004))
        if fault=='local' and line.startswith('HS03-ONE ready='):
            (dest/'hs03-nor-2.bin').write_bytes(flip(old,0x5c0004))

    a,b=socket.socketpair()
    pipe=SocketPipe(b, fault)
    with a,b,sp.Popen(['/bin/bash','simulation.sh'], cwd=work, stdin=a, stdout=a, env=env) as ram:
        a.close()
        try:
            with patch('os.fsync',side_effect=OSError('simulated disk full') if fault=='disk' else os.fsync):
                output, job = transact_usb(pipe,work,work,report,dict(port='3-1.2', boot=4, ram=5, sessionID='fixture'),info,slot,prior,log)
        except (ValueError,OSError) as exc:
            if not fault:
                raise AssertionError(logs[-5:]) from exc
            assert pipe.commands.count(b'INSTALL')==int(fault=='readback'), (fault,pipe.commands)
            code = {'plan':'plan_mismatch', 'stale':'flash_mismatch', 'readback':'program'}.get(fault)
            if code:
                assert code in str(exc) or any(code in line for line in logs), (fault, exc, logs[-5:])
        else:
            assert not fault and output==dest and reads(dest)==old
            assert job['order']==order and job['after']==sha(new)
            assert pipe.commands == ([b'BEGIN',b'READ'] + ([b'CHECK',b'INSTALL'] if order else []))
        finally:
            b.close()
            ram.wait(timeout=10)

    expected=old if fault else new
    if fault=='stale':
        expected=flip(old,0x5c0004)
    if fault=='readback':
        off=order[0]
        expected=old[:off]+new[off:off+BLOCK]+old[off+BLOCK:]
    assert nor.read_bytes()==expected, fault
    return dest


def run():
    boot = factory()[:APP]
    folder = IPC/'.hs03-cross/ram'
    profiles = json.loads((folder/'profiles.json').read_text())
    for mode, source in [('custom','stock'),('stock','custom')]:
        slot = read_target(folder,mode)
        old = fixture(boot,read_target(folder,source))
        for clear in (True,False):
            key = mode+('-clear' if clear else '-keep')
            info = profiles[key]
            check(info['profile']==profile_id(slot,clear) and
                  info['ram_sha256']==sha((folder/(key+'.ram')).read_bytes()), 'wrong RAM profile')
            new,order,_ = build_plan(old,mode,slot,clear_pairing=clear)
            check(len(order)==59+int(clear), 'wrong test fixture')
            with tempfile.TemporaryDirectory(dir=PRIVATE, prefix='cross-test-') as tmp:
                work=Path(tmp)
                (work/'init').write_text((HERE/'one_init.sh').read_text().replace('@PROFILE@',info['profile']))
                (work/'simulation.sh').write_text(simulated_init(work))
                (work/'blocks').write_bytes(slot)
                stage_guard(work, slot, clear_pairing=clear)
                sp.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',f'-DCLEAR_PAIRING={int(clear)}',
                        HERE/'test_one_program.c','-o',work/'install'],check=True)
                dest = exercise(work, info, old, slot)
                prior, policy = recovery_job(dest, mode, slot)
                check(prior==old and policy==clear, 'wrong resume policy')
                mid=old[:APP]+bytes([255])*BLOCK+new[APP+BLOCK:]
                exercise(work,info,mid,slot,prior=prior)
                exercise(work,info,new,slot)
                if mode=='custom':
                    for fault in ('disconnect','crc','disk','plan','stale','local','readback'):
                        exercise(work,info,old,slot,fault=fault)
                    print(key,'断开、CRC、落盘、计划不符、配置变化、备份变化及回读故障通过。',flush=True)
                print(key, len(order),'块双读写入、断点续写和相同版本零写入通过。',flush=True)


if __name__=='__main__':
    os.umask(0o077)
    run()
