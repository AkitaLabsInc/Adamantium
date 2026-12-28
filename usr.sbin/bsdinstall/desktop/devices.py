#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Workstation device defaults and read-only System Settings status."""

import grp
import os
from pathlib import Path
import re
import subprocess
import sys


LOCAL = Path("/usr/local")
DEV = Path("/dev")
RUN = Path("/var/run")
ETC = Path("/etc")
SYSRC = "/usr/sbin/sysrc"

# The package ships example SSH and SFTP advertisements. Use Avahi to
# discover local printers without advertising this computer or its queues.
DISCOVERY = """[server]
use-ipv4=yes
use-ipv6=yes
[wide-area]
enable-wide-area=no
[publish]
disable-publishing=yes
[reflector]
enable-reflector=no
"""

# PTP still cameras use libgphoto2 and a USB control endpoint. Restrict the
# grant to that interface class on an attached host-side USB device. The
# printer and webcam ports install their own devd rules for other classes.
PTP = """notify 100 {
    match "system" "USB";
    match "subsystem" "INTERFACE";
    match "type" "ATTACH";
    match "mode" "host";
    match "intclass" "0x06";
    match "intsubclass" "0x01";
    match "intprotocol" "0x01";
    match "cdev" "ugen[0-9]+[.][0-9]+";
    action "/usr/bin/chgrp video /dev/$cdev && /bin/chmod g+rw /dev/$cdev";
};
"""


def stock(path):
    sample = path.with_name(path.name + ".sample")
    return (not path.is_symlink() and not sample.is_symlink() and path.is_file()
            and sample.is_file() and path.read_bytes() == sample.read_bytes())


def local_cups(directory):
    config = directory / "cupsd.conf"
    if not stock(config) or not stock(directory / "cups-files.conf"):
        return False
    endpoints = set()
    for line in config.read_text().splitlines():
        fields = line.split("#", 1)[0].strip().split()
        if not fields:
            continue
        if fields[0].lower() in ("port", "sslport", "ssllisten", "include"):
            return False
        if fields[0].lower() == "listen":
            endpoints.add(" ".join(fields[1:]))
    return endpoints == {"localhost:631", "/var/run/cups/cups.sock"}


def default_file(path, content):
    """Keep administrator changes on subsequent applications."""
    if path.parent.is_symlink() or path.is_symlink():
        return False
    path.parent.mkdir(mode=0o755, exist_ok=True)
    try:
        with path.open("x") as stream:
            stream.write(content)
    except FileExistsError:
        return path.is_file() and path.read_text(errors="replace") == content
    return True


def unset(variable):
    return subprocess.run([SYSRC, "-qc", variable], check=False).returncode == 1


def cups_runtime():
    """Prepare the stock scheduler directory before its first start."""
    directory = RUN / "cups"
    if RUN.is_symlink() or directory.is_symlink():
        return
    directory.mkdir(mode=0o755, exist_ok=True)
    # CUPS can fail to change ownership on a directory opened with O_PATH.
    # The package also creates certs. Never change its contents or permissions.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (info.st_uid == info.st_gid == 0 and info.st_mode & 0o7777 == 0o755
                and set(os.listdir(fd)) <= {"certs"}):
            os.fchown(fd, 0, grp.getgrnam("cups").gr_gid)
    finally:
        os.close(fd)


