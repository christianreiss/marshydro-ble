#!/bin/sh
# Test the actual hand-over state with a fresh user directory on loopback.
set -eu
cd "$(dirname "$0")/.."
(cd dist && sha256sum -c SHA256SUMS)
commit=$(git rev-parse --verify 'HEAD^{commit}')

bwrap --die-with-parent --unshare-net --unshare-pid \
    --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind-try /lib64 /lib64 \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind-try /etc/alternatives /etc/alternatives \
    --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
    --ro-bind "$PWD/dist" /package --tmpfs /tmp --dev /dev --proc /proc \
    --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp/user \
    --setenv LC_ALL C.UTF-8 --setenv GIT_CONFIG_NOSYSTEM 1 --chdir /tmp \
    -- sh -eu -c '
        mkdir -m 700 /tmp/user
        python3 -c "
import errno, socket
with socket.socket() as sock:
    sock.bind((\"127.0.0.1\", 0))
for family, address in ((socket.AF_INET, \"192.0.2.1\"), (socket.AF_INET6, \"2001:db8::1\")):
    try:
        with socket.socket(family) as sock:
            sock.settimeout(1)
            error = sock.connect_ex((address, 443))
    except OSError as exc:
        error = exc.errno
    if error not in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EAFNOSUPPORT):
        raise SystemExit(f\"Unexpected external network path: {address}, errno={error}\")
print(\"Loopback reachable, external IPv4 and IPv6 test networks without a route.\")
"
        git clone --quiet /package/icontrol.bundle checkout
        test "$(git -C checkout rev-parse HEAD)" = "$1"
        test "$(git -C checkout branch --show-current)" = main
        git -C checkout fsck --full
        tar -xzf /package/icontrol-source.tar.gz
        diff -qr --exclude=.git checkout icontrol
        cd checkout
        python3 -I -S tools/check.py
        test -z "$(git status --porcelain --untracked-files=all)"
    ' sh "$commit"
