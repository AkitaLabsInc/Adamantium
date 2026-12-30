#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Read host links and apply limited, locally authorized FreeBSD network changes."""

import fcntl
from contextlib import contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mullvadsettings
import securedns
import tailscalesettings
import torsettings
import vpnsettings


DEVICE = re.compile(r"[a-z][a-z0-9]{0,13}[0-9]")
WLAN = re.compile(r"wlan[0-9]+")
VIRTUAL = re.compile(r"(?:lo|bridge|tap|tun|epair|vlan|lagg|gif|gre|wg|pflog|vnet|vmnet|ng|ovpn|carp|vxlan)[0-9]")
SYSRC = "/usr/sbin/sysrc"
SERVICE = "/usr/sbin/service"
IFCONFIG = "/sbin/ifconfig"
ROUTE = "/sbin/route"
RESOLVER = Path("/etc/resolvconf.conf")
DNS_HEADER = "# Preferred DNS servers set by Adamantium Workstation\n"


def run(*args, timeout=10, optional=False, input_data=None):
    if isinstance(input_data, bytes):
        input_data = input_data.decode("ascii", "strict")
    result = subprocess.run(args, input=input_data,
                            stdin=subprocess.DEVNULL if input_data is None else None,
                            capture_output=True, text=True, errors="replace", timeout=timeout)
    # FreeBSD sysrc -i suppresses unknown-key diagnostics but returns 1.
    if optional and result.returncode == 1 and not result.stdout and not result.stderr:
        return ""
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} could not complete the requested change.")
    return result.stdout.strip()


def capture(*args, timeout=10):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, errors="replace", timeout=timeout)
    return result.returncode, result.stdout or "", result.stderr or ""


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
        mac = re.search(r"(?m)^\s+ether ([0-9a-f:]{17})\b", body, re.I)
        if not mac:
            continue
        if re.search(r"(?m)^\s+(?:vlan:|groups:.*\b(?:bridge|tap|epair|lagg)\b)", body):
            continue
        state = re.search(r"(?m)^\s*status:[ \t]+(.+)$", body)
        parent = re.search(r"(?m)^\s*parent interface: (\w+)", body)
        mtu = re.search(r"\bmtu (\d+)", body.splitlines()[0])
        media = re.search(r"(?m)^\s*media:[ \t]+(.+)$", body)
        ipv6 = re.findall(r"(?m)^\s*inet6 (\S+) prefixlen (\d+)\b", body)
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
        rows.append({"interface": name, "mtu": int(mtu[1]) if mtu else None, "state": state[1] if state else "Unknown",
                     "mac": mac[1], "media": media[1] if media else "",
                     "ipv6": [f"{ip}/{bits}" for ip, bits in ipv6],
                     "parent": parent[1] if parent else "", "address": cidr,
                     "multiple": len(addresses) > 1})
    return rows


def link_counters(text):
    """Use link totals once, independent of how many addresses a port has."""
    lines = (text or "").splitlines()
    if not lines:
        return {}
    header = lines[0].split()
    if not {"Name", "Network", "Address", "Ibytes", "Obytes"} <= set(header):
        return {}
    rows = {}
    stamp = time.monotonic_ns()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) != len(header):
            continue
        row = dict(zip(header, parts))
        if (re.fullmatch(r"<Link#[0-9]+>", row["Network"]) and
                row["Ibytes"].isdecimal() and row["Obytes"].isdecimal()):
            # FreeBSD netstat appends '*' to an administratively down
            # interface. ifconfig still reports its regular device name.
            name = row["Name"].removesuffix("*")
            rows[name] = {"link": row["Network"], "address": row["Address"].lower(),
                          "received": int(row["Ibytes"]), "sent": int(row["Obytes"]),
                          "time_ns": stamp}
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


@contextmanager
def lock():
    with open("/var/run/adamantium-network.lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Another network change is in progress.") from error
        yield


