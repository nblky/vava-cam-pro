#!/usr/bin/env python3
"""从本机 vava-agent 选择申请配对的相机，或只读取设备标识。"""
import argparse
import select
import sys
import time
from pathlib import Path

from myvava_ctl import request


def run(args):
    def command(text):
        result = request(args.socket, text)
        if not result.get('ok'):
            raise RuntimeError(result.get('error', 'Agent 没有确认操作'))
        return result

    mode = 'pair-identify' if args.identify_only else 'pair-review'
    opened = command(f'{mode} {args.window}')
    operation = opened['operation_id']
    sent = False
    try:
        if not opened['ap_managed']:
            print('外部管理热点模式，临时热点和正式网络都要能访问同一个 Agent。')
            if args.show_ap:
                print('临时热点名称', opened['pair_ssid'], '临时密码', opened['pair_password'])
            else:
                print('如需手动设置临时热点，可使用 --show-ap 在本地查看临时参数。')
        print('等待相机进入配对模式。按 q 再回车可退出。', flush=True)
        previous = None
        numbers = {}
        deadline = time.monotonic() + args.window + 90
        while time.monotonic() < deadline:
            status = command('status')
            pairing = status['pairing']
            if pairing['id'] != operation:
                raise RuntimeError('本次窗口已被替换，请重新识别相机')
            phase = pairing['phase']
            if phase == 'completed':
                print('正式网络登记完成，已收到相机确认。')
                return 0
            if not pairing['active']:
                raise RuntimeError('配对窗口已结束，状态为 ' + phase)
            if sent or not status['pair_window_ms']:
                if phase != previous:
                    print({'opening_ap':'正在开启临时热点', 'credentials_sent':'已排队发送无线配置',
                           'waiting_formal_connection':'相机已应答，等待切网后重新连接固定地址',
                           'waiting_confirmation':'等待相机确认保存'}.get(phase, phase), flush=True)
                    previous = phase
                time.sleep(.25)
                continue
            candidates = command('pair-candidates')['candidates']
            if candidates != previous:
                if candidates:
                    for item in candidates:
                        n = numbers.setdefault(item['ticket'], len(numbers) + 1)
                        mac = item['mac'] if args.show_mac else '**:**:**:' + item['mac'][-8:]
                        print(f"{n}. 序列号末尾 {item['serial'][-6:]}    MAC {mac}")
                    if args.identify_only:
                        print('只识别模式已完成，未下发无线配置。')
                        return 0
                    print('核对相机标签后，输入编号并回车下发网络配置。', flush=True)
                elif previous:
                    print('当前没有待确认设备。', flush=True)
                previous = candidates
            if not select.select([sys.stdin], [], [], .25)[0]:
                continue
            line = sys.stdin.readline()
            if not line or line.strip().lower() == 'q':
                return 1
            available = {str(numbers[item['ticket']]):item for item in candidates}
            if args.identify_only or line.strip() not in available:
                print('请输入当前列表中的编号，或输入 q 退出。', flush=True)
                continue
            selected = available[line.strip()]
            # The ticket is bound to the displayed request, never to the list position alone.
            command('pair-approve ' + selected['ticket'])
            sent = True
        raise RuntimeError('本地等待超时，请核对 Agent 的配对状态')
    finally:
        if not sent:
            status = command('status')['pairing']
            if status['id'] == operation and status['phase'] in ('opening_ap','waiting_camera'):
                command('pair-close ' + operation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', type=Path, default=Path('run/control.sock'), help='本机 Agent 控制套接字')
    parser.add_argument('--window', type=int, default=120, help='配对窗口秒数，1 到 300')
    parser.add_argument('--identify-only', action='store_true', help='发现候选后退出，不发无线信息')
    parser.add_argument('--show-mac', action='store_true', help='在终端显示完整 MAC')
    parser.add_argument('--show-ap', action='store_true', help='外部热点模式下显示临时热点名及密码')
    args = parser.parse_args()
    if not 1 <= args.window <= 300:
        parser.error('窗口须为 1 到 300 秒')
    try:
        return run(args)
    except KeyboardInterrupt:
        print('已停止等待。若已下发配置，请在 Agent 中核对最终状态。', file=sys.stderr)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        print('配对未确认。', exc, file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
