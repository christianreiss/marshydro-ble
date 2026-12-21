#!/usr/bin/env bash
# Connect an already set-up Android emulator to the own Pi adapter hci0.
set -eu

usage() {
    echo "Usage: $0 [--dry-run | --execute] [--no-window] SSH-TARGET AVD" >&2
}

execute=false
window=()
case ${1:-} in
    --execute) execute=true; shift ;;
    --dry-run) shift ;;
    --help|-h) usage; exit 0 ;;
esac
if [[ ${1:-} == --no-window ]]; then window=(-no-window); shift; fi
if [[ $# != 2 || ! $1 =~ ^([a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ||
      ! $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]]; then usage; exit 2; fi
pi=$1
avd=$2
if [[ $execute == false ]]; then
    printf 'Preview: connect AVD %s to hci0 on %s for at most 30 minutes.\n' "$avd" "$pi"
    exit 0
fi

emulator=${ANDROID_EMULATOR:-emulator}
for program in "$emulator" bumble-hci-bridge ssh ss timeout; do
    command -v "$program" >/dev/null || { echo "Program missing: $program" >&2; exit 2; }
done
avds=$("$emulator" -list-avds)
grep -Fxq -- "$avd" <<<"$avds" || { echo "AVD missing: $avd" >&2; exit 2; }
listeners=$(ss -H -ltn '( sport = :18877 or sport = :5584 or sport = :5585 )')
[[ -z $listeners ]] || { echo 'Local emulator or radio port already in use.' >&2; exit 2; }

umask 077
work=$(mktemp -d /tmp/icontrol-radio.XXXXXXXX)
tag=${work##*/}
remote=(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5
        -o ServerAliveInterval=10 -o ServerAliveCountMax=2)
children=()
cleanup() {
    trap - EXIT
    for child in "${children[@]}"; do kill "$child" 2>/dev/null || :; done
    "${remote[@]}" "$pi" sh -s -- "$tag" <<'PI' || echo 'Releasing the Pi over SSH failed. The radio reservation expires on the Pi itself.' >&2
unit=icontrol-emulator-hci0.service
if [ "$(systemctl show "$unit" -p Description --value)" = "$1" ]; then systemctl stop "$unit"; fi
PI
    for child in "${children[@]}"; do wait "$child" 2>/dev/null || :; done
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

"${remote[@]}" "$pi" sh -s -- "$tag" <<'PI'
set -eu
export LC_ALL=C
test -x /opt/icontrol/btproxy || { echo '/opt/icontrol/btproxy is missing on the Pi.' >&2; exit 2; }
settings=$(btmgmt --index 0 info)
echo "$settings" | grep 'current settings:' | grep -qw powered || { echo 'hci0 must be powered on.' >&2; exit 2; }
connections=$(btmgmt --index 0 con)
test -z "$connections" || { echo 'hci0 has an existing connection.' >&2; exit 2; }
address=$(echo "$settings" | awk '$1 == "addr" { print $2 }')
test -n "$address" && bluetoothctl show "$address" | grep -q 'Discovering: no' || { echo 'Check the adapter state or scan on hci0.' >&2; exit 2; }
systemd-run --quiet --collect --service-type=exec --unit=icontrol-emulator-hci0 --description="$1" \
    -p RuntimeDirectory=icontrol-emulator-hci0 -p RuntimeDirectoryMode=0700 -p UMask=0077 \
    -p RuntimeMaxSec=30min -p 'ExecStartPre=/usr/bin/btmgmt --index 0 power off' \
    -p 'ExecStopPost=/usr/bin/btmgmt --index 0 power on' \
    /opt/icontrol/btproxy --unix=/run/icontrol-emulator-hci0/hci.sock --index 0
PI

"${remote[@]}" -N -o ExitOnForwardFailure=yes \
    -L "$work/hci.sock:/run/icontrol-emulator-hci0/hci.sock" "$pi" &
tunnel=$!
children+=("$tunnel")
for ((i=0; i<100; i++)); do
    [[ -S $work/hci.sock ]] && break
    kill -0 "$tunnel" 2>/dev/null || { echo 'SSH tunnel ended.' >&2; exit 2; }
    sleep .1
done
[[ -S $work/hci.sock ]] || { echo 'Local SSH socket is missing.' >&2; exit 2; }
BUMBLE_LOGLEVEL=WARNING XDG_RUNTIME_DIR="$work" bumble-hci-bridge 'android-netsim:127.0.0.1:18877,mode=controller,instance=38' \
    "unix:$work/hci.sock" &
bridge=$!
children+=("$bridge")
for ((i=0; i<100; i++)); do
    ss -H -ltnp 'sport = :18877' | grep -q "pid=$bridge," && break
    kill -0 "$bridge" 2>/dev/null || { echo 'Bumble radio bridge ended.' >&2; exit 2; }
    sleep .1
done
ss -H -ltnp 'sport = :18877' | grep -q "pid=$bridge," || { echo 'Bumble is not listening on the expected port.' >&2; exit 2; }
printf 'Pi radio ready. ADB target emulator-5584. To stop, close the emulator window or press Ctrl+C.\n'
timeout --kill-after=10s 30m "$emulator" -avd "$avd" -port 5584 \
    -packet-streamer-endpoint 127.0.0.1:18877 -no-snapshot -no-audio -no-boot-anim \
    -gpu software -memory 3072 -cores 2 "${window[@]}" &
children+=("$!")
if command -v adb >/dev/null; then
    device=(adb -s emulator-5584)
    for ((i=0; i<100; i++)); do
        if [[ $("${device[@]}" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]]; then
            current=$("${device[@]}" emu avd name | head -n 1 | tr -d '\r')
            [[ $current == "$avd" ]] || { echo 'Unexpected AVD on the selected ADB port.' >&2; exit 2; }
            "${device[@]}" shell svc bluetooth enable
            if "${device[@]}" shell pm path com.marspro.meizhi | grep -q '^package:'; then
                "${device[@]}" shell am start -n com.marspro.meizhi/.MainActivity ||
                    echo 'Open MarsPro in the emulator if needed.' >&2
            fi
            break
        fi
        kill -0 "${children[-1]}" "$bridge" "$tunnel" 2>/dev/null || break
        sleep 1
    done
fi
wait -n "${children[@]}"
