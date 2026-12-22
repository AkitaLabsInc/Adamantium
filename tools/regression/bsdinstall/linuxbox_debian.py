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
pkg add -q /mnt/pkg*.pkg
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
    parser.add_argument("--pkg", type=Path, action="append", required=True,
                        help="FreeBSD debootstrap and python3 packages in dependency order")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    for index, src in enumerate(args.pkg):
        shutil.copyfile(src, payload / f"pkg{index:03}.pkg")
    for tool in ("linuxbox-net.sh", "linuxbox-create.sh"):
        shutil.copyfile(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop" / tool, payload / tool)
    shutil.copytree(args.mirror, payload / "debian", symlinks=True)
    nested_guest.run(args)


if __name__ == "__main__":
    main()
