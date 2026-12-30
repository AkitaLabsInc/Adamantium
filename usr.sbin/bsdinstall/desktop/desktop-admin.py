#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""PolicyKit entry point for the desktop's explicitly allowed operations."""

import os
import re
import sys


CTL = "/usr/local/sbin/desktopctl"
CONTROL = "/usr/local/sbin/adamantiumctl"
AKITALABS = "/usr/local/libexec/freebsd-desktop/akitalabs.py"
WAIS_SETUP = "/usr/local/sbin/akita-wais-setup"
HT150CTL = "/usr/local/sbin/ht150ctl"
INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")
NODE = re.compile(r"ubt[0-9]+hci")
PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
VM_NAME = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]{0,254}")
MONITOR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
MONITOR_BUS = re.compile(r"iic[0-9]{1,5}")
JAIL_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}")
JAIL_JID = re.compile(r"[1-9][0-9]{0,9}")
ZFS_NEW = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,62}")
ZFS_COMPONENT = re.compile(r"[A-Za-z0-9_.: %\-]{1,255}")
ZFS_POOL = re.compile(r"[A-Za-z][A-Za-z0-9_.: \-]{0,238}")
ZFS_MAX_NAME = 256
ZFS_MAX_DEPTH = 50
ZFS_RESERVED_POOLS = frozenset(("mirror", "raidz", "draid", "anymirror", "anyraid"))
AKITA_APPS = frozenset(("wais", "ospreyvr", "supermodem", "decepticon", "t150"))
AKITA_WAIS_ACTIONS = frozenset(("enable", "disable", "start", "stop"))
AKITA_T150_PRESETS = frozenset(("sim", "arcade", "street", "offroad", "rally", "drift", "truck"))
AKITA_T150_SETTINGS = (
    ("range", 270, 1080),
    ("gain", 0, 65535),
    ("autocenter", 0, 65535),
    ("enable_autocenter", 0, 1),
    ("spring_level", 0, 100),
    ("damper_level", 0, 100),
)
AKITA_DECIMAL = re.compile(r"0|[1-9][0-9]{0,5}")


def vm_name(value):
    return VM_NAME.fullmatch(value) is not None and value not in (".", "..")


def jail_name(value):
    return JAIL_NAME.fullmatch(value) is not None and not value.isdigit()


def zfs_pool(value):
    return (ZFS_POOL.fullmatch(value) is not None and
            value not in ZFS_RESERVED_POOLS)


def zfs_dataset(value):
    if not 1 <= len(value) < ZFS_MAX_NAME:
        return False
    parts = value.split("/")
    if len(parts) > ZFS_MAX_DEPTH or not zfs_pool(parts[0]):
        return False
    return all(ZFS_COMPONENT.fullmatch(part) is not None and part not in (".", "..")
               for part in parts[1:])


def zfs_snapshot(value):
    if len(value) >= ZFS_MAX_NAME or value.count("@") != 1:
        return False
    dataset, name = value.split("@")
    return (zfs_dataset(dataset) and ZFS_COMPONENT.fullmatch(name) is not None and
            name not in (".", ".."))


def zfs_operation(args):
    if args == ["control", "zfs", "status"]:
        return True
    if len(args) == 5 and args[:2] == ["control", "zfs"] and args[2] in ("backup", "restore"):
        target = args[4]
        return (zfs_snapshot(args[3]) and zfs_dataset(target) and "/" in target and
                ZFS_NEW.fullmatch(target.rsplit("/", 1)[1]) is not None)
    if len(args) == 5 and args[:3] == ["control", "zfs", "snapshot-create"]:
        return zfs_dataset(args[3]) and ZFS_NEW.fullmatch(args[4]) is not None
    if len(args) == 5 and args[:3] == ["control", "zfs", "dataset-create"]:
        return zfs_dataset(args[3]) and ZFS_NEW.fullmatch(args[4]) is not None
    if len(args) == 4 and args[:3] == ["control", "zfs", "snapshot-destroy"]:
        return zfs_snapshot(args[3])
    if len(args) == 4 and args[:3] == ["control", "zfs", "snapshot-rollback"]:
        return zfs_snapshot(args[3])
    if len(args) == 4 and args[:3] == ["control", "zfs", "dataset-destroy"]:
        return zfs_dataset(args[3])
    if len(args) == 4 and args[:3] == ["control", "zfs", "scrub-start"]:
        return zfs_pool(args[3])
    if len(args) == 4 and args[:3] == ["control", "zfs", "scrub-stop"]:
        return zfs_pool(args[3])
    if len(args) == 4 and args[:3] == ["control", "zfs", "clear"]:
        return zfs_pool(args[3])
    return False


