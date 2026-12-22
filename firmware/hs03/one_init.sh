#!/bin/sh
export PATH=/bin
umask 077
profile='@PROFILE@'
park() { while :; do sleep 60; done; }
stop() { echo "HS03-ONE error=$1"; park; }
mount -t devtmpfs devtmpfs /dev || exit 1
mount -t proc proc /proc || exit 1
mount -t sysfs sysfs /sys || exit 1
# Keep kernel console text out of the binary backup stream on ttyGS0.
echo 0 >/proc/sys/kernel/printk || exit 1
exec 0<>/dev/ttyGS0 1>&0 2>/dev/console
stty raw -echo clocal min 1 time 0 || stop tty
sleep 2
echo
[ "$(cat /sys/class/mtd/mtd0/name)" = hs03-root ] || stop mtd
[ "$(cat /sys/class/mtd/mtd0/size)" = 4718592 ] || stop layout
sha256sum -c /payload.sha256 >/dev/null || stop payload
insmod /hs03_update.ko || stop module
[ -c /dev/hs03-update ] || stop device
echo "HS03-ONE profile=$profile"
IFS= read -r -t 60 request || stop timeout
token=${request#BEGIN }
[ "$request" = "BEGIN $token" ] && [ "${#token}" -eq 32 ] || stop session
case "$token" in *[!0123456789abcdef]*) stop session;; esac
echo "HS03-ONE backup=$token"
IFS= read -r -t 60 request || stop timeout
[ "$request" = "READ $token" ] || stop session
/install backup || stop backup

# Wait for two verified files on the Mac. Only digests travel back over USB.
read -r -t 180 cmd key before after map_before map_after plan extra || stop timeout
[ "$cmd" = CHECK ] && [ "$key" = "$token" ] && [ -z "$extra" ] || stop session
for digest in "$before" "$after" "$map_before" "$map_after" "$plan"; do
    [ "${#digest}" -eq 64 ] || stop digest
    case "$digest" in *[!0-9a-f]*) stop digest;; esac
done
check_file() {
    sum=$(sha256sum "$1") || stop readback
    [ "${sum%% *}" = "$2" ] || stop "$3"
}
audit() {
    for pass in 1 2; do
        sum=$(sha256sum /dev/hs03-update) || stop readback
        [ "${sum%% *}" = "$2" ] || stop flash_mismatch
        echo "HS03-ONE $1=$pass sha256=$2"
    done
}
/install plan >/checked.plan || stop plan
check_file /checked.plan "$plan" plan_mismatch
check_file /dev/mtd0 "$map_before" mapped_mismatch
echo 'HS03-ONE mapped_root=verified'
audit before "$before"
echo "HS03-ONE ready=$after"
IFS= read -r -t 60 request || stop timeout
[ "$request" = "INSTALL $token $after" ] || stop cancelled
/install write || stop program
audit after "$after"
check_file /dev/mtd0 "$map_after" mapped_mismatch
echo "HS03-ONE complete=$after"
park
