#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Check the Eva prerequisites on an installed Adamantium Workstation or Core
# image. Run as root on the installed system. The catalog check reads the
# signed Ports catalog and may need network access.
set -eu
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin
export PATH

[ "$(uname -s)" = FreeBSD ] && [ "$(id -u)" = 0 ] || exit 77

# The system python3 stays FreeBSD's default Python 3.12.
case "$(/usr/local/bin/python3 --version 2>&1)" in
"Python 3.12."*) ;;
*)
	echo "/usr/local/bin/python3 must remain Python 3.12" >&2
	exit 1
	;;
esac
# Eva's installer requires its own Python 3.14 with sqlite3 and SSL support.
if ! /usr/local/bin/python3.14 -I -c 'import sqlite3, ssl'; then
	echo "/usr/local/bin/python3.14 needs sqlite3 and SSL support" >&2
	exit 1
fi
command -v uv >/dev/null 2>&1 || {
	echo "uv is not on PATH" >&2
	exit 1
}

src=/usr/local/libexec/freebsd-desktop
[ -f "$src/portsapps.py" ] || src=${1:-"$(dirname "$0")/../../../usr.sbin/bsdinstall/desktop"}
# Eva's documented FreeBSD tools must be eligible apps in the signed Ports
# catalog so sudo adam apps install NAME can add them on a fresh box.
python3 -B - "$src" <<'PY'
import sys

sys.path.insert(0, sys.argv[1])
import packageguard as guard
import portsapps

portsapps.PKG, portsapps.REPO = guard.app_source()
try:
    apps = portsapps.catalog()
except ValueError as error:
    sys.exit(str(error))
required = ("git", "curl", "rust", "pkgconf", "libffi", "jpeg-turbo", "libheif",
            "ripgrep", "gmake", "cmake-core", "python314", "py314-sqlite3", "uv")
missing = [name for name in required if name not in apps]
if missing:
    sys.exit("Missing from the signed Ports catalog: " + ", ".join(missing))
PY
echo "Eva prerequisites passed"