def akita_operation(args):
    if not args or args[0] != "akita":
        return False
    if len(args) == 3 and args[1] == "wais-web" and args[2] in ("start", "stop"):
        return args
    if len(args) == 3 and args[1] == "wais" and args[2] in AKITA_WAIS_ACTIONS:
        return args
    if len(args) == 3 and args[1] in ("install", "uninstall") and args[2] in AKITA_APPS:
        return args
    if (len(args) == 4 and args[1] == "t150-test" and
            re.fullmatch(r"[0-9]", args[2]) and args[3] in ("on", "off")):
        return args
    if (len(args) == 4 and args[1] == "t150-preset" and
            re.fullmatch(r"[0-9]", args[2]) and args[3] in AKITA_T150_PRESETS):
        return args
    if len(args) != 3 + len(AKITA_T150_SETTINGS) or args[1] != "t150-apply":
        return False
    if re.fullmatch(r"[0-9]", args[2]) is None:
        return False
    for value, (name, low, high) in zip(args[3:], AKITA_T150_SETTINGS):
        if AKITA_DECIMAL.fullmatch(value) is None:
            return False
        if not low <= int(value) <= high:
            return False
    return args


def operation(args):
    if args and args[0] == "akita":
        allowed = akita_operation(args)
        if allowed:
            return allowed
        raise ValueError("Unsupported desktop operation")
    if args in (["control", "inventory"], ["control", "update", "status"]):
        return args
    if zfs_operation(args):
        return args
    if (len(args) == 4 and args[:3] == ["control", "plan", "--guest"]
            and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args[3])):
        return args
    if (len(args) == 6 and args[:3] == ["control", "plan", "--cores"] and
            args[4] == "--memory-mib" and re.fullmatch(r"[1-9][0-9]{0,3}", args[3]) and
            re.fullmatch(r"[1-9][0-9]{0,9}", args[5])):
        return args
    if (len(args) in (4, 5) and args[:2] == ["network", "vpn"]
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", args[3])
            and ((len(args) == 4 and args[2] in ("connect", "disconnect", "remove", "edit"))
                 or (len(args) == 5 and args[2] in ("save", "replace") and args[4] in ("wireguard", "openvpn")))):
        return args
    if args == ["network", "dns"]:
        return args
    if args in (["network", "tor", "system", "on"], ["network", "tor", "system", "off"]):
        return args
    if (len(args) == 5 and args[:3] == ["network", "tor", "vm"] and
            vm_name(args[3]) and args[4] in ("enable", "disable")):
        return args
    if (len(args) in (3, 4) and args[:2] == ["network", "mullvad"] and
            ((len(args) == 3 and args[2] in ("login", "logout", "connect", "disconnect", "reconnect"))
             or (len(args) == 4 and args[2] in ("lockdown", "auto-connect", "daemon") and
                 args[3] in ("on", "off")))):
        return args
    if (len(args) in (3, 4) and args[:2] == ["network", "tailscale"] and
            ((len(args) == 3 and args[2] in ("install", "login", "logout", "connect", "disconnect"))
             or (len(args) == 4 and args[2] == "daemon" and args[3] in ("on", "off")))):
        return args
    if (len(args) == 3 and args[0] == "network" and args[1] in ("enable-wifi", "ipv4", "mtu")
            and re.fullmatch(r"[a-z][a-z0-9]{0,13}[0-9]", args[2])):
        return args
    if args in (["sleep"], ["hibernate"]):
        return [args[0], "--guests"]
    if args in (["sleep-status"], ["sleep-recover"], ["wake-report"], ["wake-recover"], ["updates"]):
        return args
    if len(args) == 3 and args[0] == "wifi" and args[1] in ("scan", "scan6", "reconnect", "recover", "capabilities"):
        if INTERFACE.fullmatch(args[2]):
            return args
    if (len(args) == 3 and args[0] == "wifi" and
            args[1] in ("nearby", "saved", "join", "connect", "forget", "access-points", "roam") and
            re.fullmatch(r"wlan[0-9]{1,11}", args[2])):
        return args
    if len(args) == 2 and args[0] == "ble-status" and NODE.fullmatch(args[1]):
        return args
    if len(args) == 3 and args[0] == "ble-scan" and NODE.fullmatch(args[1]) and args[2] in ("auto", "legacy", "extended", "coded"):
        return args
    if len(args) == 3 and args[0] == "ble-link" and NODE.fullmatch(args[1]) and re.fullmatch(r"[0-9]{1,4}", args[2]):
        if int(args[2]) <= 0xeff:
            return args
    if len(args) == 2 and args[0] == "hibernate-storage" and PROVIDER.fullmatch(args[1]):
        return args
    if args in (["hibernate-test", "sector"], ["hibernate-test", "image"]):
        return args
    if len(args) == 3 and args[0] == "monitor":
        if args[1] == "identify" and MONITOR_BUS.fullmatch(args[2]):
            return args
        if MONITOR_NAME.fullmatch(args[1]) and args[2] in ("status", "host", "guest"):
            return args
    if (len(args) == 3 and args[0] == "vm-agent" and vm_name(args[1]) and
            args[2] in ("ping", "info", "shutdown", "reboot")):
        return args
    if len(args) == 2 and args[0] == "vm-recover" and vm_name(args[1]):
        return args
    if (args and args[0] == "vm-stop" and len(args) in (2, 3) and vm_name(args[1]) and
            (len(args) == 2 or args[2] in ("graceful", "force"))):
        return args
    if len(args) == 2 and args[0] in ("vm", "vm-start", "vm-check", "vm-log") and vm_name(args[1]):
        return args
    if (len(args) == 3 and args[0] == "jail" and args[1] == "start" and
            jail_name(args[2])):
        return args
    if (len(args) == 4 and args[0] == "jail" and args[1] == "stop" and
            jail_name(args[2]) and JAIL_JID.fullmatch(args[3])):
        return args
    raise ValueError("Unsupported desktop operation")