def configure():
    """Apply defaults in the installer's target, without starting daemons."""
    settings = []
    etc = LOCAL / "etc"
    cups = etc / "cups"
    if (etc / "rc.d/cupsd").is_file() and unset("cupsd_enable") and local_cups(cups):
        # Never activate an administrator's custom print server implicitly.
        cups_runtime()
        settings.append("cupsd_enable=YES")
    if ((etc / "rc.d/avahi-daemon").is_file() and unset("avahi_daemon_enable")
            and unset("avahi_daemon_flags") and stock(etc / "avahi/avahi-daemon.conf")
            and default_file(etc / "adamantium/avahi-discovery.conf", DISCOVERY)):
        settings.extend(["avahi_daemon_flags=-D -f /usr/local/etc/adamantium/avahi-discovery.conf",
                         "avahi_daemon_enable=YES"])
    if (etc / "rc.d/webcamd").is_file() and unset("webcamd_enable"):
        # webcamd loads cuse on demand and creates mode 0660 video nodes.
        # Existing desktop accounts already have the video group.
        if unset("webcamd_group"):
            settings.append("webcamd_group=video")
        settings.append("webcamd_enable=YES")
    if (LOCAL / "share/applications/kcm_kamera.desktop").is_file():
        default_file(ETC / "devd/adamantium-ptp.conf", PTP)
    if (LOCAL / "sbin/mount.exfat-fuse").is_file() or (LOCAL / "bin/ntfs-3g").is_file():
        # bsdisks is D-Bus activated. Keep its normal polkit checks for mount
        # and eject, and leave automatic mounting to the user's Plasma KCM.
        settings.append("kld_list+=fusefs")
    if settings:
        subprocess.run([SYSRC, *settings], check=True)


def printing_status():
    binary = LOCAL / "bin/lpstat"
    if not binary.is_file():
        return "Printing support is missing. Install the Workstation device packages.", []
    sock = RUN / "cups/cups.sock"
    if not sock.is_socket():
        return "Local printing is offline. Check the cupsd service.", []
    # Ask only the local scheduler. Do not enumerate remote printers on
    # each settings refresh or include users, job titles and device URIs.
    try:
        result = subprocess.run([str(binary), "-h", str(sock), "-r", "-p"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={"LC_ALL": "C"}, timeout=3, text=True,
                                errors="replace", check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "The local print service did not respond.", []
    lines = result.stdout.splitlines()
    if "scheduler is running" not in lines:
        return "Local printing is offline. Check the cupsd service.", []
    # The print queue viewer accepts the name as one positional argument.
    # Exclude options, paths, control characters and CUPS instances.
    names = sorted({match[1] for line in lines
                    if (match := re.match(r"^printer ([A-Za-z0-9_][A-Za-z0-9_.-]{0,126}) ", line))})
    count = len(names)
    queues = "1 queue" if count == 1 else f"{count} queues"
    discovery = "on" if (RUN / "avahi-daemon/socket").is_socket() else "off"
    return f"Local printing available · {queues} · Network discovery {discovery}", names


def camera_status():
    nodes = [node for node in DEV.glob("video*")
             if re.fullmatch(r"video[0-9]+", node.name) and node.is_char_device()]
    if nodes:
        usable = any(os.access(node, os.R_OK | os.W_OK) for node in nodes)
        status = "Video input available" if usable else "Check video device permissions"
    elif (LOCAL / "sbin/webcamd").is_file():
        status = "No webcam detected"
    else:
        status = "Webcam support missing"
    if (LOCAL / "share/applications/kcm_kamera.desktop").is_file():
        return status + " · Digital camera settings available"
    return status + " · Digital camera support missing"


def media_status():
    service = LOCAL / "share/dbus-1/system-services/org.freedesktop.UDisks2.service"
    if not service.is_file() or not (LOCAL / "bin/bsdisks").is_file():
        return "Removable media support is missing. Check bsdisks."
    if not (RUN / "dbus/system_bus_socket").is_socket():
        return "The system D-Bus service is offline."
    formats = ["FAT"]
    if (DEV / "fuse").is_char_device():
        if (LOCAL / "sbin/mount.exfat-fuse").is_file():
            formats.append("exFAT")
        if (LOCAL / "bin/ntfs-3g").is_file():
            formats.append("NTFS")
    return "Mount or eject in Disks & Devices · " + ", ".join(formats)


def inventory():
    result = {"queues": []}
    try:
        result["printing"], result["queues"] = printing_status()
    except OSError:
        result["printing"] = "Printing information unavailable"
    for key, probe in (("cameras", camera_status), ("media", media_status)):
        try:
            result[key] = probe()
        except OSError:
            result[key] = "Device information unavailable"
    return result


if __name__ == "__main__":
    if (sys.argv[1:] != ["--configure"] or os.geteuid()
            or not sys.platform.startswith("freebsd")):
        raise SystemExit("Run devices.py --configure as root on Adamantium")
    configure()
