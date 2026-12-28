#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Manage system-wide and per-VM transparent Tor routing on FreeBSD."""

import copy
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import securedns
import vpnsettings


DIR = Path("/usr/local/etc/adamantium/tor")
CONFIG = DIR / "torrc"
SERVICE = Path("/etc/rc.conf.d/tor")
LOCAL_SERVICE = Path("/usr/local/etc/rc.conf.d/tor")
STATE_DIR = Path("/var/db/adamantium")
STATE = STATE_DIR / "tor.json"
TOR = "/usr/local/bin/tor"
SERVICE_CMD = "/usr/sbin/service"
SOCKSTAT = "/usr/bin/sockstat"
SYSCTL = "/sbin/sysctl"
IPFW = "/sbin/ipfw"
KLDLOAD = "/sbin/kldload"
IFCONFIG = "/sbin/ifconfig"
VM = "/usr/local/sbin/vm"

TORRC = """# Adamantium transparent Tor
SocksPort 0
TransPort 127.0.0.1:9040
DNSPort 127.0.0.1:9053
TransProxyType ipfw
AutomapHostsOnResolve 1
VirtualAddrNetworkIPv4 10.192.0.0/10
"""
RC = f'tor_enable="YES"\ntor_config="{CONFIG}"\n'
GUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,229}[A-Za-z0-9]")
SWITCH_NAME = re.compile(r"[A-Za-z](?:[A-Za-z0-9_]{0,10}[A-Za-z0-9])?")
NETWORK = "172.31.253"
SUBNET = NETWORK + ".0/24"
GATEWAY = NETWORK + ".1"
SWITCH = "torvms"
BRIDGE = "vm-" + SWITCH
AUTOMAP = ipaddress.IPv4Network("10.192.0.0/10")
VM_BASE = 19000
VM_SLOTS = 6
MAX_VMS = 16
VM_GUARD_BASE = VM_BASE + MAX_VMS * VM_SLOTS
SYSTEM_BASE = 19100
RESERVED_MIN = 19000
RESERVED_MAX = 19199
FIXED_BYPASS = (
    "169.254.0.0/16",
    "192.168.0.0/16",
    "172.16.0.0/12",
    "10.0.0.0/10",
    "10.64.0.0/10",
    "10.128.0.0/11",
    "10.160.0.0/12",
    "10.176.0.0/12",
    "100.64.0.0/10",
    "224.0.0.0/4",
    "240.0.0.0/4",
)
VM_RULES = (
    f"fwd 127.0.0.1,9053 udp from any to any 53 in via {BRIDGE}",
    f"fwd 127.0.0.1,9053 tcp from any to any 53 in via {BRIDGE}",
    f"deny ip from any to {SUBNET} in",
    f"allow ip from any to {SUBNET} out",
    f"fwd 127.0.0.1,9040 tcp from any to any in via {BRIDGE}",
    f"deny ip from any to any in via {BRIDGE}",
)
VM_GUARD_RULES = (
    f"deny ip6 from any to any in via {BRIDGE}",
    f"deny ip6 from any to any out via {BRIDGE}",
)


def normalize(value):
    return " ".join(value.split())


def empty_state():
    return {"version": 1, "system": False, "started": False, "vms": {},
            "forwarding_original": None, "rules": {}}


def ensure_dir(path, mode=None):
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError("Refusing a redirected Tor directory.")
    try:
        path.mkdir(mode=0o755, parents=True)
    except FileExistsError:
        if not path.is_dir():
            raise ValueError("Refusing a redirected Tor directory.")
    if mode is not None:
        path.chmod(mode)