def inventory(read, section=None):
    # A single-provider query must not wait for unrelated services or a
    # package catalogue query. Use the same probes as the complete report.
    providers = {"vpn": vpnsettings, "tor": torsettings,
                 "mullvad": mullvadsettings, "tailscale": tailscalesettings}
    if section is not None:
        return {section: providers[section].inventory(read)}
    adapters = read(IFCONFIG, "-a") or ""
    rows = links(adapters)
    counters = link_counters(read("/usr/bin/netstat", "-ibnW")) if rows else {}
    interface, gateway = default_route(read)
    for row in rows:
        pid = Path("/var/run/dhclient") / ("dhclient." + row["interface"] + ".pid")
        row["dhcp"] = pid.is_file()
        sample = counters.get(row["interface"])
        if sample and sample["address"] == row["mac"].lower():
            row["traffic"] = sample
    rows.sort(key=lambda row: row["interface"] != interface)
    try:
        text = Path("/etc/resolv.conf").read_text(errors="replace")
    except OSError:
        text = ""
    preferred = config = ""
    try:
        if RESOLVER.is_file() and not RESOLVER.is_symlink():
            config = RESOLVER.read_text(errors="replace")
            if config.startswith(DNS_HEADER):
                match = re.fullmatch(r'name_servers="([0-9a-fA-F:. ]+)"\n', config[len(DNS_HEADER):])
                if match:
                    preferred = match[1]
    except OSError:
        pass
    mode, provider, running = securedns.inventory(read, preferred, config == securedns.EXCLUSIVE)
    if RESOLVER.is_symlink() or (config and not preferred and config != securedns.EXCLUSIVE):
        mode = "custom"
    return {"mode": mode, "provider": provider, "running": running, "vpn": vpnsettings.inventory(read),
            "encrypted": os.access(securedns.BLOCKY, os.X_OK), "links": rows,
            "default": interface, "gateway": gateway, "preferred": preferred,
            "dns": re.findall(r"(?m)^\s*nameserver[ \t]+([0-9a-fA-F.:]+)", text)[:3],
            "radios": sorted(set(parents(read)) - attached(adapters)),
            "tor": torsettings.inventory(read), "mullvad": mullvadsettings.inventory(read),
            "tailscale": tailscalesettings.inventory(read)}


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


def simple_link(setting):
    match = re.fullmatch(r"((?:WPA )?(?:(?:SYNC)?DHCP|inet [0-9.]+(?:/[0-9]+| netmask [0-9.]+))?)( mtu [0-9]+)?", setting)
    if not match:
        raise ValueError("This interface has a custom configuration. Its settings were preserved.")
    return match[1], match[2] or ""


def configure_mtu(name, values):
    if len(values) != 1 or not re.fullmatch(r"[0-9]{4}", values[0]) or not 1280 <= int(values[0]) <= 9000:
        raise ValueError("Enter an MTU from 1280 to 9000 bytes.")
    row = next((r for r in links(run(IFCONFIG, "-a")) if r["interface"] == name), None)
    if not row or row["multiple"] or not row["mtu"]:
        raise ValueError("Select a single-address host interface with a reported MTU.")
    key = "ifconfig_" + name
    original = rc(key)
    base, _ = simple_link(original)
    if not base:
        raise ValueError("Set up this interface before changing its MTU.")
    mtu = str(int(values[0]))
    run(IFCONFIG, name, "mtu", mtu)
    try:
        if not any(r["interface"] == name and r["mtu"] == int(mtu) for r in links(run(IFCONFIG, name))):
            raise ValueError("The interface did not accept this MTU.")
        change(key, base + " mtu " + mtu)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        run(IFCONFIG, name, "mtu", str(row["mtu"]))
        raise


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
    base, suffix = simple_link(old)
    if not old and row["address"]:
        raise ValueError("This address is managed outside Workstation Settings.")
    dhcp = base.endswith("DHCP")
    if not dhcp and old and not row["address"]:
        raise ValueError("The configured address is not active. Check the link before changing it.")
    if dhcp and not host:
        apply_address(name, None, None)
        return
    prefix = "WPA " if WLAN.fullmatch(name) else ""
    new = prefix + (f"inet {host.ip} netmask {host.netmask}" if host else "DHCP") + suffix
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


