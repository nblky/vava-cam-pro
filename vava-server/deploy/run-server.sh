#!/bin/sh
# Shared native/container launcher. Secrets are file paths, never CLI values.
set -eu
umask 077
server_bin="${VAVA_SERVER_BIN:-/usr/local/bin/vava-server}"
server_root="${VAVA_DATA_DIR:-/var/lib/vava-server}"
mode="${VAVA_MODE:-remote}"
keys_file="${VAVA_DEVICE_KEYS:-/etc/vava-server/devices.keys}"
bootstrap="${VAVA_ADMIN_PASSWORD_FILE:-}"
web_bind="${VAVA_WEB_BIND:-127.0.0.1}"
cert="${VAVA_WEB_CERT:-}"
key="${VAVA_WEB_KEY:-}"
ffmpeg="${VAVA_FFMPEG:-/usr/bin/ffmpeg}"
keyring="${VAVA_FILE_KEYRING:-$server_root/record-keys}"
case "$mode" in
  local)
    set -- --local --camera-bind "${VAVA_CAMERA_BIND:-0.0.0.0}" \
      --control-port "${VAVA_CONTROL_PORT:-16154}" --media-port "${VAVA_MEDIA_PORT:-18154}" \
      --alive-port "${VAVA_ALIVE_PORT:-20154}" --record-max-mb "${VAVA_RECORD_MAX_MB:-4096}" \
      --time-offset-seconds "${VAVA_TIME_OFFSET_SECONDS:-0}"
    [ -z "${VAVA_CAMERA_STATE_DIR:-}" ] || set -- "$@" --camera-state-dir "$VAVA_CAMERA_STATE_DIR"
    [ -z "${VAVA_RTSP_PORT:-}" ] || set -- "$@" --rtsp-bind 127.0.0.1 --rtsp-port "$VAVA_RTSP_PORT"
    ;;
  remote)
    [ -r "$keys_file" ] || { echo 'Missing device key registry; provision the server first.' >&2; exit 1; }
    set -- --keys "$keys_file" --bind "${VAVA_UDP_BIND:-0.0.0.0}" --port "${VAVA_UDP_PORT:-3731}"
    ;;
  *) echo 'VAVA_MODE must be local or remote.' >&2; exit 1 ;;
esac
[ -z "$cert$key" ] || { [ -r "$cert" ] && [ -r "$key" ]; } || { echo 'Both TLS certificate and key must be readable.' >&2; exit 1; }
case "$web_bind" in 127.0.0.1) ;; *) [ -n "$cert" ] || { echo 'A non-loopback Web listener requires a TLS certificate and key.' >&2; exit 1; } ;; esac
mkdir -p "$server_root/state" "${VAVA_FILE_DIR:-$server_root/recordings}"
if [ "$mode" = local ] && [ ! -e "$keyring" ]; then
  if [ -e "$server_root/state/tasks.sqlite3" ]; then
    echo 'Existing installation has no archive keyring. Restore it from backup.' >&2; exit 1
  fi
  "$server_bin" --storage-key-create "$keyring" > /dev/null
fi
set -- "$@" --state-dir "$server_root/state" \
  --file-dir "${VAVA_FILE_DIR:-$server_root/recordings}" --file-keyring "$keyring" \
  --file-quota-mb "${VAVA_FILE_QUOTA_MB:-10240}" \
  --live-transcode "${VAVA_LIVE_TRANSCODE:-1}" \
  --web-bind "$web_bind" --web-port "${VAVA_WEB_PORT:-8080}" \
  --web-dir "${VAVA_WEB_DIR:-/usr/local/share/vava-server/web}"
if [ "$mode" != local ]; then
  set -- "$@" --nvr-dir "${VAVA_NVR_DIR:-$server_root/nvr-recordings}" \
    --nvr-quota-mb "${VAVA_NVR_QUOTA_MB:-5120}"
fi
[ -z "$bootstrap" ] || set -- "$@" --web-admin-password-file "$bootstrap"
[ -z "${VAVA_INGRESS_SECRET_FILE:-}" ] || set -- "$@" --web-ingress-secret "$VAVA_INGRESS_SECRET_FILE"
if [ -x "$ffmpeg" ]; then
  set -- "$@" --media-ffmpeg "$ffmpeg"
else
  echo 'FFmpeg is not executable; Web media conversion is unavailable.' >&2
fi
[ -z "$cert" ] || set -- "$@" --web-cert "$cert" --web-key "$key"
[ -z "${VAVA_WEB_ORIGIN:-}" ] || set -- "$@" --web-origin "$VAVA_WEB_ORIGIN"
exec "$server_bin" "$@"
