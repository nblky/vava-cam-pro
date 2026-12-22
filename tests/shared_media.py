#!/usr/bin/env python3
"""Decode real shared outputs; exercise the encrypted two-minute NVR path."""
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from continuous_media import fixtures, records

with tempfile.TemporaryDirectory(prefix='vava-shared-') as tmp:
    root = Path(tmp)
    samples = fixtures(root, [0] * 65)
    source = root / 'input'
    source.write_bytes(b''.join(struct.pack('>BBIQI', kind == 8, kind == 1, 1, ms, len(data)) + data
                               for ms, kind, data, _ in samples))
    result = subprocess.run([sys.argv[1], str(source), str(root)], capture_output=True, timeout=180)
    assert result.returncode == 0, result.stderr.decode()
    for name, dimensions in [('0', (1920,1080)), ('1', (1280,720)), ('2', (640,360)), ('late', (1920,1080))]:
        output = records((root / f'profile-{name}.mvl').read_bytes())
        assert output[0][0] == 1 and output[1][0] == 2 and any(kind == 3 for kind, _, _ in output)
        epochs={};configs={}
        for kind,epoch,data in output:
            if kind==1:configs[epoch]=json.loads(data);epochs[epoch]=bytearray()
            elif kind in (2,3):epochs[epoch]+=data
        expected=[dimensions] if name!='late' else [(1920,1080),(1280,720),(640,360)]
        assert [(c['width'],c['height']) for c in configs.values()]==expected,configs
        for epoch,data in epochs.items():
            mp4 = root / f'{name}-{epoch}.mp4'; mp4.write_bytes(data)
            info = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_packets','-select_streams','v','-of','json',str(mp4)], timeout=30))
            assert 'K' in info['packets'][0]['flags']
            result = subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(mp4),'-f','null','-'], capture_output=True, timeout=60)
            assert result.returncode == 0 and not result.stderr, result.stderr.decode()
    index = json.loads((root / 'list.json').read_text())
    assert len(index['records']) >= 2 and any(119000 <= r['duration_ms'] <= 122000 for r in index['records']), index
    assert all(r['encrypted'] and r['state'] == 'committed' for r in index['records'])
    assert not list((root / 'nvr').glob('*.ts'))
    assert not list((root / 'nvr').glob('*.part'))
    print('one upstream, 1080P/720P/360P, cached late join, two-minute encrypted NVR and reader retention passed')
