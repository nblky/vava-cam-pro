"""Compare HS03 battery readings with stock lookup tables, without waking cameras."""
import argparse
import datetime
import hashlib
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parents[2]


def read_curves():
    profiles = ROOT/'HS03原厂线刷/主程序'
    stock = zlib.decompress((profiles/'HS03-1.4.0.54.bin').read_bytes()[16:], 31)
    custom = zlib.decompress((profiles/'HS03-L5.bin').read_bytes()[16:], 31)
    if hashlib.sha256(stock).hexdigest() != 'eb1e59ccccb412cbe6daa65e118a5d55e4417d77b4982e9c06a29ccd9dae0e23':
        raise SystemExit('原厂样本不匹配，不能使用固定地址。')
    for start,end in [(0x1d658,0x1df3c), (0x20da8,0x20ed0), (0x21498,0x21558),
                      (0x2d96c,0x2d98c), (0x2f674,0x30c10), (0x4f83f0,0x4f8a68)]:
        if stock[start:end] != custom[start:end]:
            raise SystemExit(f'L5 与原厂在 {start:#x} 起的区域不同，请重新核对。')
    return [struct.unpack_from('<101H',stock,offset) for offset in (0x4f8408,0x4f866c)]


def lookup(curve, voltage, discharge=False):
    """Only the lookup stage: excludes previous percentage, lock and full flag."""
    if voltage <= curve[0]:
        return 0
    if discharge:
        for low,high in [(10,14),(16,24),(36,44),(61,69)]:
            if curve[low] <= voltage <= curve[high]:
                return high
    # First match matters: 4197 appears at indices 83 through 97.
    for index,value in enumerate(curve):
        if voltage <= value:
            return index if voltage == value else index-1
    return 100


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mac',action='store_true',help='只读本机服务缓存')
    args = parser.parse_args()
    charge,discharge = read_curves()
    print('原厂和 L5 的电量处理、心跳字段和曲线区一致。以下仅为查表结果，不是容量测量。')
    print('常温放电平台：', '，'.join(f'{discharge[a]}–{discharge[b]} → {b}%'
          for a,b in [(10,14),(16,24),(36,44),(61,69)]))
    v = 3848
    print(f'供电切换示例：原值 {v}，先按常温放电查得 {lookup(discharge,v,True)}%，'
          f'按充电查得 {lookup(charge,v)}%。')
    if not args.mac:
        return
    import local_mac
    for camera in local_mac.status()['devices']:
        print('摄像头',camera['slot']+1,local_mac.power_status(camera))
        for sample in camera.get('battery_samples',[]):
            if sample.get('power_raw')!=1 or not sample.get('voltage_raw'):
                continue
            t = datetime.datetime.fromtimestamp(sample['at_ms']/1000)
            v = sample['voltage_raw']
            print(f"  {t:%m-%d %H:%M:%S} 外接电源，报告 {sample['percent']}%，"
                  f"电压原值 {v}，温度原值 {sample['temperature_raw']}，充电表 {lookup(charge,v)}%")


if __name__=='__main__':
    main()
