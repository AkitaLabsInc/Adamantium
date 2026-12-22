#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""PolicyKit entry point for the desktop's explicitly allowed operations."""

import os
import re
import sys


CTL = "/usr/local/sbin/desktopctl"
CONTROL = "/usr/local/sbin/adamantiumctl"
INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")
NODE = re.compile(r"ubt[0-9]+hci")
PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def operation(args):
    if args in (["control", "inventory"], ["control", "update", "status"]):
        return args
    if (len(args) == 4 and args[:3] == ["control", "plan", "--guest"]
            and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args[3])):
        return args
    if (len(args) == 6 and args[:3] == ["control", "plan", "--cores"] and
            args[4] == "--memory-mib" and re.fullmatch(r"[1-9][0-9]{0,3}", args[3]) and
            re.fullmatch(r"[1-9][0-9]{0,9}", args[5])):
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
    environment = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
                   "HOME": "/root", "USER": "root", "LOGNAME": "root", "LC_ALL": "C"}
    os.execve(program, [program, *args], environment)


if __name__ == "__main__":
    sys.exit(main())
