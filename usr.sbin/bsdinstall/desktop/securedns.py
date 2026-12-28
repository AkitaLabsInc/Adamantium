# SPDX-License-Identifier: BSD-2-Clause
"""Exclusive loopback resolver for the desktop's opt-in DoH and DoT modes."""

import os
from pathlib import Path
import re
import subprocess
import time

from vpnsettings import atomic


PROVIDERS = {
    "quad9": ("dns.quad9.net", "dns.quad9.net", "9.9.9.9", "149.112.112.112"),
    "cloudflare": ("cloudflare-dns.com", "one.one.one.one", "1.1.1.1", "1.0.0.1"),
    "google": ("dns.google", "dns.google", "8.8.8.8", "8.8.4.4"),
}
CONFIG = Path("/usr/local/etc/adamantium/secure-dns.yml")
SERVICE = Path("/etc/rc.conf.d/blocky")
LOCAL_SERVICE = Path("/usr/local/etc/rc.conf.d/blocky")
RESOLV = Path("/etc/resolv.conf")
BLOCKY = Path("/usr/local/sbin/blocky")
MARKER = "# Adamantium encrypted DNS\n"
RC = MARKER + f'blocky_config="{CONFIG}"\nblocky_enable="YES"\n'
EXCLUSIVE = MARKER + 'name_servers="127.0.0.1"\nresolv_conf_local_only="YES"\n'


def config(mode, provider):
    if mode not in ("dot", "doh") or provider not in PROVIDERS:
        raise ValueError("Choose DoH or DoT and a supported provider.")
    https, tls, first, second = PROVIDERS[provider]
    url = f"https://{https}/dns-query" if mode == "doh" else f"tcp-tls:{tls}:853"
    return f"""{MARKER}log:
  level: warn
queryLog:
  ignore:
    clients: ["127.0.0.1"]
ports:
  dns: 127.0.0.1:53
upstreams:
  init:
    strategy: fast
  groups:
    default:
      - {url}
bootstrapDns:
  - upstream: {url}
    ips: [{first}, {second}]
"""


def read(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Keep the existing administrator-managed DNS configuration.")
    return path.read_text() if path.exists() else None


def settings():
    content = read(CONFIG)
    if content is not None:
        for provider in PROVIDERS:
            for mode in ("doh", "dot"):
                if content == config(mode, provider):
                    return mode, provider
        raise ValueError("An administrator has modified the encrypted DNS configuration.")
    return "", ""


def inventory(read_command, manual, managed):
    try:
        mode, provider = settings()
        if mode:
            if not managed or read(SERVICE) != RC:
                return "custom", "", False
            # The rc script creates a root-only pidfile. The unprivileged
            # settings panel can check the actual listener without reading it.
            sockets = read_command("/usr/bin/sockstat", "-4l", "-p", "53") or ""
            running = any(len(fields) >= 6 and fields[1] == "blocky" and
                          fields[5] == "127.0.0.1:53"
                          for fields in map(str.split, sockets.splitlines()))
            return mode, provider, running
    except (OSError, ValueError):
        return "custom", "", False
    return ("manual" if manual else "automatic"), "", False


def ready(run):
    # Require a live answer through the encrypted upstream before changing
    # system DNS. This never queries the DHCP servers as a fallback.
    for _ in range(4):
        try:
            run("/usr/sbin/service", "blocky", "onestatus")
            result = run("/usr/bin/drill", "@127.0.0.1", "example.org", "A", timeout=4)
            if "rcode: NOERROR" in result and re.search(r"ANSWER: [1-9]", result):
                return
        except (ValueError, subprocess.TimeoutExpired):
            pass
        time.sleep(0.4)
    raise ValueError("No reply via encrypted DNS. Check the connection, provider and system clock.")


def switch(net, values):
    mode = values[0] if values else "automatic"
    secure = mode in ("doh", "dot")
    if secure:
        if len(values) != 2:
            raise ValueError("Select an encrypted DNS provider.")
        content = config(*values)
    elif mode == "automatic" and len(values) == 1:
        values = []
    elif mode == "manual":
        values = values[1:]
        if not values:
            raise ValueError("Specify a DNS server or choose automatic DNS.")
    if not secure and not CONFIG.exists() and not CONFIG.is_symlink():
        return net.configure_dns(values)
    if secure and not os.access(BLOCKY, os.X_OK):
        raise ValueError("Encrypted DNS requires the Workstation Blocky package.")
    was_secure, _ = settings()
    old = {path: read(path) for path in (CONFIG, SERVICE, net.RESOLVER)}
    if (old[SERVICE] != (RC if was_secure else None) or LOCAL_SERVICE.exists() or
            LOCAL_SERVICE.is_symlink() or (was_secure and old[net.RESOLVER] != EXCLUSIVE)):
        raise ValueError("Keep the existing administrator-managed resolver configuration.")
    if not was_secure:
        if (old[net.RESOLVER] is not None and not re.fullmatch(
                re.escape(net.DNS_HEADER) + 'name_servers="[0-9a-fA-F:. ]+"\n', old[net.RESOLVER])):
            raise ValueError("Keep the existing administrator-managed /etc/resolvconf.conf.")
        if any(net.rc(key) for key in ("blocky_enable", "blocky_config", "blocky_flags", "blocky_user")):
            raise ValueError("An administrator has already configured Blocky.")
        if net.run("/usr/bin/sockstat", "-46l", "-p", "53").splitlines()[1:]:
            raise ValueError("A DNS service is already listening on this machine.")
    servers = [] if secure else net.dns_values(values)
    target = EXCLUSIVE if secure else (
        net.DNS_HEADER + 'name_servers="' + " ".join(servers) + '"\n' if servers else "")
    def service(action):
        return net.run("/usr/sbin/service", "blocky", action)
    def running():
        try:
            service("onestatus")
        except ValueError:
            return False
        return True
    was_running = running()
    if was_running and not was_secure:
        raise ValueError("A different Blocky service is running.")
    try:
        if was_running and secure:
            service("onestop")
        if secure:
            atomic(CONFIG, content, 0o644)
            atomic(SERVICE, RC, 0o644)
            service("onestart")
            ready(net.run)
        net.write_dns(target)
        net.run("/sbin/resolvconf", "-u")
        if secure and re.findall(r"(?m)^nameserver\s+(\S+)", RESOLV.read_text()) != ["127.0.0.1"]:
            raise ValueError("The system resolver did not switch exclusively to encrypted DNS.")
        if not secure:
            if was_running:
                service("onestop")
            CONFIG.unlink()
            SERVICE.unlink()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        if secure and running():
            service("onestop")
        for file, saved in old.items():
            if saved is None:
                file.unlink(missing_ok=True)
            else:
                atomic(file, saved, 0o644)
        if was_running and not running():
            service("onestart")
        net.run("/sbin/resolvconf", "-u")
        raise
