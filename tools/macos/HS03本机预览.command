#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
/usr/bin/python3 -B ../local_mac.py start
if [[ "${1:-}" == "--check" ]]; then
    exec ffmpeg -v error -rtsp_transport tcp -timeout 17000000 -i rtsp://127.0.0.1:18554/camera/0/1 -frames:v 10 -f null -
fi
exec ffplay -loglevel error -rtsp_transport tcp -timeout 17000000 -window_title 'HS03 · 本机预览' -autoexit rtsp://127.0.0.1:18554/camera/0/1
