#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Build, check and install the private Workstation media's optional apps."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

PREFIX = Path("/usr/local")
CACHE = PREFIX / "share/adamantium/akita"
RECEIPTS = Path("/var/db/adamantium-akita")
PYTHON = "/usr/local/bin/python3"
ABI = "FreeBSD:16:amd64"
KERNEL = 1600033
ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
       "HOME": "/root", "LC_ALL": "C.UTF-8", "PIP_CONFIG_FILE": "/dev/null",
       "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INDEX": "1",
       "PIP_NO_CACHE_DIR": "1", "PYTHONDONTWRITEBYTECODE": "1"}
REQUIRED = {
    "wais": {"install.py", "bundle.json", "config.example.json",
             "INSTALL.txt", "THIRD_PARTY_NOTICES.txt"},
    "ospreyvr": {"ospreyvr", "ospreyvr-app.py", "source.tar.gz"},
    "supermodem": set(),
    "decepticon": {"AreiosDecepticon"},
    "t150": {"ht150.ko", "ht150ctl", "ht150.conf", "source.tar.gz"},
}
WHEELS = {"wais": ("akita_wais-", "rns-"), "supermodem": ("akita_supermodem-",)}
TARGETS = {
    "wais": (PREFIX / "lib/akita-wais", PREFIX / "sbin/akita-wais-setup",
             PREFIX / "etc/rc.d/akita_wais_web"),
    "ospreyvr": (PREFIX / "bin/ospreyvr", PREFIX / "bin/ospreyvr-desktop",
                 PREFIX / "share/ospreyvr/ospreyvr-app.py"),
    "supermodem": (PREFIX / "share/akita-supermodem/venv", PREFIX / "bin/akita-supermodem"),
    "decepticon": (PREFIX / "share/AreiosDecepticon/AreiosDecepticon",),
    "t150": (Path("/boot/modules/ht150.ko"), PREFIX / "sbin/ht150ctl",
             PREFIX / "etc/devd/ht150.conf"),
}
OSPREY = """#!/bin/sh
export OSPREYVR_HOST=/usr/local/bin/ospreyvr
export OSPREYVR_ICON=/usr/local/share/icons/hicolor/scalable/apps/akita-ospreyvr.svg
export OSPREYVR_LAUNCHER=/usr/local/bin/ospreyvr-desktop
exec /usr/local/bin/python3 -I /usr/local/share/ospreyvr/ospreyvr-app.py "$@"
"""
WAIS_WEB = """#!/bin/sh
# PROVIDE: akita_wais_web
# REQUIRE: NETWORKING
# KEYWORD: shutdown
. /etc/rc.subr
name=akita_wais_web
rcvar=akita_wais_web_enable
load_rc_config "$name"
: "${akita_wais_web_enable:=NO}"
pidfile=/var/run/akita_wais_web.pid
command=/usr/sbin/daemon
command_args="-f -P $pidfile -u _akitawais /usr/local/lib/akita-wais/akita-wais web --host 127.0.0.1 --port 5000"
run_rc_command "$1"
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def protected(path):
    """Never use a symlink or a directory writable by other accounts as root."""
    for item in (path, *path.parents):
        mode = item.lstat()
        if mode.st_uid or mode.st_mode & 0o022 or stat.S_ISLNK(mode.st_mode):
            raise ValueError(f"Unprotected system path: {item}")


def check_names(app, files):
    if app not in REQUIRED or not isinstance(files, dict):
        raise ValueError("Unsupported Akita Labs application")
    if not (REQUIRED[app] | {"LICENSE"}) <= files.keys():
        raise ValueError(f"Incomplete {app} payload")
    for name, checksum in files.items():
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", name)
                or not isinstance(checksum, str)
                or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            raise ValueError(f"Invalid {app} file or checksum")
    for prefix in WHEELS.get(app, ()):
        if sum(n.startswith(prefix) and n.endswith(".whl") for n in files) != 1:
            raise ValueError(f"Expected one {prefix} wheel")


def index(root, system=False):
    path = root / "manifest.json"
    if system:
        protected(path)
    if root.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Missing Akita Labs manifest")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(doc, dict) or doc.get("format") != 1 or doc.get("abi") != ABI
            or doc.get("kernel") != KERNEL or not isinstance(doc.get("apps"), dict)
            or doc["apps"].keys() != REQUIRED.keys()):
        raise ValueError("Incompatible Akita Labs media")
    for app, files in doc["apps"].items():
        check_names(app, files)
    return doc["apps"]


def verify(root, app=None, system=False):
    apps = index(root, system)
    if app is None and {p.name for p in root.iterdir()} != {*apps, "manifest.json"}:
        raise ValueError("Unexpected Akita Labs payload")
    if app is not None and app not in apps:
        raise ValueError("Unknown Akita Labs application")
    for key in (apps if app is None else (app,)):
        folder = root / key
        if (folder.is_symlink() or not folder.is_dir()
                or {p.name for p in folder.iterdir()} != apps[key].keys()):
            raise ValueError(f"Unexpected files in {key}")
        for filename, expected in apps[key].items():
            path = folder / filename
            if system:
                protected(path)
            if path.is_symlink() or not path.is_file() or digest(path) != expected:
                raise ValueError(f"Invalid file or checksum: {key}/{filename}")
    return apps


def verify_publisher(root):
    """Inspect release inputs after verification, without changing installed media."""
    import zipfile

    def check(label, data):
        if b"akitaengineering.com" in data.lower():
            raise ValueError(f"Outdated Akita Labs contact in {label}")

    for app in REQUIRED:
        for path in (root / app).iterdir():
            label = f"{app}/{path.name}"
            if path.suffix == ".whl":
                if path.name.startswith("akita_"):
                    with zipfile.ZipFile(path) as wheel:
                        for member in wheel.infolist():
                            check(f"{label}/{member.filename}", wheel.read(member))
            elif path.name != "source.tar.gz":
                data = path.read_bytes()
                check(label, data)
                # Retain the executable name and format identifiers for existing users.
                if app == "decepticon" and path.name == "AreiosDecepticon":
                    for value in (b"Akita Decepticon", b"Akita Labs Inc.", b"info@akitalabs.ca"):
                        if value not in data:
                            raise ValueError("Rebuild the Akita Decepticon reader with current publisher details")


def available():
    try:
        return {app for app in index(CACHE, system=True) if (CACHE / app).is_dir()}
    except (OSError, ValueError):
        return set()


def run(*args, env=ENV):
    result = subprocess.run(args, env=env, cwd="/", stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace")
    if result.returncode:
        raise ValueError(result.stdout.strip()[-600:] or f"{args[0]} failed")
    return result.stdout.strip()


def write(path, content, mode):
    with path.open("xb") as stream:
        stream.write(content)
        os.fchmod(stream.fileno(), mode)


def deploy(app):
    folder = CACHE / app
    targets = TARGETS[app]
    if app == "wais":
        run(PYTHON, "-I", folder / "install.py", "install",
            env=dict(ENV, PIP_FIND_LINKS=str(folder)))
        write(targets[2], WAIS_WEB.encode(), 0o555)
    elif app == "supermodem":
        venv, command = targets
        run(PYTHON, "-I", "-m", "venv", "--system-site-packages", "--without-pip", venv)
        run(venv / "bin/python", "-I", "-m", "pip", "install", "--no-index",
            "--ignore-installed", "--no-deps", *sorted(folder.glob("*.whl")))
        run(venv / "bin/python", "-I", "-c", "import akita_supermodem.server, uvicorn")
        command.symlink_to(venv / "bin/akita-supermodem")
        run(command, "--help")
    elif app == "ospreyvr":
        host, launcher, ui = targets
        write(host, (folder / "ospreyvr").read_bytes(), 0o555)
        write(ui, (folder / ui.name).read_bytes(), 0o444)
        write(launcher, OSPREY.encode(), 0o555)
        run(host, "--version")
    elif app == "decepticon":
        write(targets[0], (folder / targets[0].name).read_bytes(), 0o555)
    elif app == "t150":
        if run("/sbin/sysctl", "-n", "kern.osreldate") != str(KERNEL):
            raise ValueError("T150 requires the kernel shipped with this image")
        if run("/sbin/sysctl", "-n", "hw.usb.usbhid.enable") != "1":
            raise ValueError("Enable hw.usb.usbhid.enable in loader.conf and reboot first")
        for path in targets:
            write(path, (folder / path.name).read_bytes(), 0o555 if path.name == "ht150ctl" else 0o444)
        run("/usr/sbin/sysrc", "kld_list+=ht150")


def remove_files(app):
    for path in reversed(TARGETS[app]):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def managed(app):
    return app in REQUIRED and (RECEIPTS / app).is_file()


def ensure_folder(path):
    if not os.path.lexists(path):
        ensure_folder(path.parent)
        path.mkdir()
    protected(path)


def change(app, installing):
    if app not in REQUIRED:
        raise ValueError("Unknown Akita Labs application")
    if not sys.platform.startswith("freebsd") or os.geteuid():
        raise PermissionError("Run as administrator on Adamantium")
    os.umask(0o022)
    ensure_folder(RECEIPTS)
    with (RECEIPTS / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = RECEIPTS / app
        if not installing:
            protected(receipt)
            for path in TARGETS[app]:
                protected(path.parent)
            if app == "wais":
                web = TARGETS[app][2]
                if web.exists() and Path("/var/run/akita_wais_web.pid").is_file():
                    run(web, "onestop")
                run(TARGETS[app][1], "uninstall")
            elif app == "t150":
                run("/usr/sbin/sysrc", "kld_list-=ht150")
            remove_files(app)
            receipt.unlink()
            return
        verify(CACHE, app, system=True)
        if (os.uname().machine != "amd64" or not os.uname().release.startswith("16.")
                or sys.version_info[:2] != (3, 12)):
            raise ValueError("These apps require the Workstation FreeBSD 16 amd64 runtime")
        for path in (*TARGETS[app], receipt):
            ensure_folder(path.parent)
            if os.path.lexists(path):
                raise ValueError(f"Already installed or occupied: {path}")
        if app == "wais" and os.path.lexists(PREFIX / "etc/rc.d/akita_wais"):
            raise ValueError("Existing WAIS service found")
        write(receipt, b"1\n", 0o644)
        try:
            deploy(app)
        except Exception:
            remove_files(app)
            receipt.unlink()
            raise


if __name__ == "__main__":
    if sys.argv[1:] != ["verify"]:
        sys.exit("Usage: akitaoffline.py verify")
    try:
        verify(CACHE, system=True)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
