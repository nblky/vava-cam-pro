#!/usr/bin/env python3
"""Export a clean, self-contained HA application repository; never read runtime data."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
APP_FILES = ('config.yaml', 'Dockerfile', 'run.py', 'ingress.py', 'DOCS.md', 'CHANGELOG.md', 'requirements.txt')
SOURCE_DIRS = ('shared', 'myvava-sdk', 'third_party', 'vava-server', 'vava-station')
SUFFIXES = {'.c', '.h', '.cmake', '.txt', '.js', '.html', '.css', '.sh', '.md', '.in'}


def export(destination):
    destination = destination.resolve()
    # Refuse overwrites, including nested export outputs inside the source allowlist.
    if destination.exists() or any((ROOT/name) == destination or (ROOT/name) in destination.parents for name in SOURCE_DIRS):
        raise ValueError('Output must be a new directory outside source trees')
    app = destination/'vava-home'
    app.mkdir(parents=True)
    for name in APP_FILES:
        shutil.copy2(ROOT/'home-assistant/app'/name, app/name)
    (destination/'repository.yaml').write_text('name: VAVA Home applications\nurl: https://github.com/nblky/vava-cam-pro\nmaintainer: nblky\n')
    source = app/'source'; source.mkdir()
    shutil.copy2(ROOT/'CMakeLists.txt', source/'CMakeLists.txt')
    archive = ROOT/'myvava-sdk/vendor/libcoap-4.3.5b.tar.gz'
    if hashlib.sha256(archive.read_bytes()).hexdigest() != 'a7df2e2d688f0dd21511cd6351cc97fc7cf083ea1958b125582159967787dd24':
        raise ValueError('Pinned libcoap archive checksum mismatch')
    for name in SOURCE_DIRS:
        for path in sorted((ROOT/name).rglob('*')):
            if not path.is_file() or path.is_symlink() or any(part.startswith('.') for part in path.relative_to(ROOT).parts):
                continue
            if path != archive and path.suffix not in SUFFIXES and path.name not in ('CMakeLists.txt', 'LICENSE', 'COPYING'):
                continue
            # OpenWrt packages/tests/lab artifacts do not belong to the Server image context.
            relative = path.relative_to(ROOT)
            if {'openwrt', '__pycache__', 'deploy', 'build'} & set(relative.parts):
                if relative.as_posix() != 'vava-server/deploy/run-server.sh':
                    continue
            target = source/relative; target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    manifest = {p.relative_to(destination).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(destination.rglob('*')) if p.is_file()}
    (destination/'SOURCE_MANIFEST.json').write_text(json.dumps(manifest, indent=2)+'\n')
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--integration', action='store_true', help='Export the separate Marketplace/HACS integration repository')
    args = parser.parse_args()
    try:
        if args.integration:
            destination = args.destination.resolve()
            if destination.exists() or destination == ROOT or ROOT/'home-assistant' in destination.parents:
                raise ValueError('Output must be a new directory outside integration source')
            shutil.copytree(ROOT/'home-assistant/integration', destination,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
            app = destination
        else:
            app = export(args.destination)
    except (ValueError, OSError) as error:
        parser.exit(1, str(error)+'\n')
    print(json.dumps({'application': str(app), 'secrets_exported': False, 'published': False}))


if __name__ == '__main__':
    main()