def main(args, values=None):
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Run with sudo or use System Settings.")
    with lock():
        if args == ["dns"]:
            securedns.switch(sys.modules[__name__], request() if values is None else values)
            print("DNS preferences updated.")
        elif args[:1] == ["vpn"] and len(args) in (3, 4):
            action, name = args[1:3]
            write = action in ("save", "replace")
            if write != (len(args) == 4):
                raise ValueError("Choose a profile name and type for the import.")
            data = sys.stdin.buffer.read(vpnsettings.LIMIT + 1) if write else b""
            print(vpnsettings.manage(action, name, args[3] if write else "", data))
        elif len(args) == 2 and DEVICE.fullmatch(args[1]):
            action, name = args
            if action == "enable-wifi":
                print(f"{enable_wifi(name)} is ready. Choose Join network.")
            elif action == "ipv4":
                configure(name, request() if values is None else values)
                print(f"Applied IPv4 settings to {name}.")
            elif action == "mtu":
                configure_mtu(name, request() if values is None else values)
                print(f"Updated the MTU on {name}.")
            else:
                raise ValueError("Unsupported connection action.")
        elif args[:1] == ["tor"] and len(args) > 1:
            torsettings.main(args[1:], net=sys.modules[__name__], acquire=False)
            print("Tor routing updated.")
        elif args[:1] == ["mullvad"] and len(args) > 1:
            mullvadsettings.main(args[1:], values=values, net=sys.modules[__name__], acquire=False)
            print("Mullvad VPN updated.")
        elif args[:1] == ["tailscale"] and len(args) > 1:
            tailscalesettings.main(args[1:], values=values, net=sys.modules[__name__], acquire=False)
            print("Tailscale VPN updated.")
        else:
            raise ValueError("Invalid network request.")


def cli(args, as_json):
    if args in ([], ["status"], ["vpn", "list"], ["tor", "status"], ["mullvad", "status"],
                ["tailscale", "status"]):
        def read(*command, **options):
            try:
                return run(*command, **options)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                return None
        section = args[0] if len(args) == 2 else None
        info = inventory(read, section) if section else inventory(read)
        if as_json:
            print(json.dumps(info[section] if section else info))
            return 0
        if args == ["tor", "status"]:
            tor = info["tor"]
            print("Tor", "enabled" if tor["enabled"] else "off",
                  "running" if tor["running"] else "stopped",
                  "custom" if tor["custom"] else "")
            return 0
        if args == ["mullvad", "status"]:
            mullvad = info["mullvad"]
            print("Mullvad", mullvad["state"], *filter(None, (mullvad["location"], mullvad["endpoint"])))
            return 0
        if args == ["tailscale", "status"]:
            tailscale = info["tailscale"]
            print("Tailscale", tailscale["state"],
                  *filter(None, (tailscale["hostname"], f"{tailscale['peers_online']} of "
                                 f"{tailscale['peers']} peers online" if tailscale["peers"] else "")))
            return 0
        if args != ["vpn", "list"]:
            for row in info["links"]:
                print(row["interface"], row["state"], row["address"] or "no IPv4", "MTU", row["mtu"])
                print("  ", row["mac"], row["media"], *row["ipv6"])
                if "traffic" in row:
                    sample = row["traffic"]
                    print("  ", sample["received"], "bytes received ·", sample["sent"], "bytes sent")
            print("Gateway", info["gateway"] or "none")
            dns = [info["mode"], info["provider"], *info["dns"]]
            if info["mode"] in ("doh", "dot") and not info["running"]:
                dns.append("(service offline)")
            print("DNS", *filter(None, dns))
        vpn = info["vpn"]
        print("VPN", *filter(None, (vpn["active"], vpn["state"])))
        for name, kind in vpn["profiles"].items():
            print(name, kind)
        if section == "vpn":
            return 0
        tor = info.get("tor", {})
        if isinstance(tor, dict):
            print("Tor", "enabled" if tor.get("enabled") else "off",
                  "running" if tor.get("running") else "stopped",
                  *(["custom"] if tor.get("custom") else []))
        mullvad = info.get("mullvad", {})
        if isinstance(mullvad, dict):
            print("Mullvad", mullvad.get("state", "Unknown"),
                  *filter(None, (mullvad.get("location"), mullvad.get("endpoint"))))
        tailscale = info.get("tailscale", {})
        if isinstance(tailscale, dict):
            print("Tailscale", tailscale.get("state", "Unknown"),
                  *filter(None, (tailscale.get("hostname"),
                                 f"{tailscale.get('peers_online', 0)} of {tailscale.get('peers', 0)} peers online"
                                 if tailscale.get("peers") else "")))
        return 0
    if as_json:
        raise ValueError("Use --json with network status, vpn list, tor status, mullvad status "
                         "or tailscale status.")
    if args[0] in ("ipv4", "mtu") and len(args) >= 3:
        main(args[:2], args[2:])
    elif args[0] == "dns" and len(args) >= 2:
        main(["dns"], args[1:])
    elif args[0] in ("vpn", "enable-wifi", "tor", "mullvad", "tailscale"):
        main(args)
    else:
        raise ValueError("See adam network --help for available operations.")
    return 0


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
