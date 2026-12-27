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
        info = output("/sbin/ifconfig", name) or ""
        status = fields(output("/usr/sbin/wpa_cli", "-i", name, "status", timeout=2), "=")
        match = re.search(r"^\s*status:\s*(.*)$", info, re.M)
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
    return {"server": name, "pipewire": "PipeWire" in name,
            "sink": values.get("Default Sink", ""), "source": values.get("Default Source", "")}


def storage():
    return zfsmgr.probe(timeout=3)


def collect():
    with ThreadPoolExecutor(max_workers=5) as pool:
        host = pool.submit(host_values)
        wifi = pool.submit(wireless)
        ble = pool.submit(bluetooth)
        sound = pool.submit(audio)
        zfs = pool.submit(storage)
        result = host.result()
        result.update({"version": 1, "wifi": wifi.result(), "bluetooth": ble.result(),
                       "audio": sound.result(), "zfs": zfs.result()})
    return result


if __name__ == "__main__":
    from http.client import HTTPException
    import signal
    import sys

    if len(sys.argv) == 1:
        print(json.dumps(collect(), ensure_ascii=True))
    elif len(sys.argv) == 4 and sys.argv[1] == "--portal":
        signal.alarm(15)
        try:
            print(json.dumps(portal_check(*sys.argv[2:])))
        except (HTTPException, ValueError, OSError, RecursionError):
            sys.exit("Cannot verify this portal. Check the network, route and certificate.")
    else:
        sys.exit(2)
