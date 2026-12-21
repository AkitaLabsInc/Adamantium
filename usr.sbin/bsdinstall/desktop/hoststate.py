#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Small read-only desktop inventory for the session and workspace controls."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess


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
                       "security": status.get("key_mgmt", "")})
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


def collect():
    with ThreadPoolExecutor(max_workers=4) as pool:
        host = pool.submit(host_values)
        wifi = pool.submit(wireless)
        ble = pool.submit(bluetooth)
        sound = pool.submit(audio)
        result = host.result()
        result.update({"version": 1, "wifi": wifi.result(), "bluetooth": ble.result(),
                       "audio": sound.result()})
    return result


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=True))
