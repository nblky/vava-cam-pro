"""Mac USB gate for the portable installer. No cached sessions or fixed port."""
import datetime as dt
import plistlib
import re
import subprocess as sp


def stamp():
    return dt.datetime.now().astimezone().isoformat(timespec='milliseconds')


def current():
    raw = sp.check_output(['/usr/sbin/ioreg', '-p', 'IOUSB', '-n', 'HiUSBBurn', '-r', '-a'])
    try:
        devices = plistlib.loads(raw) if raw.strip() else []
    except plistlib.InvalidFileException as exc:
        raise ValueError('无法读取 Mac USB 设备信息') from exc
    if devices == []:
        return None
    if not isinstance(devices, list) or len(devices) != 1 or not isinstance(devices[0], dict):
        raise ValueError('无法确认唯一的下载设备。请只连接一台相机。')
    dev = devices[0]
    expected = {'idVendor': 0x12d1, 'idProduct': 0xd001, 'bcdDevice': 0x100,
                'USB Product Name': 'HiUSBBurn', 'USB Vendor Name': 'Hislicon',
                'kUSBCurrentConfiguration': 1, 'USBSpeed': 3}
    for key, value in expected.items():
        if dev.get(key) != value:
            raise ValueError('下载设备属性不符：' + key)
    identity = {key: dev.get(key) for key in ('sessionID', 'IORegistryEntryID', 'locationID')}
    if not all(type(value) is int and value > 0 for value in identity.values()):
        raise ValueError('无法确认下载设备的 USB 位置或会话')
    return identity


def _check_events(events, install):
    # watch checks the descriptor and the complete libusb port chain before ACK.
    # Ignore descriptive lines only; reject extra transitions, skips and errors.
    steps = iter(event for event in events if not re.match(
        r'0 target=|[12] (?:device=|config=|endpoint=|start_in=greeting$)', event))

    def take(pattern):
        match = re.fullmatch(pattern, next(steps, ''))
        if not match:
            raise ValueError('未确认唯一稳定的下载握手。请断开相机，重新运行并等候短接提示。')
        return match

    take('0 ready')
    bus = take(r'1 attached bus=(\d+) address=\d+ preexisting=0')[1]
    take('1 hiudc3_hs_layout=match')
    take('1 phase=first passive=1')
    if install and any(s.startswith('1 phase=stable_single ') for s in events):
        take(rf'1 phase=stable_single observed_ms=[7-9]\d\d port={bus}-[1-9]\d*(?:\.[1-9]\d*){{0,7}}')
        active = 1
    else:
        take(r'1 left observed_ms=\d+ preexisting=0')
        take(rf'2 attached bus={bus} address=\d+ preexisting=0')
        take('2 hiudc3_hs_layout=match')
        take(r'2 phase=second gap_ms=\d+')
        active = 2
    take(f'{active} start_attempt=1')
    take(rf'{active} start_reply=ACK bytes=2 elapsed_ms=\d+')
    take(f'{active} second_result=present_at_6s')
    take(f'{active} still_present')
    take(f'0 end arrivals={active} start_attempts=1')
    if next(steps, None) is not None:
        raise ValueError('下载握手后发现额外的 USB 事件，已停止。')


def paired_session(work, log, wait_seconds=1800, *, install=True):
    if current() is not None:
        raise ValueError('已有下载设备。请先断开相机，重新运行并等候短接提示。')
    log('正在启动监听，请暂时不要短接上电。')
    events = []
    dev = None
    cmd = [work/'watch', str(wait_seconds), '--probe-install' if install else '--probe-second']
    with sp.Popen(cmd, stdout=sp.PIPE, text=True) as watch:
        try:
            for line in watch.stdout:
                line = line.strip()
                log(line)
                event = line.partition(' session=')[2]
                events.append(event)
                if 'preexisting=1' in event:
                    raise ValueError('监听前已有下载设备，请先断开相机并重新运行。')
                if event == '0 ready':
                    log('现在请重新短接 ID 和 GND 上电一次，随后保持 USB 连接。')
                if re.fullmatch(r'[12] start_reply=ACK bytes=2 elapsed_ms=\d+', event):
                    log('已收到下载握手应答，请立即松开 ID 与 GND，保持 USB 连接和供电。')
                    dev = current()
        except BaseException:
            watch.terminate()
            raise
    if watch.returncode:
        raise ValueError('USB 监听程序异常退出。')
    _check_events(events, install)
    if dev is None or dev != current():
        raise ValueError('下载握手后 USB 设备、端口或会话发生变化，已停止。')
    return dev
