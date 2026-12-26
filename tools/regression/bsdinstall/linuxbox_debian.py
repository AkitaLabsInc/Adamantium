#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise signed Debian provisioning and apt on a private FreeBSD VNET."""

from pathlib import Path
import shutil

import nested_guest

HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
test ! -e /etc/jail.conf.d/debprobe.conf
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
ifconfig lo0 inet 127.0.0.1 up
for module in linux_common.ko linux64.ko linux.ko; do
    if [ -f "/mnt/$module" ]; then
        sh /mnt/check-module.sh "/boot/kernel/$module" "/mnt/$module"
    fi
done
if [ -f /mnt/linux_common.ko ]; then
    kldload /mnt/linux_common.ko
elif [ -f /mnt/linux64.ko ] || [ -f /mnt/linux.ko ]; then
    kldload -n linux_common
fi
if [ -f /mnt/linux64.ko ]; then
    kldload /mnt/linux64.ko
fi
if [ -f /mnt/linux.ko ]; then
    kldload /mnt/linux.ko
fi
if [ -f /mnt/pkg000.pkg ]; then pkg add -q /mnt/pkg*.pkg; fi
command -v debootstrap >/dev/null && command -v python3 >/dev/null ||
    { echo 'Install debootstrap and python3 or supply their --pkg archives.' >&2; exit 1; }
install -d /usr/local/libexec/freebsd-desktop
install -m 0555 /mnt/linuxbox-net.sh /usr/local/libexec/freebsd-desktop/linuxbox-net
bridge=$(ifconfig bridge create)
ifconfig "$bridge" inet 192.0.2.1/24 up
python3 -u -m http.server 8200 --bind 192.0.2.1 --directory /mnt/debian >/tmp/http.log 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || :; tail -n 6 /tmp/http.log' EXIT
for i in $(jot 20); do
    if nc -z 192.0.2.1 8200; then break; fi
    sleep 0.2
done
export LINUXBOX_MIRROR=http://192.0.2.1:8200
if ! sh /mnt/linuxbox-create.sh debprobe appuser 1200 trixie "$bridge" 192.0.2.2/24 192.0.2.1 >/tmp/bootstrap.log 2>&1; then
    tail -n 25 /tmp/bootstrap.log
    tail -n 16 /var/db/linuxbox/jails/debprobe.incomplete.*/debootstrap/debootstrap.log || :
    exit 1
fi
grep -Ei 'release signature|valid.*signature|base system installed' /tmp/bootstrap.log
conf=/etc/jail.conf.d/debprobe.conf
jail -f "$conf" -c debprobe
test "$(jls -j debprobe vnet)" = new
jexec debprobe /usr/bin/id appuser
jexec debprobe /usr/bin/apt-get -o Acquire::Languages=none update
jexec debprobe /usr/bin/apt-get -y --no-install-recommends install hello
grep -E '^192\.0\.2\.2 .*GET /pool/.*/hello_[^ ]+\.deb HTTP/.* 200 ' /tmp/http.log
jail -f "$conf" -r debprobe
jail -f "$conf" -c debprobe
jexec debprobe /usr/bin/su -s /bin/sh -c 'test "$(id -u)" = 1200 && /usr/bin/hello' appuser
for binary in /mnt/abi-probe-*; do
    if [ ! -f "$binary" ]; then break; fi
    kldload -n linux
    mkdir -p /var/db/linuxbox/jails/debprobe/opt
    echo "Running ${binary##*/} as appuser"
    install -m 0555 "$binary" /var/db/linuxbox/jails/debprobe/opt/abi-probe
    jexec debprobe /usr/bin/su -s /bin/sh -c /opt/abi-probe appuser