def main():
    try:
        args = operation(sys.argv[1:])
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 64
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        print("Run this helper through the local desktop authorization agent", file=sys.stderr)
        return 1
    os.chdir("/")
    program = CTL
    if args[0] == "control":
        program = CONTROL
        args = args[1:]
    elif args[0] == "akita":
        kind = args[1]
        if kind == "wais":
            program = WAIS_SETUP
            args = args[2:]
        elif kind == "wais-web":
            program = "/usr/local/etc/rc.d/akita_wais_web"
            args = ["one" + args[2]]
        elif kind in ("install", "uninstall"):
            program = "/usr/local/bin/python3"
            args = ["-I", AKITALABS, "--root-helper", kind, args[2]]
        elif kind == "t150-test":
            program = HT150CTL
            args = [args[2], "test", args[3]]
        elif kind == "t150-preset":
            program = HT150CTL
            args = [args[2], "preset", args[3]]
        elif kind == "t150-apply":
            program = "/usr/local/bin/python3"
            args = ["-I", AKITALABS, "--root-helper", "t150-apply", *args[2:]]
    elif args[0] == "network":
        program = "/usr/local/bin/python3"
        args = ["-I", "/usr/local/libexec/freebsd-desktop/networksettings.py", *args[1:]]
    environment = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
                   "HOME": "/root", "USER": "root", "LOGNAME": "root", "LC_ALL": "C"}
    os.execve(program, [program, *args], environment)


if __name__ == "__main__":
    sys.exit(main())