def file_text(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Refusing a redirected Tor configuration.")
    return path.read_text() if path.exists() else None


def valid_guest(name):
    return isinstance(name, str) and GUEST.fullmatch(name) is not None


def validate_state(state):
    if not isinstance(state, dict) or set(state) != {
            "version", "system", "started", "vms", "forwarding_original", "rules"}:
        raise ValueError("The saved transparent Tor state is invalid.")
    if state["version"] != 1 or type(state["system"]) is not bool or type(state["started"]) is not bool:
        raise ValueError("The saved transparent Tor state is invalid.")
    if state["forwarding_original"] not in (None, "0", "1"):
        raise ValueError("The saved transparent Tor state is invalid.")
    vms = state["vms"]
    rules = state["rules"]
    if not isinstance(vms, dict) or not isinstance(rules, dict) or len(vms) > MAX_VMS:
        raise ValueError("The saved transparent Tor state is invalid.")
    indices, addresses = set(), set()
    subnet = ipaddress.IPv4Network(SUBNET)
    for name, meta in vms.items():
        if not valid_guest(name) or not isinstance(meta, dict) or set(meta) != {
                "index", "address", "nic"}:
            raise ValueError("The saved transparent Tor state is invalid.")
        index, address, nic = meta["index"], meta["address"], meta["nic"]
        if type(index) is not int or not 0 <= index < MAX_VMS or index in indices:
            raise ValueError("The saved transparent Tor state is invalid.")
        if not isinstance(address, str):
            raise ValueError("The saved transparent Tor state is invalid.")
        try:
            ip = ipaddress.IPv4Address(address)
        except ValueError as error:
            raise ValueError("The saved transparent Tor state is invalid.") from error
        if ip not in subnet or int(str(ip).rsplit(".", 1)[1]) < 2 or address in addresses:
            raise ValueError("The saved transparent Tor state is invalid.")
        if not isinstance(nic, list) or not nic:
            raise ValueError("The saved transparent Tor state is invalid.")
        for item in nic:
            if not isinstance(item, dict) or set(item) != {"index", "model", "switch", "mtu"}:
                raise ValueError("The saved transparent Tor state is invalid.")
            if (type(item["index"]) is not int or not 0 <= item["index"] <= 65535
                    or item["model"] not in ("virtio-net", "e1000")
                    or not isinstance(item["switch"], str)
                    or SWITCH_NAME.fullmatch(item["switch"]) is None
                    or item["switch"] == SWITCH
                    or not isinstance(item["mtu"], str)
                    or (item["mtu"] and (not re.fullmatch(r"[1-9][0-9]{2,3}", item["mtu"])
                                         or item["model"] != "virtio-net"
                                         or not 1280 <= int(item["mtu"]) <= 9000))):
                raise ValueError("The saved transparent Tor state is invalid.")
        indices.add(index)
        addresses.add(address)
    for slot, body in rules.items():
        if (not isinstance(slot, str) or not re.fullmatch(r"[0-9]{5}", slot)
                or not isinstance(body, str) or not body.strip()
                or normalize(body) != body or "\n" in body or "\r" in body):
            raise ValueError("The saved transparent Tor state is invalid.")
        number = int(slot)
        if not RESERVED_MIN <= number <= RESERVED_MAX:
            raise ValueError("The saved transparent Tor state is invalid.")
    if vms and state["forwarding_original"] is None:
        raise ValueError("The saved transparent Tor state is invalid.")
    return state


def load_state():
    content = file_text(STATE)
    if content is None:
        return empty_state()
    try:
        return validate_state(json.loads(content))
    except (json.JSONDecodeError, ValueError) as error:
        raise ValueError("The saved transparent Tor state is invalid.") from error


def state_snapshot():
    return file_text(STATE)


def restore_state(content):
    if content is None:
        STATE.unlink(missing_ok=True)
        return
    ensure_dir(STATE_DIR)
    vpnsettings.atomic(STATE, content, 0o644)


def write_state(state):
    validate_state(state)
    ensure_dir(STATE_DIR)
    vpnsettings.atomic(STATE, json.dumps(state, sort_keys=True, indent=2) + "\n", 0o644)


def remove_state():
    STATE.unlink(missing_ok=True)


def files_snapshot():
    return {CONFIG: file_text(CONFIG), SERVICE: file_text(SERVICE)}


def restore_files(snapshot):
    for path, content in snapshot.items():
        if content is None:
            if path.is_symlink() or path.exists():
                path.unlink()
        else:
            vpnsettings.atomic(path, content, 0o644)


def write_files():
    ensure_dir(DIR, 0o755)
    vpnsettings.atomic(CONFIG, TORRC, 0o644)
    vpnsettings.atomic(SERVICE, RC, 0o644)


def remove_owned_files():
    for path, expected in ((CONFIG, TORRC), (SERVICE, RC)):
        try:
            if (path.exists() and not path.is_symlink() and path.is_file()
                    and path.read_text() == expected):
                path.unlink()
        except OSError:
            pass


def installed():
    return os.path.isfile(TOR) and os.access(TOR, os.X_OK)


def user_exists():
    try:
        pwd.getpwnam("_tor")
        return True
    except KeyError:
        return False


def service_running(net, name="tor"):
    try:
        net.run(SERVICE_CMD, name, "onestatus", timeout=10)
        return True
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False


def rc(net, key):
    reader = getattr(net, "rc", None)
    if reader is None:
        return ""
    try:
        return (reader(key) or "").strip()
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return ""


def has_global_ipv6(text):
    for address in re.findall(r"(?m)^\s*inet6\s+([0-9a-fA-F:]+)", text or ""):
        try:
            if ipaddress.IPv6Address(address) in ipaddress.IPv6Network("2000::/3"):
                return True
        except ValueError:
            continue
    return False


def connected_networks(net, skip=None):
    try:
        text = net.run(IFCONFIG, "-a", timeout=10) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        text = ""
    networks = []
    interface = ""
    for line in text.splitlines():
        if line and not line[0].isspace():
            interface = line.split(":", 1)[0].strip()
            continue
        if interface == skip:
            continue
        match = re.match(r"^\s*inet ([\d.]+) netmask (0x[\da-fA-F]+|[\d.]+)", line)
        if not match:
            continue
        ip, mask = match.groups()
        try:
            if mask.startswith("0x"):
                mask = str(ipaddress.IPv4Address(int(mask, 16)))
            network = ipaddress.IPv4Interface(f"{ip}/{mask}").network
        except ValueError:
            continue
        if (network.prefixlen == 0 or network.is_loopback or network.overlaps(AUTOMAP)
                or network in networks):
            continue
        networks.append(network)
    return sorted(networks, key=str)


def dns_conflict(net):
    try:
        mode, _ = securedns.settings()
    except ValueError as error:
        raise ValueError("Keep the administrator-managed encrypted DNS configuration.") from error
    if mode:
        raise ValueError("Turn off encrypted DNS before enabling transparent Tor.")
    if (rc(net, "blocky_enable") or "").lower() not in ("", "no", "false", "0", "off"):
        raise ValueError("Turn off encrypted DNS before enabling transparent Tor.")
    if service_running(net, "blocky"):
        raise ValueError("Stop Blocky encrypted DNS before enabling transparent Tor.")


def mullvad_conflict(net):
    try:
        import mullvadsettings
    except ModuleNotFoundError:
        return
    blocking = getattr(mullvadsettings, "blocking", None)
    if blocking is not None and blocking(net.run):
        raise ValueError("Disconnect Mullvad VPN and disable its lockdown and "
                         "auto-connect options before enabling transparent Tor.")


def tailscale_conflict(net):
    try:
        import tailscalesettings
    except ModuleNotFoundError:
        return
    blocking = getattr(tailscalesettings, "blocking", None)
    if blocking is not None and blocking(net.run):
        raise ValueError("Disconnect Tailscale VPN before enabling transparent Tor.")


def check_files(net):
    if file_text(LOCAL_SERVICE) is not None:
        raise ValueError("An administrator manages the Tor service configuration.")
    config, service = file_text(CONFIG), file_text(SERVICE)
    if config is not None and config != TORRC:
        raise ValueError("An administrator has modified the Tor configuration.")
    if service is not None and service != RC:
        raise ValueError("An administrator manages the Tor service configuration.")
    for key in ("tor_flags", "tor_user", "tor_data_dir"):
        if rc(net, key):
            raise ValueError("An administrator has configured Tor service options.")
    if service is None:
        for key in ("tor_enable", "tor_config"):
            if rc(net, key):
                raise ValueError("An administrator has configured the Tor service.")


def check_enabling(net, system, managed):
    if not installed() or not user_exists():
        raise ValueError("Install the Tor package with its _tor service user first.")
    check_files(net)
    if not managed and service_running(net):
        raise ValueError("Stop the existing Tor service before enabling transparent Tor.")
    dns_conflict(net)
    mullvad_conflict(net)
    tailscale_conflict(net)
    if system:
        try:
            text = net.run(IFCONFIG, "-a", timeout=10) or ""
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Could not verify IPv6 addresses before enabling Tor.") from error
        if has_global_ipv6(text):
            raise ValueError("Disable global IPv6 addresses before enabling transparent Tor.")


def ensure_ipfw(net):
    try:
        value = net.run(SYSCTL, "-n", "net.inet.ip.fw.enable", timeout=10).strip()
    except (ValueError, OSError, subprocess.TimeoutExpired):
        try:
            net.run(KLDLOAD, "ipfw", timeout=10)
            value = net.run(SYSCTL, "-n", "net.inet.ip.fw.enable", timeout=10).strip()
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Transparent Tor requires the IPv4 ipfw firewall.") from error
    if value != "1":
        try:
            net.run(SYSCTL, "net.inet.ip.fw.enable=1", timeout=10)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Could not enable the IPv4 ipfw firewall.") from error


def read_rules(net):
    try:
        text = net.run(IPFW, "list", timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not inspect the IPv4 firewall rules.") from error
    rules = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\s*([0-9]{5})\s+(.+)$", line)
        if not match:
            continue
        slot = int(match[1])
        if slot in rules:
            raise ValueError("The IPv4 firewall rules could not be read safely.")
        rules[slot] = normalize(match[2])
    return rules


def rule_map(state):
    return {int(key): body for key, body in state["rules"].items()}


def apply_rules(net, desired, old_owned):
    ensure_ipfw(net)
    current = read_rules(net)
    reserved = {slot: body for slot, body in current.items() if RESERVED_MIN <= slot <= RESERVED_MAX}
    for slot, body in reserved.items():
        if slot not in old_owned:
            raise ValueError("Firewall rules reserved for Tor are already in use.")
        if old_owned[slot] != body:
            raise ValueError("An administrator has changed a Tor firewall rule.")
    before = dict(reserved)
    for slot in sorted(old_owned):
        if slot in current:
            try:
                net.run(IPFW, "-q", "delete", str(slot), timeout=10)
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                raise ValueError("Could not replace the Tor firewall rules.") from error
    try:
        for slot in sorted(desired):
            if not RESERVED_MIN <= slot <= RESERVED_MAX:
                raise ValueError("Too many local networks for transparent Tor.")
            net.run(IPFW, "-q", "add", str(slot), normalize(desired[slot]), timeout=10)
        after = read_rules(net)
        after_reserved = {slot: body for slot, body in after.items()
                          if RESERVED_MIN <= slot <= RESERVED_MAX}
        if set(after_reserved) != set(desired):
            raise ValueError("Could not apply the Tor firewall rules.")
        return {str(slot): after_reserved[slot] for slot in sorted(after_reserved)}
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        try:
            now = read_rules(net)
            for slot in sorted(slot for slot in now if RESERVED_MIN <= slot <= RESERVED_MAX):
                net.run(IPFW, "-q", "delete", str(slot), timeout=10)
            for slot in sorted(before):
                net.run(IPFW, "-q", "add", str(slot), before[slot], timeout=10)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
        if isinstance(error, ValueError):
            raise
        raise ValueError("Could not apply the Tor firewall rules.") from error


def system_rules(net):
    rules = [
        "allow ip from any to any uid _tor out",
        "allow ip from any to any via lo0",
        "allow ip6 from any to any via lo0",
        "allow udp from any 68 to any 67 out",
        "fwd 127.0.0.1,9053 udp from any to any 53 out",
        "fwd 127.0.0.1,9053 tcp from any to any 53 out",
    ]
    seen = set()
    for value in (*FIXED_BYPASS, *connected_networks(net)):
        network = ipaddress.IPv4Network(str(value)) if isinstance(value, str) else value
        if network.overlaps(AUTOMAP) or network.is_loopback or network in seen:
            continue
        seen.add(network)
        rules.append(f"allow ip from any to {network} out")
    rules.extend((
        "allow ip6 from any to fe80::/10 out",
        "allow ip6 from any to fc00::/7 out",
        "allow ip6 from any to ff00::/8 out",
        "fwd 127.0.0.1,9040 tcp from any to any out",
        "deny ip6 from any to any out",
        "deny ip from any to any out",
    ))
    return rules


def desired_rules(net, state):
    rules = {}
    for meta in sorted(state["vms"].values(), key=lambda item: item["index"]):
        base = VM_BASE + meta["index"] * VM_SLOTS
        for offset, body in enumerate(VM_RULES):
            rules[base + offset] = normalize(body)
    if state["vms"]:
        for offset, body in enumerate(VM_GUARD_RULES):
            rules[VM_GUARD_BASE + offset] = normalize(body)
    if state["system"]:
        for offset, body in enumerate(system_rules(net)):
            slot = SYSTEM_BASE + offset
            if slot > RESERVED_MAX:
                raise ValueError("Too many local networks for transparent Tor.")
            rules[slot] = normalize(body)
    return rules


def wait_ready(net):
    for _ in range(20):
        try:
            text = net.run(SOCKSTAT, "-4l", timeout=10) or ""
            ports = set()
            for line in text.splitlines():
                fields = line.split()
                if len(fields) >= 6 and fields[5].startswith("127.0.0.1:"):
                    ports.add(fields[5].rsplit(":", 1)[1])
            if {"9040", "9053"} <= ports:
                return
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(0.5)
    raise ValueError("Tor did not start its transparent proxy listeners.")


def start_tor(net):
    if service_running(net):
        wait_ready(net)
        return False
    try:
        net.run(SERVICE_CMD, "tor", "onestart", timeout=30)
        wait_ready(net)
    except Exception as error:
        best_effort(lambda: stop_tor(net))
        if isinstance(error, ValueError):
            raise
        raise ValueError("Could not start the Tor service.") from error
    return True


def stop_tor(net):
    if not service_running(net):
        return
    try:
        net.run(SERVICE_CMD, "tor", "onestop", timeout=30)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not stop the Tor service.") from error


def get_forwarding(net):
    try:
        value = net.run(SYSCTL, "-n", "net.inet.ip.forwarding", timeout=10).strip()
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not read IPv4 forwarding.") from error
    if value not in ("0", "1"):
        raise ValueError("Could not read IPv4 forwarding.")
    return value


def set_forwarding(net, value):
    try:
        net.run(SYSCTL, f"net.inet.ip.forwarding={value}", timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not update IPv4 forwarding.") from error


def parse_vm_rows(text):
    if not text:
        return []
    try:
        rows = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError("Could not read the VM inventory.") from error
    if not isinstance(rows, list) or any(
            not isinstance(row, dict) or any(not isinstance(value, str) for value in row.values())
            for row in rows):
        raise ValueError("Could not read the VM inventory.")
    return rows


def switch_rows(net):
    try:
        text = net.run(VM, "switch", "list", "-J", timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not inspect the VM switches.") from error
    return parse_vm_rows(text)


def check_vm_network_collision(net, managed):
    subnet = ipaddress.IPv4Network(SUBNET)
    for network in connected_networks(net, skip=BRIDGE if managed else None):
        if network.overlaps(subnet):
            raise ValueError(f"The VM Tor subnet {SUBNET} conflicts with a host network.")
    for row in switch_rows(net):
        if (row.get("IFACE") == BRIDGE) and row.get("NAME") != SWITCH:
            raise ValueError("The VM Tor bridge is already in use.")
        address = row.get("ADDRESS", "")
        if address and address != "-":
            for entry in address.split(","):
                try:
                    iface = ipaddress.ip_interface(entry)
                except ValueError:
                    continue
                if iface.version == 4 and iface.network.overlaps(subnet) and row.get("NAME") != SWITCH:
                    raise ValueError("Another VM switch conflicts with the VM Tor subnet.")


def ensure_vm_switch(net, managed, rows):
    found = None
    for row in rows:
        if row.get("NAME") == SWITCH:
            found = row
            break
    if found is not None:
        if not managed:
            raise ValueError(f"A switch named {SWITCH} already exists.")
        if (found.get("TYPE") != "standard" or found.get("IFACE") != BRIDGE
                or found.get("PRIVATE") != "yes" or found.get("ADDRESS") != GATEWAY + "/24"):
            raise ValueError(f"The existing {SWITCH} switch is not the Adamantium Tor switch.")
        return False
    try:
        net.run(VM, "switch", "create", "-p", "-a", GATEWAY + "/24", SWITCH, timeout=30)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not create the isolated VM Tor switch.") from error
    return True


def destroy_vm_switch(net):
    try:
        net.run(VM, "switch", "destroy", SWITCH, timeout=30)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not remove the isolated VM Tor switch.") from error


def vm_rows(net):
    try:
        text = net.run(VM, "list", "-J", timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not inspect the VMs.") from error
    return parse_vm_rows(text)


def stopped_guest(net, guest):
    rows = vm_rows(net)
    row = next((item for item in rows if item.get("NAME") == guest), None)
    if row is None:
        return False
    if str(row.get("STATE", "")).lower() != "stopped":
        raise ValueError("Stop the VM before changing its Tor routing.")
    return True


def guest_nics(net, guest):
    try:
        text = net.run(VM, "perf", "nics", "-J", guest, timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"Could not read the network interfaces for {guest}.") from error
    rows = parse_vm_rows(text)
    nics = []
    for row in rows:
        try:
            index = int(row["INDEX"])
        except (KeyError, ValueError) as error:
            raise ValueError(f"Could not read the network interfaces for {guest}.") from error
        model = row.get("MODEL", "")
        switching = row.get("SWITCH", "")
        backend = row.get("BACKEND", "tap") or "tap"
        mtu = row.get("MTU", "")
        if backend != "tap":
            raise ValueError("Disconnect SLIRP networking before enabling Tor for this VM.")
        if model not in ("virtio-net", "e1000"):
            raise ValueError("This VM uses an unsupported network adapter model.")
        if not switching or switching == "-":
            raise ValueError("Attach the VM network interface to a switch before enabling Tor.")
        if switching == SWITCH:
            raise ValueError("This VM already uses the Tor switch outside Workstation Settings.")
        if mtu in ("", "-", "default"):
            mtu = ""
        elif (not re.fullmatch(r"[1-9][0-9]{2,3}", mtu) or model != "virtio-net"
              or not 1280 <= int(mtu) <= 9000):
            raise ValueError("This VM has an invalid network MTU.")
        nics.append({"index": index, "model": model, "switch": switching, "mtu": mtu})
    if not nics:
        raise ValueError("Add a network interface before enabling Tor for this VM.")
    return nics


def move_nics(net, guest, nics, target):
    for nic in nics:
        arguments = [VM, "perf", "nic", guest, str(nic["index"]), nic["model"], target]
        try:
            net.run(*arguments, timeout=30)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"Could not move the network interfaces for {guest}.") from error


def restore_nics(net, guest, nics):
    failed = False
    for nic in reversed(nics):
        arguments = [VM, "perf", "nic", guest, str(nic["index"]), nic["model"], nic["switch"]]
        if nic["mtu"]:
            arguments.append(nic["mtu"])
        try:
            net.run(*arguments, timeout=30)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            failed = True
    if failed:
        raise ValueError(f"Could not restore the network interfaces for {guest}.")


def best_effort(function):
    try:
        function()
    except Exception:
        pass


def rollback_rules(net, old_owned, current):
    if current:
        apply_rules(net, old_owned, current)


def switch(net, values):
    mode = values[0] if values else ""
    if mode not in ("on", "off"):
        raise ValueError("Choose whether to enable transparent Tor.")
    state = load_state()
    if mode == "on":
        if state["system"]:
            return
        check_enabling(net, system=True, managed=bool(state["system"] or state["vms"]))
        old_state = state
        old_rules = rule_map(old_state)
        old_state_raw = state_snapshot()
        old_files = files_snapshot()
        new_state = copy.deepcopy(old_state)
        new_state["system"] = True
        new_state["started"] = True
        started = rules_changed = False
        new_owned = {}
        try:
            write_files()
            started = start_tor(net)
            desired = desired_rules(net, new_state)
            new_owned = apply_rules(net, desired, old_rules)
            both = desired | old_rules
            rules_changed = bool(both)
            new_state["rules"] = new_owned
            write_state(new_state)
        except Exception:
            if rules_changed:
                best_effort(lambda: rollback_rules(net, old_rules, new_owned))
            if started:
                best_effort(lambda: stop_tor(net))
            best_effort(lambda: restore_files(old_files))
            best_effort(lambda: restore_state(old_state_raw))
            raise
        return
    if not state["system"]:
        return
    old_state = state
    old_rules = rule_map(old_state)
    old_state_raw = state_snapshot()
    old_files = files_snapshot()
    new_state = copy.deepcopy(old_state)
    new_state["system"] = False
    remaining = bool(new_state["vms"])
    rules_changed = stopped = False
    new_owned = {}
    try:
        desired = desired_rules(net, new_state)
        new_owned = apply_rules(net, desired, old_rules)
        rules_changed = bool(desired or old_rules)
        new_state["rules"] = new_owned
        if not remaining:
            new_state["started"] = False
            stopped = service_running(net)
            if stopped:
                stop_tor(net)
            remove_owned_files()
            remove_state()
        else:
            write_state(new_state)
    except Exception:
        if rules_changed:
            best_effort(lambda: rollback_rules(net, old_rules, new_owned))
        if stopped:
            best_effort(lambda: start_tor(net))
        best_effort(lambda: restore_files(old_files))
        best_effort(lambda: restore_state(old_state_raw))
        raise


def allocate(vms):
    used_index = {meta["index"] for meta in vms.values()}
    used_address = {meta["address"] for meta in vms.values()}
    free_index = next((item for item in range(MAX_VMS) if item not in used_index), None)
    free_offset = next((item for item in range(2, 255)
                        if f"{NETWORK}.{item}" not in used_address), None)
    if free_index is None or free_offset is None:
        raise ValueError("Tor routing supports up to 16 VMs.")
    return free_index, f"{NETWORK}.{free_offset}"


def vm_set(guest, enabled, net=None):
    if net is None:
        import networksettings as net_module
        net = net_module
    if not valid_guest(guest):
        raise ValueError("Select a valid VM.")
    state = load_state()
    if enabled:
        if guest in state["vms"]:
            return
        if len(state["vms"]) >= MAX_VMS:
            raise ValueError("Tor routing supports up to 16 VMs.")
        old_consumers = bool(state["system"] or state["vms"])
        check_enabling(net, system=False, managed=old_consumers)
        check_vm_network_collision(net, bool(state["vms"]))
        rows = switch_rows(net)
        if not stopped_guest(net, guest):
            raise ValueError("The selected VM no longer exists.")
        nics = guest_nics(net, guest)
        index, address = allocate(state["vms"])
        meta = {"index": index, "address": address, "nic": nics}
        old_state = state
        old_rules = rule_map(old_state)
        old_state_raw = state_snapshot()
        old_files = files_snapshot()
        forwarding_before = get_forwarding(net)
        new_state = copy.deepcopy(old_state)
        new_state["vms"][guest] = meta
        new_state["started"] = True
        if not old_state["vms"]:
            new_state["forwarding_original"] = forwarding_before
        moved = switch_created = started = forwarded = rules_changed = False
        new_owned = {}
        try:
            switch_created = ensure_vm_switch(net, bool(old_state["vms"]), rows)
            moved = True
            move_nics(net, guest, nics, SWITCH)
            write_files()
            started = start_tor(net)
            desired = desired_rules(net, new_state)
            new_owned = apply_rules(net, desired, old_rules)
            rules_changed = bool(desired or old_rules)
            new_state["rules"] = new_owned
            if forwarding_before != "1":
                set_forwarding(net, "1")
                forwarded = True
            write_state(new_state)
        except Exception:
            if rules_changed:
                best_effort(lambda: rollback_rules(net, old_rules, new_owned))
            if forwarded:
                best_effort(lambda: set_forwarding(net, forwarding_before))
            if started:
                best_effort(lambda: stop_tor(net))
            if moved:
                best_effort(lambda: restore_nics(net, guest, nics))
            if switch_created:
                best_effort(lambda: destroy_vm_switch(net))
            best_effort(lambda: restore_files(old_files))
            best_effort(lambda: restore_state(old_state_raw))
            raise
        return
    if guest not in state["vms"]:
        return
    meta = state["vms"][guest]
    old_state = state
    old_rules = rule_map(old_state)
    old_state_raw = state_snapshot()
    old_files = files_snapshot()
    old_forward = get_forwarding(net)
    new_state = copy.deepcopy(old_state)
    del new_state["vms"][guest]
    last_vm = not new_state["vms"]
    remaining = bool(new_state["system"] or new_state["vms"])
    # Verify the guest is stopped before touching its NIC configuration.
    exists = stopped_guest(net, guest)
    restored = switch_destroyed = stopped = forwarded = rules_changed = False
    new_owned = {}
    try:
        if exists:
            restored = True
            restore_nics(net, guest, meta["nic"])
        desired = desired_rules(net, new_state)
        new_owned = apply_rules(net, desired, old_rules)
        rules_changed = bool(desired or old_rules)
        new_state["rules"] = new_owned
        if last_vm:
            destroy_vm_switch(net)
            switch_destroyed = True
            if new_state["forwarding_original"] is not None:
                set_forwarding(net, new_state["forwarding_original"])
                forwarded = old_forward != new_state["forwarding_original"]
            new_state["forwarding_original"] = None
        if not remaining:
            new_state["started"] = False
            stopped = service_running(net)
            if stopped:
                stop_tor(net)
            remove_owned_files()
            remove_state()
        else:
            write_state(new_state)
    except Exception:
        if rules_changed:
            best_effort(lambda: rollback_rules(net, old_rules, new_owned))
        if forwarded:
            best_effort(lambda: set_forwarding(net, old_forward))
        if stopped:
            best_effort(lambda: start_tor(net))
        if switch_destroyed:
            best_effort(lambda: net.run(VM, "switch", "create", "-p", "-a",
                                        GATEWAY + "/24", SWITCH, timeout=30))
            if exists:
                best_effort(lambda: move_nics(net, guest, meta["nic"], SWITCH))
        elif restored and exists:
            best_effort(lambda: move_nics(net, guest, meta["nic"], SWITCH))
        best_effort(lambda: restore_files(old_files))
        best_effort(lambda: restore_state(old_state_raw))
        raise


def reapply(net=None):
    if net is None:
        import networksettings as net_module
        net = net_module
    state = load_state()
    if not state["system"] and not state["vms"]:
        return
    if not installed() or not user_exists():
        raise ValueError("The Tor package or its _tor service user is unavailable.")
    mullvad_conflict(net)
    tailscale_conflict(net)
    if state["system"]:
        dns_conflict(net)
        try:
            text = net.run(IFCONFIG, "-a", timeout=10) or ""
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Could not verify IPv6 addresses before restoring Tor.") from error
        if has_global_ipv6(text):
            raise ValueError("Global IPv6 addresses prevent restoring transparent Tor.")
    if file_text(LOCAL_SERVICE) is not None:
        raise ValueError("An administrator manages the Tor service configuration.")
    config, service = file_text(CONFIG), file_text(SERVICE)
    if config is not None and config != TORRC:
        raise ValueError("An administrator has modified the Tor configuration.")
    if service is not None and service != RC:
        raise ValueError("An administrator manages the Tor service configuration.")
    for key in ("tor_flags", "tor_user", "tor_data_dir"):
        if rc(net, key):
            raise ValueError("An administrator has configured Tor service options.")
    old_state = state
    old_rules = rule_map(old_state)
    old_state_raw = state_snapshot()
    old_files = files_snapshot()
    old_forward = get_forwarding(net) if state["vms"] else None
    new_state = copy.deepcopy(state)
    new_state["started"] = True
    rules_changed = started = forwarded = False
    new_owned = {}
    try:
        write_files()
        started = start_tor(net)
        desired = desired_rules(net, new_state)
        new_owned = apply_rules(net, desired, old_rules)
        rules_changed = bool(desired or old_rules)
        new_state["rules"] = new_owned
        if new_state["vms"]:
            if new_state["forwarding_original"] is None:
                new_state["forwarding_original"] = old_forward
            set_forwarding(net, "1")
            forwarded = old_forward != "1"
        else:
            new_state["forwarding_original"] = None
        write_state(new_state)
    except Exception:
        if rules_changed:
            best_effort(lambda: rollback_rules(net, old_rules, new_owned))
        if forwarded and old_forward is not None:
            best_effort(lambda: set_forwarding(net, old_forward))
        if started:
            best_effort(lambda: stop_tor(net))
        best_effort(lambda: restore_files(old_files))
        best_effort(lambda: restore_state(old_state_raw))
        raise


def shutdown(net=None):
    if net is None:
        import networksettings as net_module
        net = net_module
    state = load_state()
    if not state["system"] and not state["vms"]:
        return
    old_rules = rule_map(state)
    new_owned = {}
    if old_rules:
        try:
            new_owned = apply_rules(net, {}, old_rules)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            # Still stop Tor during system shutdown; rules are rebuilt on next boot.
            pass
    best_effort(lambda: stop_tor(net))


def listener_ports(text):
    ports = set()
    for line in (text or "").splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[5].startswith("127.0.0.1:"):
            ports.add(fields[5].rsplit(":", 1)[1])
    return ports


def inventory(read):
    try:
        state = load_state()
        valid_state = True
    except ValueError:
        state = empty_state()
        valid_state = False
    custom = not valid_state
    try:
        if file_text(CONFIG) not in (None, TORRC) or file_text(SERVICE) not in (None, RC) or file_text(LOCAL_SERVICE) is not None:
            custom = True
    except ValueError:
        custom = True
    try:
        running = {"9040", "9053"} <= listener_ports(read(SOCKSTAT, "-4l"))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        running = False
    switch = False
    try:
        rows = parse_vm_rows(read(VM, "switch", "list", "-J") or "")
        switch = any(row.get("NAME") == SWITCH for row in rows)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass
    managed = bool(state["system"] or state["vms"])
    return {
        "installed": installed(),
        "user": user_exists(),
        "enabled": state["system"],
        "running": running,
        "managed": managed,
        "custom": custom,
        "state_valid": valid_state,
        "switch": switch,
        "vms": {guest: {"address": meta["address"], "gateway": GATEWAY}
                for guest, meta in state["vms"].items()},
    }


def default_read(*command, **options):
    import networksettings as net_module
    try:
        return net_module.run(*command, **options)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None


def main(args, net=None, acquire=True):
    args = list(args)
    if args in ([], ["status"]):
        def reader(*command, **options):
            if net is None:
                return default_read(*command, **options)
            try:
                return net.run(*command, **options)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                return None
        print(json.dumps(inventory(reader), sort_keys=True))
        return
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Run with sudo or use System Settings.")
    if net is None:
        import networksettings as net_module
        net = net_module
    if acquire:
        with open("/var/run/adamantium-network.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError("Another network change is in progress.") from error
            return main(args, net=net, acquire=False)
    if args in (["system", "on"], ["system", "off"]):
        switch(net, [args[-1]])
    elif len(args) == 3 and args[0] == "vm" and args[2] in ("enable", "disable"):
        vm_set(args[1], args[2] == "enable", net)
    elif args == ["reapply"]:
        reapply(net)
    elif args == ["shutdown"]:
        shutdown(net)
    else:
        raise ValueError("Invalid Tor routing request.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