done
if [ -d /mnt/apps ]; then
    # Use only user-supplied, redistributable-to-this-VM application files.
    # Never enable a setuid browser helper or relax the browser sandbox.
    root=/var/db/linuxbox/jails/debprobe
    mkdir -p "$root/opt/test"
    cp -R /mnt/apps/. "$root/opt/test/"
    chmod -R a+rX,ug-s "$root/opt/test"
    jexec debprobe /usr/bin/apt-get -y --no-install-recommends install $(cat /mnt/deps) >/tmp/deps.log 2>&1 ||
        { tail -n 24 /tmp/deps.log; exit 1; }
    box() { timeout 40 python3 -B /mnt/linuxbox.py "$@"; }
    box add lab jail debprobe --user appuser --manager apt
    box doctor lab --json --require epoll_eventfd --require pty_ioctl \
        --require shm_fd_transfer --require memfd_seals --require memfd_pread
    box run lab /usr/bin/id -u | grep -x 1200
    box run lab /opt/test/code-tunnel --version
    box run lab /opt/test/nvidia-smi --help > /tmp/smi
    head -1 /tmp/smi
    box run lab /opt/test/msedge/msedge --version
    rc=0
    box run lab /opt/test/msedge/msedge --headless --no-first-run --disable-background-networking \
        --user-data-dir=/home/appuser/edge --dump-dom 'data:text/html,<p>LinuxBox-rendered</p>' >/tmp/dom 2>&1 || rc=$?
    head -c 750 /tmp/dom
    echo
    if test "$rc" = 0 && grep -q 'LinuxBox-rendered' /tmp/dom; then
        echo 'LINUXBOX_BROWSER rendered'
    else
        echo "LINUXBOX_BROWSER unavailable rc=$rc"
    fi
fi
read -r peer tag </var/run/linuxbox/debprobe.net
jail -f "$conf" -r debprobe
test ! -e /var/run/linuxbox/debprobe.net
if ifconfig "$peer" >/dev/null 2>&1; then exit 1; fi
ifconfig "$bridge" destroy
echo 'Debian bootstrap, VNET apt, user execution and restart passed'
"""


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--mirror", type=Path, required=True, help="signed trixie mirror with minbase and hello")
    parser.add_argument("--pkg", type=Path, action="append", default=[],
                        help="supply debootstrap and python3 packages for a minimal host")
    parser.add_argument("--apps", type=Path,
                        help="private lab folder with code-tunnel, nvidia-smi and msedge/")
    parser.add_argument("--linux-common", type=Path, help="matching test linux_common.ko")
    parser.add_argument("--linux64", type=Path, help="matching test linux64.ko for the disposable host")
    parser.add_argument("--linux32", type=Path, help="matching test linux.ko for the disposable host")
    parser.add_argument("--abi-probe", "--memfd-probe", type=Path, action="append", default=[],
                        help="static Linux test executable, repeat for both ABIs")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(Path(__file__).with_name("check-module.sh"), payload / "check-module.sh")
    if args.linux_common:
        shutil.copyfile(args.linux_common, payload / "linux_common.ko")
    if args.linux64:
        shutil.copyfile(args.linux64, payload / "linux64.ko")
    if args.linux32:
        shutil.copyfile(args.linux32, payload / "linux.ko")
    for index, src in enumerate(args.abi_probe):
        shutil.copyfile(src, payload / f"abi-probe-{index}")
    for index, src in enumerate(args.pkg):
        shutil.copyfile(src, payload / f"pkg{index:03}.pkg")
    for tool in ("linuxbox-net.sh", "linuxbox-create.sh"):
        shutil.copyfile(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop" / tool, payload / tool)
    if args.apps:
        desktop = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
        for name in ("linuxbox.py", "linuxbox_apps.py", "linuxbox_diagnostics.py"):
            shutil.copyfile(desktop / name, payload / name)
        apps = payload / "apps"
        apps.mkdir()
        for name in ("code-tunnel", "nvidia-smi"):
            shutil.copyfile(args.apps / name, apps / name)
            (apps / name).chmod(0o755)
        shutil.copytree(args.apps / "msedge", apps / "msedge", symlinks=True,
                        ignore=shutil.ignore_patterns("msedge-sandbox"))
        (payload / "deps").write_text(
            "python3 libstdc++6 libglib2.0-0t64 libnss3 libatk1.0-0t64 libatk-bridge2.0-0t64 "
            "libdbus-1-3 libcups2t64 libexpat1 libxcb1 libxkbcommon0 libasound2t64 libgbm1 "
            "libx11-6 libxext6 libcairo2 libpango-1.0-0 libudev1 libxcomposite1 libxdamage1 "
            "libxfixes3 libxrandr2 libatspi2.0-0t64 libvulkan1 libxshmfence1 libdrm2 "
            "libxkbfile1 fonts-liberation libfontconfig1 libxss1 libx11-xcb1\n")
    shutil.copytree(args.mirror, payload / "debian", symlinks=True)
    nested_guest.run(args)


if __name__ == "__main__":
    main()
