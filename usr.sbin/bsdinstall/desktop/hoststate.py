#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Small read-only desktop inventory for the session and workspace controls."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import zfsmgr


PATH = "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin"
INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")
CONTROLLER = re.compile(r"ubt[0-9]+hci")
SYSCTLS = (
    "kern.osrelease", "hw.model", "hw.ncpu", "hw.physmem", "hw.pagesize",
    "vm.stats.vm.v_free_count", "vm.stats.vm.v_inactive_count",
    "vm.stats.vm.v_wire_count", "kstat.zfs.misc.arcstats.size",
    "kern.power.supported_stype", "kern.power.suspend", "kern.power.hibernate",
    "hw.hibernate.storage", "hw.hibernate.required_bytes", "hw.hibernate.storage_uuid",
    "hw.hibernate.storage_transport",
    "hw.hibernate.enable", "hw.hibernate.polled_writer", "hw.acpi.sleep_successes",
    "hw.hibernate.dma_test_cycles", "hw.hibernate.dma_test_endpoints",
    "hw.acpi.sleep_failures", "hw.acpi.resume_pending",
    "hw.vmm.user_mem_mapping", "hw.vmm.remote_user_mem",
)


def output(*args, timeout=3):
    try:
        result = subprocess.run(args, text=True, errors="replace", stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=timeout,
                                env={**os.environ, "PATH": PATH, "LC_ALL": "C"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def fields(text, delimiter):
    result = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition(delimiter)
        if sep:
            result[key.strip()] = value.strip()
    return result


def integer(values, name):
    try:
        value = int(values[name])
        return value if value >= 0 else None
    except (KeyError, ValueError):
        return None


def host_values():
    values = fields(output("/sbin/sysctl", "-i", *SYSCTLS), ":")
    supported = values.get("kern.power.supported_stype", "").split()
    page = integer(values, "hw.pagesize")
    suspend = values.get("kern.power.suspend", "")
    hibernate = values.get("kern.power.hibernate", "")

    def count_bytes(key):
        count = integer(values, key)
        return page * count if page is not None and count is not None else None

    return {
        "release": values.get("kern.osrelease", ""),
        "cpu": values.get("hw.model", ""),
        "cpus": integer(values, "hw.ncpu"),
        "memory": {
            "total": integer(values, "hw.physmem"),
            "free": count_bytes("vm.stats.vm.v_free_count"),
            "inactive": count_bytes("vm.stats.vm.v_inactive_count"),
            "wired": count_bytes("vm.stats.vm.v_wire_count"),
            "arc": integer(values, "kstat.zfs.misc.arcstats.size"),
        },
        "power": {
            "suspend": suspend in supported and suspend not in ("awake", "poweroff", "unknown"),
            "hibernate": (hibernate in supported and "hibernate" in hibernate and
                          (hibernate != "sw_hibernate" or
                           bool(values.get("hw.hibernate.storage")) and
                           integer(values, "hw.hibernate.polled_writer") == 1)),
            "hibernate_type": hibernate,
            "software_enabled": integer(values, "hw.hibernate.enable") == 1,
            "storage_supported": "hw.hibernate.required_bytes" in values,
            "storage": values.get("hw.hibernate.storage", ""),
            "storage_uuid": values.get("hw.hibernate.storage_uuid", ""),
            "storage_transport": values.get("hw.hibernate.storage_transport", "none"),
            "required_bytes": integer(values, "hw.hibernate.required_bytes"),
            "polled_writer": integer(values, "hw.hibernate.polled_writer"),
            "dma_cycles": integer(values, "hw.hibernate.dma_test_cycles"),
            "dma_endpoints": integer(values, "hw.hibernate.dma_test_endpoints"),
            "successes": integer(values, "hw.acpi.sleep_successes"),
            "failures": integer(values, "hw.acpi.sleep_failures"),
            "pending": integer(values, "hw.acpi.resume_pending"),
        },
        "graphics": {
            "mapped_memory": values.get("hw.vmm.user_mem_mapping") == "1",
            "renderer_memory": values.get("hw.vmm.remote_user_mem") == "1",
        },
    }


PORTAL_DIR = "/var/run"
UNRESTRICTED = "urn:ietf:params:capport:unrestricted"


def portal_url(value):
    """Only accept absolute TLS endpoints with an unambiguous authority."""
    from urllib.parse import urlsplit

    if (not isinstance(value, str) or not 1 <= len(value) <= 2048
            or not re.fullmatch(r"[!-~]+", value) or "\\" in value):
        raise ValueError("invalid URL")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or "%" in parsed.netloc or "#" in value or parsed.netloc.endswith(":") or parsed.port == 0
            or not re.fullmatch(r"[a-zA-Z0-9.:-]+", parsed.hostname)):
        raise ValueError("invalid portal authority")
    return parsed


def portal_advertisement(iface):
    """Never expose a per-client API path or token in the desktop inventory."""
    import stat

    if not INTERFACE.fullmatch(iface):
        raise ValueError("invalid interface")
    values = set()
    for family in (4, 6):
        path = os.path.join(PORTAL_DIR, f"captive-portal{family}.{iface}")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            continue
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022
                    or info.st_size > 2049):
                raise ValueError("unsafe portal record")
            value = f.read(2050).decode("ascii").removesuffix("\n")
            if value != UNRESTRICTED:
                portal_url(value)
            values.add(value)
    if len(values) > 1:
        raise ValueError("conflicting portal advertisements")
    return next(iter(values), "")


