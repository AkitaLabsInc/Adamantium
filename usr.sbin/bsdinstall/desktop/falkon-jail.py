#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""PolicyKit entry point for a single transient, loopback-only VNET jail."""

import os
from pathlib import Path
import pwd
import re
import signal
import socket
import stat
import subprocess
import sys
import time


SELF = "/usr/local/libexec/freebsd-desktop/falkon-jail"
PATH = "/bin:/usr/bin:/sbin:/usr/sbin:/usr/local/bin"
PAGE = "file:///usr/local/share/adamantium/tor-session.html"
FLAGS = ("--proxy-server=socks5://127.0.0.1:9050 --proxy-bypass-list=<-loopback> "
         '--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE 127.0.0.1" '
         "--disable-quic --dns-prefetch-disable --disable-background-networking "
         "--force-webrtc-ip-handling-policy=disable_non_proxied_udp")


def request(args, caller):
    if not re.fullmatch(r"[1-9][0-9]{0,9}", caller) or len(args) != 3:
        raise ValueError("Launch Falkon over Tor from the desktop.")
    home, display, auth = args
    if (not re.fullmatch(r"/tmp/adamantium-falkon-[a-zA-Z0-9_-]{8,32}", home)
            or not re.fullmatch(r":[0-9]{1,5}(?:\.[0-9]{1,2})?", display)
            or not auth.startswith("/") or len(auth) > 1024):
        raise ValueError("A local X11 or XWayland session is required.")
    # These are data for the unprivileged client. No root file access or
    # command line interpolation of any value supplied by the caller.
    return {"PATH": PATH, "ADAM_UID": caller, "ADAM_HOME": home,
            "ADAM_DISPLAY": display, "ADAM_AUTH": auth}


def jailed():
    return subprocess.check_output(["/sbin/sysctl", "-n", "security.jail.jailed"]).strip() == b"1"


def enter(args):
    env = request(args, os.environ.get("PKEXEC_UID", ""))
    if os.getuid() != 0 or jailed():
        raise ValueError("A host administrator must authorize this operation.")
    os.chdir("/")
    # No host interface, default route, shared listener, persistent jail,
    # jail configuration file or administrator-supplied command.
    os.execve("/usr/sbin/jail", ["jail", "-c", "path=/", "vnet",
                                "command=" + SELF, "--inside"], env)


def inside():
    if os.getuid() != 0 or not jailed():
        raise ValueError("Missing network jail.")
    env = request([os.environ[k] for k in ("ADAM_HOME", "ADAM_DISPLAY", "ADAM_AUTH")],
                  os.environ["ADAM_UID"])
    user = pwd.getpwuid(int(env["ADAM_UID"]))
    if user.pw_uid <= 0 or user.pw_gid <= 0:
        raise ValueError("A non-root desktop account is required.")
    if subprocess.check_output(["/sbin/ifconfig", "-l"]).split() != [b"lo0"]:
        raise ValueError("Unexpected interfaces in the temporary jail.")
    subprocess.run(["/sbin/ifconfig", "lo0", "inet", "127.0.0.1", "up"], check=True)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.umask(0o077)
    home = Path(env["ADAM_HOME"])
    clean = {"PATH": PATH, "LANG": "en_US.UTF-8", "HOME": str(home),
             "USER": user.pw_name, "LOGNAME": user.pw_name,
             "DISPLAY": env["ADAM_DISPLAY"], "XAUTHORITY": env["ADAM_AUTH"],
             "TMPDIR": str(home), "XDG_RUNTIME_DIR": str(home / "run"),
             "QT_QPA_PLATFORM": "xcb", "QTWEBENGINE_CHROMIUM_FLAGS": FLAGS}
    os.execve("/usr/bin/proccontrol", ["proccontrol", "-m", "nonewprivs", "-s", "enable",
                                      SELF, "--run"], clean)


def check_proxy():
    with socket.create_connection(("127.0.0.1", 9050), timeout=2) as stream:
        stream.sendall(b"\x05\x01\x00")
        if stream.recv(2, socket.MSG_WAITALL) != b"\x05\x00":
            raise ValueError("Tor SOCKS5 is unavailable.")


def run():
    if os.getuid() == 0 or not jailed():
        raise ValueError("An unprivileged jail is required.")
    if [name for index, name in socket.if_nameindex()] != ["lo0"]:
        raise ValueError("This network is not isolated.")
    home = Path(os.environ["HOME"])
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The temporary profile must be private.")
    os.chdir(home)
    (home / "run").mkdir(mode=0o700)
    settings = home / ".config/falkon/profiles/Tor"
    settings.mkdir(parents=True)
    # A preconfigured named profile without its version marker triggers
    # Falkon's legacy profile migration and discards its new-tab settings.
    release = subprocess.check_output(["/usr/local/bin/falkon", "--version"],
                                      text=True, timeout=15).strip()
    version = re.fullmatch(r"falkon ([0-9]+(?:\.[0-9]+)+)", release, re.I)
    if not version:
        raise ValueError("Unknown Falkon profile version.")
    (settings / "version").write_text(version[1])
    # Private browsing opens its history database read-only, even on
    # the first launch. Never copy data from the user's ordinary profile.
    (settings / "browsedata.db").touch(mode=0o600)
    (settings / "settings.ini").write_text(
        f"[Web-URL-Settings]\nhomepage={PAGE}\nnewTabUrl={PAGE}\nafterLaunch=1\n")
    # Only Tor's private Unix socket crosses the network boundary. A dead
    # relay or changed browser preference cannot create an external route.
    with subprocess.Popen(["/usr/local/bin/socat", "TCP4-LISTEN:9050,bind=127.0.0.1,fork",
                           "UNIX-CONNECT:" + str(home / "socks")],
                          start_new_session=True) as bridge:
        try:
            for attempt in range(30):
                if bridge.poll() is not None:
                    raise ValueError("Could not start the Tor relay.")
                try:
                    check_proxy()
                    break
                except ConnectionRefusedError:
                    time.sleep(0.1)
            else:
                raise ValueError("The Tor relay is unavailable.")
            return subprocess.run(["/usr/local/bin/dbus-run-session", "--",
                                   "/usr/local/bin/falkon", "--no-remote", "--no-extensions",
                                   "--profile", "Tor", "--private-browsing", PAGE]).returncode
        finally:
            if bridge.poll() is None:
                os.killpg(bridge.pid, signal.SIGTERM)


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    elif sys.argv[1:] == ["--run"]:
        sys.exit(run())
    else:
        enter(sys.argv[1:])
