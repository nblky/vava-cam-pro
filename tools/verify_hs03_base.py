#!/usr/bin/env python3
"""Read the original HS03 station and camera images without executing either."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


STATION = '6266dedd2180a3baa4e0443e54389c88311ee4183277243a782a853fcf76f197'
CAMERA = 'eb1e59ccccb412cbe6daa65e118a5d55e4417d77b4982e9c06a29ccd9dae0e23'


def load(path, digest, base):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'{path.name} does not match the documented SHA-256')
    # All MIPS addresses used here are in the first PT_LOAD of this exact ELF,
    # virtual address 0x400000 at offset 0. The camera is a flat ARM image.
    return lambda address: struct.unpack_from('<I', data, address - base)[0]


def inspect(base_path, camera_path):
    mips = load(base_path, STATION, 0x400000)
    arm = load(camera_path, CAMERA, 0x40000000)

    def imm(address):
        return mips(address) & 0xffff

    def movw(address):
        word = arm(address)
        return ((word >> 4) & 0xf000) | (word & 0xfff)

    def bl_target(address):
        # A32 BL uses a signed imm24 scaled by 4 relative to PC+8.
        offset = (arm(address) & 0xffffff) ^ 0x800000
        return hex(address + 8 + (offset - 0x800000) * 4)

    # UDP first sends before entering its retry loop. The low half of the
    # interval is added in the first sendto call's MIPS delay slot.
    udp_us = (imm(0x41d050) << 16) + imm(0x41d074)
    poll_us = (imm(0x42a698) << 16) | imm(0x42a6a0)
    polls = imm(0x42a688)
    until = imm(0x42a6c8)
    return {
        'station': {
            'presence_expiry_s': imm(0x411a90),
            'offline_notification_s': imm(0x411b1c),
            'battery_warning_below': imm(0x44ebac),
            'battery_latch_below': imm(0x44ebd0),
            'battery_latch_initial': imm(0x42306c),
            'pir_first_report_equals': imm(0x44f764),
            'udp_wake_port': imm(0x41cfac),
            'udp_wake_max_sends': 1 + imm(0x41d06c),
            'udp_wake_interval_ms': udp_us // 1000,
            'tcp_wake_max_sends': len(range(1, min(until, polls + 1), 2)),
            'wake_wait_ms': polls * poll_us // 1000,
            'sleep_request': imm(0x42ad78),
            'sleep_close_delay_s': imm(0x42af70),
            'video_header_gap_s': imm(0x450a88),
            'gap_command': imm(0x428434),
            'gap_handler': hex((mips(0x450ac8) & 0x03ffffff) << 2),
        },
        'camera': {
            'keepalive_ms': movw(0x4001f188),
            'retry_ms': movw(0x4001f190),
            'max_retries': arm(0x4001f1a8) & 0xff,
            'payload_length': arm(0x4001f174) & 0xff,
            'rebuild_count_limit': arm(0x400248e0) & 0xff,
            'live_thread_call': bl_target(0x40024924),
            'mcu_reboot_call': bl_target(0x40025394),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('station', type=Path, help='Ppcs_vava from the station filesystem')
    parser.add_argument('camera', type=Path, help='camera application.decompressed.bin')
    args = parser.parse_args()
    try:
        result = inspect(args.station, args.camera)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
