"""One download, one RAM session. No write permission until the backup is durable."""
import json
import os
import subprocess as sp

from app_only import build_plan, check, sha, TARGETS, PAIR, CLEAR_SCOPE, reads, profile_id
from one_plan import guard_bytes, model_guard

from hs03_backup import save_backup


def recovery_job(directory, mode, slot):
    # An explicit recovery needs the exact previous job, including both original
    # reads. No history is selected by timestamp or by the USB port alone.
    prior = reads(directory)
    job = json.loads((directory/mode/'verified.json').read_text())
    clear = job.get('scope') == CLEAR_SCOPE
    target, order, _ = build_plan(prior, mode, slot, clear_pairing=clear)
    check(job.get('scope') in ('app-only', CLEAR_SCOPE) and job['mode'] == mode
          and job['before'] == sha(prior) and job['after'] == sha(target)
          and job['order'] == order and order and job['slot_sha256'] == sha(slot),
          '续写需提供相同目标的首次线刷任务目录')
    return prior, clear


def sync_path(path):
    # Windows _commit requires write access and does not accept directories.
    # Each file is flushed individually before the two backups are re-read.
    if os.name=='nt' and path.is_dir():
        return
    fd = os.open(path, os.O_RDWR if os.name=='nt' else os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record(path, obj):
    with path.open('x') as out:
        json.dump(obj, out, indent=2)
        out.write('\n')
        out.flush()
        os.fsync(out.fileno())
    sync_path(path.parent)


def mapped(data):
    return sha(data[0x230000:0x500000] + data[0x600000:0x7b0000])


def backup_plan(work, root, report, dev, info, slot, prior, log):
    mode = info['mode']
    dest = root/'private-backups'/report.stem
    save_backup(work/'nor.wire', root, report, dev, info['ram_sha256'], log, pinned_board=True)
    old = reads(dest)
    meta = json.loads((dest/'verified.json').read_text())
    check(meta['jedec']=='c22017' and meta['sr1']=='0x40' and meta['sha256']==[sha(old)]*2
          and meta['session']==dev and meta['loader_sha256']==info['ram_sha256'],
          'SPI 芯片、备份或会话不匹配')
    sync_path(dest/'verified.json')
    sync_path(dest)
    sync_path(dest.parent)
    log('双份 8 MiB 备份已保存并回读一致：'+str(dest))
    check(sha(slot)==info['slot_sha256'] and info['scope'] in ('app-only', CLEAR_SCOPE), '目标与 RAM 包不符')
    clear = info['scope']==CLEAR_SCOPE
    new, order, name = build_plan(old, mode, slot, prior=prior, clear_pairing=clear)
    log(f'已识别 {name} → {TARGETS[mode]}，{len(order)} 个差异块。')
    if clear:
        log('将重置 02.conf 配对块（0x520000）。' if PAIR in order else '02.conf 已是未配对状态，跳过配对块。')
    model_guard(work, old, new, order, clear_pairing=clear)
    job = dict(info, before=sha(old), after=sha(new), order=order, source=name,
               map_before=mapped(old), map_after=mapped(new),
               plan_sha256=sha(guard_bytes(old, new, order, clear_pairing=clear)))
    (dest/mode).mkdir(mode=0o700)
    record(dest/mode/'verified.json', job)
    sync_path(dest)
    return dest, job


def exchange(proc, work, root, report, dev, info, token, slot, prior, log, bind):
    """Drive the host in lockstep; refuse out-of-order or partial receipts."""
    def send(line):
        proc.stdin.write(line+'\n')
        proc.stdin.flush()

    def expect(expected, *, startup=False):
        for line in proc.stdout:
            s = line.rstrip('\r\n')
            if not s.startswith('HS03-ONE backup='):
                log(s)
            if s == expected:
                return
            if s.startswith('HS03-ONE error='):
                raise ValueError('相机端检查失败：'+s.split('=',1)[1])
            if not startup or s.startswith(('HS03-ONE ', 'waiting_for_session_check=',
                                            'backup_received=', 'install_sent=')):
                raise ValueError('回执顺序或内容异常，预期 '+expected)
        raise ValueError('USB 会话中断或超时，未收到 '+expected)

    def finish():
        proc.stdin.close()
        try:
            code = proc.wait(timeout=10)
        except sp.TimeoutExpired:
            proc.kill()
            raise ValueError('USB 传输程序退出超时') from None
        check(code==0 and proc.stdout.readline()=='', 'USB 传输程序未正常结束')

    def start():
        expect('waiting_for_session_check=1', startup=True)
        bind()
        send('paired')

    return transact(work, root, report, dev, info, token, slot, prior, log,
                    start, send, expect, finish)


def transact(work, root, report, dev, info, token, slot, prior, log,
             start, send, expect, finish, *, receive=None):
    """Shared on-device transaction. With receive, USB is held directly."""
    authorized = False
    try:
        profile = profile_id(slot, info['scope'] == CLEAR_SCOPE)
        check(info['profile'] == profile, 'RAM 包与写入权限不匹配')
        check(len(token) == 32 and all(c in '0123456789abcdef' for c in token), '无效的会话标记')
        start()
        expect('HS03-ONE profile='+profile, startup=True)
        send('BEGIN '+token)
        expect('HS03-ONE backup='+token, startup=True)
        log('已进入本次 RAM 会话，正在读取两份备份。保持 USB 连接，无需再次上电。')
        if receive is not None:
            receive(token, work/'nor.wire')
        else:
            expect('backup_received=1', startup=True)
        dest, job = backup_plan(work, root, report, dev, info, slot, prior, log)
        if not job['order']:
            if receive is None:
                send('SKIP '+token)
            finish()
            return dest, job

        log('正在核对相机端差异块、映射区和两轮整片摘要。')
        keys = ('before', 'after', 'map_before', 'map_after', 'plan_sha256')
        send('CHECK '+token+' '+' '.join(job[k] for k in keys))
        expect('HS03-ONE mapped_root=verified')
        for n in (1,2):
            expect(f'HS03-ONE before={n} sha256='+job['before'])
        expect('HS03-ONE ready='+job['after'])
        check(sha(reads(dest))==job['before'] and
              json.loads((dest/job['mode']/'verified.json').read_text())==job,
              '现场备份或恢复记录已改变')
        log('写前检查通过，即将写入。请保持供电，不拔线、不按 Reset。')
        authorized = True
        send('INSTALL '+token+' '+job['after'])
        if receive is None:
            expect('install_sent=1')
        for n, offset in enumerate(job['order'],1):
            expect(f'HS03-ONE verified={n} offset={offset:06x}')
        log('逐块校验通过，正在做两轮整片回读。请继续保持供电。')
        for n in (1,2):
            expect(f'HS03-ONE after={n} sha256='+job['after'])
        expect('HS03-ONE complete='+job['after'])
        finish()
        return dest, job
    except BaseException:
        log('已发出或可能已发出写入指令，结果未确认。请保持供电并保留日志和首次备份。'
            if authorized else '未发送写入指令，本次未擦写。')
        raise
