#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Read host links and apply limited, locally authorized FreeBSD network changes."""

import fcntl
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


DEVICE = re.compile(r"[a-z][a-z0-9]{0,13}[0-9]")
WLAN = re.compile(r"wlan[0-9]+")
VIRTUAL = re.compile(r"(?:lo|bridge|tap|tun|epair|vlan|lagg|gif|gre|wg|pflog|vnet|vmnet|ng|ovpn|carp|vxlan)[0-9]")
SYSRC = "/usr/sbin/sysrc"
SERVICE = "/usr/sbin/service"
IFCONFIG = "/sbin/ifconfig"
ROUTE = "/sbin/route"
RESOLVER = Path("/etc/resolvconf.conf")
DNS_HEADER = "# Preferred DNS servers set by Adamantium Workstation\n"


def run(*args, timeout=10, optional=False):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            errors="replace", timeout=timeout)
    # FreeBSD sysrc -i suppresses unknown-key diagnostics but returns 1.
    if optional and result.returncode == 1 and not result.stdout and not result.stderr:
        return ""
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} could not complete the requested change.")
    return result.stdout.strip()


def links(text):
    """One primary IPv4 address per real Ethernet/WLAN link. Exclude VM and bridge ports."""
    members = set(re.findall(r"(?m)^\s*(?:member|laggport): (\S+)", text))
    rows = []
    for block in re.split(r"(?m)(?=^\S+: flags=)", text):
        name, _, body = block.partition(":")
        if not DEVICE.fullmatch(name) or VIRTUAL.match(name) or name in members:
            continue
        if re.search(r"(?m)^\s*media:.*[<,](?:hostap|adhoc|ibss|monitor|mesh)[,>]", body):
            continue
        if not re.search(r"(?m)^\s+ether [0-9a-f:]{17}\b", body, re.I):
            continue
        if re.search(r"(?m)^\s+(?:vlan:|groups:.*\b(?:bridge|tap|epair|lagg)\b)", body):
            continue
        state = re.search(r"(?m)^\s*status:[ \t]+(.+)$", body)
        parent = re.search(r"(?m)^\s*parent interface: (\w+)", body)
        addresses = re.findall(r"(?m)^\s*inet ([\d.]+) netmask (0x[\da-fA-F]+|[\d.]+)", body)
        cidr = ""
        if addresses:
            ip, mask = addresses[0]
            try:
                if mask.startswith("0x"):
                    mask = str(ipaddress.IPv4Address(int(mask, 16)))
                cidr = str(ipaddress.IPv4Interface(f"{ip}/{mask}"))
            except ValueError:
                continue
        rows.append({"interface": name, "state": state[1] if state else "Unknown",
                     "parent": parent[1] if parent else "", "address": cidr,
                     "multiple": len(addresses) > 1})
    return rows


def default_route(read):
    data = read(ROUTE, "-n", "get", "default") or ""
    fields = dict(re.findall(r"(?m)^\s*(interface|gateway):[ \t]+(\S+)", data))
    return fields.get("interface", ""), fields.get("gateway", "")


def parents(read):
    return sorted({dev for dev in (read("/sbin/sysctl", "-n", "net.wlan.devices") or "").split()
                   if DEVICE.fullmatch(dev)})


def attached(text):
    # An AP or a bridge member still owns its physical radio.
    return set(re.findall(r"(?m)^\s*parent interface: (\w+)", text))


def inventory(read):
    adapters = read(IFCONFIG, "-a") or ""
    rows = links(adapters)
    interface, gateway = default_route(read)
    for row in rows:
        pid = Path("/var/run/dhclient") / ("dhclient." + row["interface"] + ".pid")
        row["dhcp"] = pid.is_file()
    rows.sort(key=lambda row: row["interface"] != interface)
    try:
        text = Path("/etc/resolv.conf").read_text(errors="replace")
    except OSError:
        text = ""
    preferred = ""
    try:
        if RESOLVER.is_file() and not RESOLVER.is_symlink():
            config = RESOLVER.read_text(errors="replace")
            if config.startswith(DNS_HEADER):
                match = re.fullmatch(r'name_servers="([0-9a-fA-F:. ]+)"\n', config[len(DNS_HEADER):])
                if match:
                    preferred = match[1]
    except OSError:
        pass
    return {"links": rows, "default": interface, "gateway": gateway, "preferred": preferred,
            "dns": re.findall(r"(?m)^\s*nameserver[ \t]+([0-9a-fA-F.:]+)", text)[:3],
            "radios": sorted(set(parents(read)) - attached(adapters))}