def portal_label(iface):
    try:
        value = portal_advertisement(iface)
        if value == UNRESTRICTED:
            return "Unrestricted"
        return portal_url(value).netloc if value else ""
    except (OSError, ValueError):
        return "Invalid or conflicting portal information"


def portal_result(response):
    if (response.status != 200 or response.headers.get_content_type() != "application/captive+json"
            or response.headers.get("Content-Encoding", "identity").lower() != "identity"):
        raise ValueError("unexpected API response")
    data = response.read(65537)
    if len(data) > 65536:
        raise ValueError("oversize response")

    def distinct(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate portal attribute")
        return result

    info = json.loads(data.decode("utf-8"), object_pairs_hook=distinct)
    if not isinstance(info, dict) or type(info.get("captive")) is not bool:
        raise ValueError("invalid portal status")
    result = {"captive": info["captive"]}
    if info["captive"] and "user-portal-url" in info:
        url = info["user-portal-url"]
        result.update(host=portal_url(url).netloc, url=url)
    return result


def portal_check(iface, expected):
    """Explicit user request. Check the selected interface before TLS."""
    from http.client import HTTPSConnection
    import socket
    import ssl

    value = portal_advertisement(iface)
    url = portal_url(value)
    if url.netloc != expected:
        raise ValueError("portal changed")
    port = url.port or 443
    for family, _, _, _, address in socket.getaddrinfo(url.hostname, port, type=socket.SOCK_STREAM):
        version = "-inet6" if family == socket.AF_INET6 else "-inet"
        route = fields(output("/sbin/route", "-n", "get", version, address[0]), ":")
        if route.get("interface") != iface:
            continue
        context = ssl.create_default_context()
        conn = HTTPSConnection(url.hostname, port, timeout=5, context=context)
        try:
            # Connect to the checked numeric address. Send SNI and validate
            # the certificate against the advertised name, without redirects.
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(5)
                sock.connect(address)
                conn.sock = context.wrap_socket(sock, server_hostname=url.hostname)
            target = url.path or "/"
            if url.query:
                target += "?" + url.query
            conn.request("GET", target, headers={"Accept": "application/captive+json"})
            with conn.getresponse() as response:
                result = portal_result(response)
        finally:
            conn.close()
        if portal_advertisement(iface) != value:
            raise ValueError("portal changed")
        return result
    raise ValueError("no route on the selected interface")


def wireless():
    interfaces = output("/sbin/ifconfig", "-g", "wlan")
    result = []
    for name in (interfaces or "").split():
        if not INTERFACE.fullmatch(name):
            continue
        info = output("/sbin/ifconfig", name)
        if not info:
            # Hot-unplug between the group and interface queries.
            continue
        # Match the station-only operations allowed by wifi-profiles.sh.
        if re.search(r"(?m)^\s*media:.*[<,](?:hostap|adhoc|ibss|monitor|mesh)[,>]", info):
            continue
        status = fields(output("/usr/sbin/wpa_cli", "-i", name, "status", timeout=2), "=")
        match = re.search(r"^\s*status:[ \t]*(.*)$", info, re.M)
        result.append({"interface": name, "state": status.get("wpa_state", match.group(1) if match else "Unknown"),
                       "ssid": status.get("ssid", ""), "frequency": status.get("freq", ""),
                       "security": status.get("key_mgmt", ""), "bssid": status.get("bssid", ""),
                       "pmf": status.get("pmf", ""), "portal": portal_label(name)})
    return result


def bluetooth():
    nodes = output("/usr/sbin/hccontrol", "read_node_list", timeout=2)
    names = {name for line in (nodes or "").splitlines() for name in line.split()[:1]
             if CONTROLLER.fullmatch(name)}
    # The read-only USB driver inventory also works when HCI sockets require
    # an administrator. A privileged scan still verifies the actual node.
    devices = output("/sbin/sysctl", "-i", "dev.ubt")
    for match in re.finditer(r"^dev\.ubt\.([0-9]+)\.%desc:", devices or "", re.M):
        names.add(f"ubt{match.group(1)}hci")
    return [{"node": name, "available": bool(nodes and re.search(r"^\s*" + re.escape(name) + r"\b", nodes, re.M))}
            for name in sorted(names)]


def audio():
    values = fields(output("/usr/local/bin/pactl", "info", timeout=2), ":")
    name = values.get("Server Name", "")
    forced = None
    if "PipeWire" in name:
        settings = output("/usr/local/bin/pw-metadata", "-n", "settings", "0", timeout=2)
        match = re.search(r"key:'clock\.force-quantum' value:'([0-9]{1,9})'", settings or "")
        if match:
            forced = int(match[1])
    return {"server": name, "pipewire": "PipeWire" in name, "forced_quantum": forced,
            "sink": values.get("Default Sink", ""), "source": values.get("Default Source", "")}


def storage():
    return zfsmgr.probe(timeout=3)


def pci_devices(text):
    """Keep display, network, USB, bridge and assigned PCI functions."""
    if text is None:
        return None
    rows = []
    current = None
    for line in text.splitlines():
        if line.startswith((" ", "\t")):
            match = re.fullmatch(r"\s*(vendor|device)\s*=\s*'(.+)'", line)
            if current is not None and match:
                current[match[1]] = match[2]
            continue
        current = None
        header = re.match(r"(\w+\d+)@(pci\d+:\d+:\d+:\d+):\s+", line)
        props = dict(re.findall(r"\b(class|vendor|device)=0x([0-9a-fA-F]+)", line))
        if not header or len(props) != 3:
            continue
        unit, address = header.groups()
        code = props["class"].lower()
        kind = {"0600": "bridge", "0c03": "usb"}.get(code[:4])
        kind = kind or {"03": "graphics", "02": "network"}.get(code[:2])
        if not kind and not re.fullmatch(r"ppt\d+", unit):
            continue
        current = {"unit": unit, "address": address, "kind": kind or "other",
                   "id": props["vendor"] + ":" + props["device"]}
        rows.append(current)
    return rows


def passthrough(values):
    """Only a confirmed empty owner and a positive availability allow idle."""
    units = {}
    for key, value in values.items():
        match = re.fullmatch(r"dev\.ppt\.(\d+)\.(vm|available|reset_error|needs_bus_reset)", key)
        if match:
            units.setdefault("ppt" + match[1], {})[match[2]] = value
    result = {}
    for unit, info in units.items():
        owner = info.get("vm")
        if owner:
            state = "assigned"
        elif info.get("needs_bus_reset") == "1" or info.get("reset_error", "0") != "0":
            state = "recovery"
        elif owner is None or info.get("available") not in ("0", "1"):
            state = "unknown"
        else:
            state = "idle" if info["available"] == "1" else "busy"
        result[unit] = {"state": state, "owner": owner or ""}
    return result


def usb_devices(text, tree=None):
    # usbconfig can return success with no usable device handles. devinfo
    # exposes attached drivers without granting access to the USB endpoints.
    if tree is None and (text is None or "lack of permissions" in text):
        return None
    devices = {}
    for line in (text or "").splitlines():
        match = re.match(r"^(ugen\d+\.\d+): <(.+)> at usbus\d+\b", line)
        if not match or "root hub" in match[2].lower():
            continue
        speed = re.search(r"\bspd=\w+ \(([^()]+)\)", line)
        devices[match[1]] = {"port": match[1], "name": match[2], "speed": speed[1] if speed else ""}
    for line in (tree or "").splitlines():
        # Never forward the raw PnP data, which can include a serial number.
        desc = re.match(r"^\s*\w+\d+ <([^>]+)> ", line)
        port = re.search(r"\bugen=(ugen\d+\.\d+)\b", line)
        if not desc or not port or "root hub" in desc[1].lower():
            continue
        name = desc[1].partition(", class ")[0]
        devices.setdefault(port[1], {"port": port[1], "name": name, "speed": ""})
    return list(devices.values())


def vulkan_devices(text):
    # Parse a single device at a time. A CPU ICD alongside a discrete GPU
    # should never supply the name, type or API version of its neighbour.
    if text is None:
        return None
    devices = []
    for section in re.split(r"(?m)^\s*GPU\d+:\s*$", text)[1:]:
        device = fields(section, "=")
        if device.get("deviceName") and device.get("deviceType"):
            devices.append({"name": device["deviceName"], "type": device["deviceType"],
                            "api": device.get("apiVersion", ""), "driver": device.get("driverName", "")})
    return devices


def hardware():
    # This inventory is only requested while the hardware page is open.
    # No bus scans, module loads or controller configuration changes.
    with ThreadPoolExecutor(max_workers=5) as pool:
        pci = pool.submit(output, "/usr/sbin/pciconf", "-lv")
        usb = pool.submit(output, "/usr/sbin/usbconfig", "list")
        tree = pool.submit(output, "/usr/sbin/devinfo", "-v")
        jails = pool.submit(output, "/usr/sbin/jls", "-n", "jid")
        firmware = pool.submit(output, "/bin/kenv", "-q", "smbios.bios.version")
        values = fields(output("/sbin/sysctl", "-i", "machdep.bootmethod", "kern.vm_guest",
                               "kern.features.linux64", "net.wlan.devices", "dev.ppt",
                               "hw.vmm.ppt.devices"), ":")
        jail_rows = jails.result()
        return {"version": 1, "boot": values.get("machdep.bootmethod"),
                "firmware": (firmware.result() or "").strip(), "guest": values.get("kern.vm_guest"),
                "pci": pci_devices(pci.result()), "usb": usb_devices(usb.result(), tree.result()),
                "ppt": passthrough(values), "ppt_count": integer(values, "hw.vmm.ppt.devices"),
                "wireless": values.get("net.wlan.devices", "").split(),
                "linux64": values.get("kern.features.linux64") == "1",
                "userland": os.access("/compat/linux/bin/sh", os.X_OK),
                "linux_python": os.access("/compat/linux/usr/bin/python3", os.X_OK),
                "vmm": os.path.exists("/dev/vmmctl"),
                "bhyve": os.access("/usr/sbin/bhyve", os.X_OK),
                "jails": (len(re.findall(r"(?m)^jid=\d+\s*$", jail_rows))
                          if jail_rows is not None else None)}


def collect(workstation=False):
    with ThreadPoolExecutor(max_workers=8 if workstation else 5) as pool:
        if workstation:
            # Keep Core and the frequently polled panel free of peripheral probes.
            import akitalabs
            import devices
            import gnupgsettings
            import networksettings
            peripherals = pool.submit(devices.inventory)
            connections = pool.submit(networksettings.inventory, output)
            gnupg = pool.submit(gnupgsettings.inventory, output)
            akita = pool.submit(akitalabs.inventory)
        host = pool.submit(host_values)
        wifi = pool.submit(wireless)
        ble = pool.submit(bluetooth)
        sound = pool.submit(audio)
        zfs = pool.submit(storage)
        result = host.result()
        if workstation:
            result.update(devices=peripherals.result(), connections=connections.result(),
                          gnupg=gnupg.result(), akita=akita.result())
        result.update({"version": 1, "wifi": wifi.result(), "bluetooth": ble.result(),
                       "audio": sound.result(), "zfs": zfs.result()})
    return result


if __name__ == "__main__":
    from http.client import HTTPException
    import signal
    import sys

    if len(sys.argv) == 1:
        print(json.dumps(collect(), ensure_ascii=True))
    elif sys.argv[1:] == ["--workstation"]:
        try:
            print(json.dumps(collect(workstation=True)))
        except ModuleNotFoundError as error:
            if error.name not in ("networksettings", "devices", "gnupgsettings", "akitalabs"):
                raise
            sys.exit("This inventory requires the Workstation desktop tools.")
    elif sys.argv[1:] == ["--hardware"]:
        print(json.dumps(hardware()))
    elif sys.argv[1:] == ["--vulkan"]:
        # Never load display drivers as a side effect of periodic refresh.
        summary = output("/usr/local/bin/vulkaninfo", "--summary", timeout=12)
        print(json.dumps({"version": 1, "devices": vulkan_devices(summary)}))
    elif len(sys.argv) == 4 and sys.argv[1] == "--portal":
        signal.alarm(15)
        try:
            print(json.dumps(portal_check(*sys.argv[2:])))
        except (HTTPException, ValueError, OSError, RecursionError):
            sys.exit("Cannot verify this portal. Check the network, route and certificate.")
    else:
        sys.exit(2)
