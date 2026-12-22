#!/usr/bin/python3
"""Optional Linux vava-agent --ap-helper for a dedicated, preconfigured radio."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

# Do not guess a Wi-Fi interface or change the home network. The local operator
# provisions this separate radio and bridge before enabling the helper.
RADIO = 'hs03pair0'
BRIDGE = 'br-hs03'
ROOT = Path('/run/vava-hs03-pair')
CONFIG = ROOT/'hostapd.conf'
UNIT = 'vava-hs03-pair.service'


def execute(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=5,
                          env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL':'C'}).stdout.strip()


def unit_loaded():
    units = execute('systemctl','list-units','--all','--plain','--no-legend','--no-pager',UNIT)
    return any(line.split()[:1] == [UNIT] for line in units.splitlines())


def close():
    if not CONFIG.exists():
        return
    if unit_loaded():
        execute('systemctl','stop',UNIT)
    CONFIG.unlink(missing_ok=True)


def check_interfaces():
    def interface(name):
        devices = json.loads(execute('ip','-j','address','show','dev',name))
        if len(devices)!=1 or devices[0]['ifname']!=name:
            raise ValueError('interface')
        return devices[0]
    bridge = interface(BRIDGE)
    if not (Path('/sys/class/net')/BRIDGE/'bridge').is_dir() or 'UP' not in bridge['flags']:
        raise ValueError('bridge')
    if not any(a.get('local')=='172.26.168.1' and a.get('prefixlen') in (16,24) for a in bridge['addr_info']):
        raise ValueError('address')
    radio = interface(RADIO)
    if radio.get('master') not in (None,BRIDGE) or any(a.get('scope')!='link' for a in radio.get('addr_info',[])):
        raise ValueError('dedicated Wi-Fi interface required')


def open_ap(ssid,key):
    if not re.fullmatch(r'VAPair-[A-Za-z0-9]{8}',ssid) or not re.fullmatch(r'[A-Za-z0-9]{8}',key):
        raise ValueError('invalid temporary AP settings')
    check_interfaces()
    if unit_loaded():
        raise RuntimeError('dedicated unit busy')
    with CONFIG.open('x',encoding='ascii') as config:
        config.write(f'interface={RADIO}\nbridge={BRIDGE}\ndriver=nl80211\nctrl_interface={ROOT}/control\n'
                     f'hw_mode=g\nchannel=6\nssid={ssid}\nauth_algs=1\nwpa=2\nwpa_key_mgmt=WPA-PSK\n'
                     f'rsn_pairwise=CCMP\nwpa_passphrase={key}\nap_isolate=1\n')
    try:
        execute('systemd-run','--quiet','--collect','--service-type=exec','--unit='+UNIT,
                '--property=RuntimeMaxSec=330s','--property=TimeoutStopSec=4s','/usr/sbin/hostapd',str(CONFIG))
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            if (ROOT/'control'/RADIO).exists():
                status = execute('hostapd_cli','-p',str(ROOT/'control'),'-i',RADIO,'status').splitlines()
                if 'state=ENABLED' in status and 'ssid[0]='+ssid in status:
                    return
            time.sleep(.15)
        raise RuntimeError('temporary AP did not start')
    except Exception:
        close()
        raise


def main():
    if os.geteuid()!=0 or sys.argv[1:] not in (['open'],['close']):
        return 2
    os.umask(0o077)
    ROOT.mkdir(mode=0o700,exist_ok=True)
    info=ROOT.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o077:
        return 2
    if sys.argv[1]=='close':
        close()
    else:
        open_ap(sys.stdin.readline(32).rstrip('\n'),sys.stdin.readline(32).rstrip('\n'))
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        print('HS03 temporary AP operation failed. Check the dedicated radio, bridge and unit.',file=sys.stderr)
        sys.exit(1)