def address(value):
    ip = ipaddress.ip_address(value)
    if ip.is_unspecified or ip.is_multicast or ip.is_loopback or "%" in str(ip) or (
            ip.version == 4 and ip.is_reserved):
        raise ValueError("Enter a unicast network address.")
    return ip


def parse_ipv4(values):
    if values == ["dhcp"]:
        return None, None
    if len(values) != 3 or values[0] != "manual" or "/" not in values[1]:
        raise ValueError("Use DHCP or supply an IPv4 address with prefix and a gateway.")
    host = ipaddress.IPv4Interface(values[1])
    gateway = address(values[2])
    network = host.network
    if (network.prefixlen not in range(1, 31) or gateway not in network or
            len({address(str(host.ip)), gateway, network.network_address, network.broadcast_address}) != 4):
        raise ValueError("Use two different host addresses on the same subnet.")
    return host, gateway


def dns_values(values):
    if len(values) > 3:
        raise ValueError("Enter up to three DNS server addresses.")
    return list(dict.fromkeys(str(address(item)) for item in values))


def write_dns(text):
    if not text:
        RESOLVER.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile("w", dir=RESOLVER.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fchmod(f.fileno(), 0o644)
            os.replace(tmp, RESOLVER)
        finally:
            tmp.unlink(missing_ok=True)


def configure_dns(values):
    servers = dns_values(values)
    if RESOLVER.is_symlink() or (RESOLVER.exists() and not RESOLVER.is_file()):
        raise ValueError("This resolver configuration is managed outside Workstation Settings.")
    old = RESOLVER.read_text() if RESOLVER.exists() else ""
    if RESOLVER.exists() and not (old.startswith(DNS_HEADER) and
            re.fullmatch(r'name_servers="[0-9a-fA-F:. ]+"\n', old[len(DNS_HEADER):])):
        raise ValueError("Keep the existing administrator-managed /etc/resolvconf.conf.")
    if not old and not servers:
        return
    write_dns(DNS_HEADER + 'name_servers="' + " ".join(servers) + '"\n' if servers else "")
    try:
        run("/sbin/resolvconf", "-u")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        write_dns(old)
        run("/sbin/resolvconf", "-u")
        raise


def rc(key):
    return run(SYSRC, "-in", key, optional=True)


def change(key, value):
    if value:
        run(SYSRC, f"{key}={value}")
    else:
        run(SYSRC, "-ix", key, optional=True)


def enable_wifi(parent):
    if parent not in parents(run):
        raise ValueError("The selected radio is no longer available.")
    if parent in attached(run(IFCONFIG, "-a")):
        raise ValueError("This radio is already in use.")
    active = run(IFCONFIG, "-l").split()
    key = "wlans_" + parent
    configured = rc(key)
    if configured:
        if not WLAN.fullmatch(configured) or configured in active:
            raise ValueError("This radio already has a configuration. Refresh and select its Wi-Fi interface.")
        run(SERVICE, "netif", "start", configured)
        run(IFCONFIG, configured)
        return configured
    reserved = set()
    for dev in parents(run):
        reserved.update(rc("wlans_" + dev).split())
    name = next((n for n in (f"wlan{i}" for i in range(64))
                 if n not in active and n not in reserved and not rc("ifconfig_" + n)
                 and not rc("create_args_" + n) and not Path(f"/etc/desktop-wifi/{n}.conf").exists()), None)
    if not name:
        raise ValueError("No free Wi-Fi station interface.")
    try:
        change(key, name)
        change("ifconfig_" + name, "WPA DHCP")
        run(SERVICE, "netif", "start", name)
        info = run(IFCONFIG, name)
        if parent not in attached(info):
            raise ValueError("The station could not be created on this radio.")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        try:
            if name in run(IFCONFIG, "-l").split() and parent in attached(run(IFCONFIG, name)):
                run(SERVICE, "netif", "stop", name)
        finally:
            change("ifconfig_" + name, "")
            change(key, "")
        raise
    return name


def active_route():
    def read(*args):
        try:
            return run(*args)
        except ValueError:
            return ""
    return default_route(read)


def set_route(name, gateway):
    iface, current = active_route()
    if iface and iface != name:
        raise ValueError("Another interface owns the default route.")
    if gateway and current != gateway:
        run(ROUTE, "-n", "change" if current else "add", "default", gateway)
    elif not gateway and current:
        run(ROUTE, "-n", "delete", "default", current)


def apply_address(name, host, gateway):
    if host:
        run(IFCONFIG, name, "inet", str(host.ip), "netmask", str(host.netmask), "up")
        set_route(name, str(gateway) if gateway else "")
    else:
        run(SERVICE, "dhclient", "restart", name, timeout=35)
    for attempt in range(20):
        current = links(run(IFCONFIG, name))
        if current and current[0]["address"] and (not host or current[0]["address"] == str(host)):
            if not gateway or active_route() == (name, str(gateway)):
                return
        time.sleep(0.5)
    raise ValueError("The interface did not acquire the requested address.")


def configure(name, values):
    host, gateway = parse_ipv4(values)
    row = next((r for r in links(run(IFCONFIG, "-a")) if r["interface"] == name), None)
    if not row or row["multiple"]:
        raise ValueError("Select a single-address Ethernet or Wi-Fi interface.")
    key = "ifconfig_" + name
    old = rc(key)
    router = rc("defaultrouter")
    primary, old_gateway = active_route()
    if (primary and primary != name and host) or (
            router not in ("", "NO") and (primary != name or old_gateway != router)):
        raise ValueError("Another connection or routing policy owns the default gateway.")
    if not re.fullmatch(r"(?:WPA )?(?:(?:SYNC)?DHCP|inet [0-9.]+(?:/[0-9]+| netmask [0-9.]+))?", old):
        raise ValueError("This interface has a custom configuration. Its settings were preserved.")
    if not old and row["address"]:
        raise ValueError("This address is managed outside Workstation Settings.")
    dhcp = old.endswith("DHCP")
    if not dhcp and old and not row["address"]:
        raise ValueError("The configured address is not active. Check the link before changing it.")
    if dhcp and not host:
        apply_address(name, None, None)
        return
    prefix = "WPA " if WLAN.fullmatch(name) else ""
    new = prefix + (f"inet {host.ip} netmask {host.netmask}" if host else "DHCP")
    new_router = str(gateway) if gateway else "NO"
    try:
        if dhcp:
            # A station with no lease may have no running dhclient. FreeBSD's
            # faststop tolerates that case while still checking a live client.
            run(SERVICE, "dhclient", "faststop", name)
        change(key, new)
        if new_router != router:
            change("defaultrouter", new_router)
        if not host and old_gateway and primary == name:
            set_route(name, "")
        apply_address(name, host, gateway)
    except (OSError, ValueError, subprocess.TimeoutExpired) as failure:
        try:
            if not host:
                # A failed DHCP start can leave no daemon to stop. Always
                # restore the saved boot settings in this case.
                try:
                    run(SERVICE, "dhclient", "onestop", name)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    pass
            change(key, old)
            if new_router != router:
                change("defaultrouter", router)
            if dhcp:
                apply_address(name, None, None)
            elif row["address"]:
                apply_address(name, ipaddress.IPv4Interface(row["address"]), old_gateway)
            elif host:
                set_route(name, old_gateway)
                run(IFCONFIG, name, "inet", str(host.ip), "-alias")
        except (OSError, ValueError, subprocess.TimeoutExpired) as recovery:
            raise ValueError(f"Change failed. Check {name} and /etc/rc.conf before retrying. {recovery}") from failure
        raise ValueError(f"Previous settings restored. {failure}") from failure


def request():
    data = sys.stdin.buffer.read(257)
    if len(data) > 256 or not data.endswith(b"\n") or data.count(b"\n") != 1:
        raise ValueError("Invalid network settings.")
    return data.decode("ascii").split()


def main(args):
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Requires local desktop authorization.")
    with open("/var/run/adamantium-network.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args == ["dns"]:
            configure_dns(request())
            print("DNS preferences updated.")
        elif len(args) == 2 and DEVICE.fullmatch(args[1]):
            action, name = args
            if action == "enable-wifi":
                print(f"{enable_wifi(name)} is ready. Choose Join network.")
            elif action == "ipv4":
                configure(name, request())
                print(f"Applied IPv4 settings to {name}.")
            else:
                raise ValueError("Unsupported connection action.")
        else:
            raise ValueError("Invalid network request.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
