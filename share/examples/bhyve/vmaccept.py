#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify guest devices and repeatedly exercise managed bhyve recovery."""

import argparse
import csv
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace


OS_NAMES = ("cachyos", "fedora", "debian", "windows", "openbsd")
RECOVERY_MODES = ("shutdown", "poweroff", "vmm-crash")
PROFILE_ROOT = Path("/etc/bhyve")
RUNTIME = Path("/var/run/bhyve-profile")
VMM = Path("/dev/vmm")
CTL = "/usr/local/sbin/desktopctl"
RUNNER = "/usr/local/sbin/vmprofile"
NAME = re.compile(r"[a-zA-Z0-9_.][a-zA-Z0-9_.-]*\Z")
DEVICE_ID = re.compile(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\Z")
GPU_VENDORS = {"nvidia": "10de", "amd": "1002"}


class AcceptanceError(Exception):
    pass


class EvidencePending(AcceptanceError):
    pass


def run(*args, timeout=15, required=True):
    result = subprocess.run(args, text=True, errors="replace", capture_output=True,
                            timeout=timeout, check=False)
    if required and result.returncode:
        raise AcceptanceError(f"{args[0]}: {result.stderr.strip() or result.returncode}")
    return {"status": result.returncode, "output": result.stdout.strip(),
            "error": result.stderr.strip()}


def save_report(path, report):
    data = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if str(path) == "-":
        print(data, end="")
        return
    file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        # Windows needs the temporary handle closed before replacing the file.
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def probe(commands):
    results = {}
    for name, args in commands.items():
        if not shutil.which(args[0]):
            results[name] = {"status": None, "error": f"{args[0]} unavailable"}
            continue
        try:
            results[name] = run(*args, required=False, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            results[name] = {"status": None, "error": str(exc)}
    return results


def guest_os():
    system = platform.system()
    if system == "Linux":
        return platform.freedesktop_os_release().get("ID", "linux").lower()
    if system == "Windows":
        version = sys.getwindowsversion()
        # Windows 11 retains the 10.0 NT version and starts at build 22000.
        return "windows" if version.build >= 22000 else "windows-older"
    return system.lower()


def environment(inventory, system):
    """Use reported hypervisor identity rather than the requested capture label."""
    result = inventory.get("virtualization", {})
    output = result.get("output", "").strip().lower()
    if system == "Windows":
        try:
            info = json.loads(result.get("output", ""))
        except (ValueError, TypeError):
            return "unknown"
        if not isinstance(info, dict):
            return "unknown"
        output = f"{info.get('Manufacturer', '')} {info.get('Model', '')}".lower()
        if "bhyve" in output:
            return "bhyve"
        if "qemu" in output or "kvm" in output:
            return "kvm"
        if info.get("HypervisorPresent") is False:
            return "bare-metal"
        return "unknown"
    if result.get("status") == 0 or (system == "Linux" and result.get("status") == 1):
        if output == "none":
            return "bare-metal"
        if "bhyve" in output:
            return "bhyve"
        if "qemu" in output or "kvm" in output:
            return "kvm"
        if output:
            return output if system in ("FreeBSD", "Linux") else "unknown"
    cpu = inventory.get("cpu", {}).get("output", "").lower()
    if re.search(r"hypervisor vendor:\s*bhyve", cpu):
        return "bhyve"
    if re.search(r"hypervisor vendor:\s*(?:kvm|qemu)", cpu):
        return "kvm"
    return "unknown"


def gpu_ids(gpu, pci):
    prefix = GPU_VENDORS[gpu] + ":"
    return {value.lower() for value in pci if value.lower().startswith(prefix)}


def windows_adapter(result, gpu, pci):
    """Check the selected display controller, including Device Manager errors."""
    if result.get("status") != 0 or not pci:
        return None
    try:
        devices = json.loads(result.get("output", ""))
    except (ValueError, TypeError):
        return None
    if isinstance(devices, dict):
        devices = [devices]
    if not isinstance(devices, list):
        return None
    vendor, product = pci.split(":")
    pattern = rf"PCI\\VEN_{vendor}&DEV_{product}(?:&|\\|$)"
    matches = [d for d in devices if isinstance(d, dict) and
               re.match(pattern, str(d.get("PNPDeviceID")), re.I)]
    # A working secondary card must not mask a failed controller of the
    # same model. Vendor and device ID cannot distinguish identical cards.
    if len(matches) != 1:
        return None
    device = matches[0]
    code = device.get("ConfigManagerErrorCode")
    vendor_name = r"\bNVIDIA\b" if gpu == "nvidia" else r"\b(?:AMD|Advanced Micro Devices)\b"
    if (type(code) is int and code == 0 and device.get("Status") == "OK" and
            re.search(vendor_name, str(device.get("AdapterCompatibility")), re.I) and
            re.fullmatch(r"\d+(?:\.\d+)+", str(device.get("DriverVersion")))):
        return device
    return None


def windows_display(result, gpu, pci):
    return bool(windows_adapter(result, gpu, pci))


def nvidia_display(result, pci):
    """Match NVIDIA-SMI's combined device/vendor register to the selected GPU."""
    if result.get("status") != 0 or not pci or not pci.startswith("10de:"):
        return None
    try:
        rows = list(csv.reader(result.get("output", "").splitlines(),
                               skipinitialspace=True, strict=True))
    except csv.Error:
        return None
    matches = []
    for row in rows:
        if len(row) != 4 or row[3].strip().lower() != "0x" + pci[5:] + pci[:4]:
            continue
        name, driver, address = (s.strip() for s in row[:3])
        if (not name or not re.fullmatch(r"\d+(?:\.\d+)+", driver) or
                not re.fullmatch(r"(?:[0-9a-f]{4}){1,2}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]",
                                 address, re.I)):
            return None
        matches.append({"name": name, "driver": driver, "guest_bus": address})
    return matches[0] if len(matches) == 1 else None


def linux_amd_driver(result, pci):
    if result.get("status") != 0 or not pci:
        return False
    # lspci -nnk lists subsystem IDs and kernel modules on continuation
    # lines. Only the bound driver on this display function qualifies.
    matches = [block for block in re.split(r"(?m)^(?=\S)", result.get("output", ""))
               if re.match(rf".*\[03[0-9a-f]{{2}}\]:.*\[{pci}\]", block, re.I)]
    return len(matches) == 1 and bool(re.search(
        r"(?m)^\s*Kernel driver in use:\s*amdgpu\s*$", matches[0]))


def vulkan_devices(output, gpu, pci=()):
    """Match each driver to its own device, including on mixed GPU desktops."""
    if gpu not in GPU_VENDORS and gpu != "venus":
        return []
    requested = gpu_ids(gpu, pci) if gpu in GPU_VENDORS else set()
    sections = re.split(r"(?m)^\s*GPU(\d+):\s*$", output)
    # A summary without numbered sections can identify a driver but cannot
    # safely select an adapter for a frame workload.
    devices = zip(sections[1::2], sections[2::2]) if len(sections) > 1 else [(None, output)]
    matches = []
    for index, section in devices:
        fields = dict(re.findall(r"(?m)^[ \t]*(\w+)[ \t]*=[ \t]*(.*)$", section))
        kind = fields.get("deviceType", "").strip().upper()
        name = fields.get("deviceName", "")
        driver = fields.get("driverName", "") + " " + fields.get("driverID", "")
        if kind.endswith("_CPU") or re.search(r"llvmpipe|lavapipe|swiftshader|softpipe",
                                              name + " " + driver, re.I):
            continue
        venus = re.search(r"\b(?:(?:VK_)?DRIVER_ID_MESA_)?VENUS\b", driver, re.I)
        # A Venus device can include the host's physical GPU in its name.
        identity = None
        if gpu in GPU_VENDORS:
            if venus or not kind.endswith(("_DISCRETE_GPU", "_INTEGRATED_GPU")):
                continue
            try:
                vendor = int(fields["vendorID"], 16)
                product = int(fields["deviceID"], 16)
            except (KeyError, ValueError):
                continue
            identity = f"{vendor:04x}:{product:04x}"
            if (not DEVICE_ID.fullmatch(identity) or identity[:4] != GPU_VENDORS[gpu] or
                    (requested and identity not in requested)):
                continue
        elif not venus:
            continue
        matches.append((int(index) if index is not None else None, identity))
    return matches


def vulkan_device(matches):
    if len(matches) != 1 or matches[0][0] is None:
        raise AcceptanceError("GPU workload requires an unambiguous selected Vulkan device")
    return matches[0][0]


def disk_check(directory):
    # A new temporary file tests the actual filesystem selected by the guest.
    data = os.urandom(1024 * 1024)
    expected = hashlib.sha256(data * 16).digest()
    with tempfile.TemporaryFile(dir=directory) as file:
        for _ in range(16):
            file.write(data)
        file.flush()
        os.fsync(file.fileno())
        file.seek(0)
        return hashlib.sha256(file.read()).digest() == expected


def guest_check(args):
    system = platform.system()
    commands = {"gpu": ["nvidia-smi", "--query-gpu=name,driver_version,pci.bus_id",
                        "--format=csv,noheader"], "vulkan": ["vulkaninfo", "--summary"]}
    if system == "Linux":
        commands.update(pci=["lspci", "-nnk"], usb=["lsusb"], usb_tree=["lsusb", "-t"],
                        cpu=["lscpu"], disks=["lsblk"], interfaces=["ip", "-brief", "address"],
                        gl=["glxinfo", "-B"], virtualization=["systemd-detect-virt", "--vm"])
    elif system == "OpenBSD":
        commands.update(pci=["pcidump", "-v"], usb=["usbdevs", "-v"],
                        interfaces=["ifconfig", "-a"], cpu=["sysctl", "hw"],
                        gl=["glxinfo", "-B"], virtualization=["sysctl", "-n", "hw.vendor", "hw.product"])
    elif system == "Windows":
        powershell = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
        if args.gpu in GPU_VENDORS:
            commands["windows_boot"] = powershell + [
                "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | "
                "Select-Object BuildNumber,ProductType,"
                "@{Name='BootTime';Expression={$_.LastBootUpTime.ToFileTimeUtc()}} | ConvertTo-Json"]
            if args.gpu == "nvidia":
                commands["gpu"][1] += ",pci.device_id"
            commands["display"] = powershell + [
                "Get-CimInstance Win32_VideoController -ErrorAction Stop | "
                "Select-Object PNPDeviceID,Name,AdapterCompatibility,DriverVersion,"
                "Status,ConfigManagerErrorCode | ConvertTo-Json"]
        commands.update(pci=powershell + ["Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'PCI*' | Select-Object Status,InstanceId,FriendlyName | ConvertTo-Json"],
                        usb=powershell + ["Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'USB*' | Select-Object Status,InstanceId,FriendlyName | ConvertTo-Json"],
                        interfaces=powershell + ["Get-NetAdapter | Select-Object Name,Status,LinkSpeed | ConvertTo-Json"],
                        cpu=powershell + ["Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors | ConvertTo-Json"],
                        virtualization=powershell + ["Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,HypervisorPresent | ConvertTo-Json"])
    results = probe(commands)
    actual = guest_os()
    actual_environment = environment(results, system)
    checks = {"operating_system": actual == args.os, "cpu": bool(os.cpu_count())}
    expected_environment = getattr(args, "environment", None)
    if expected_environment:
        checks["environment"] = actual_environment == expected_environment
    try:
        checks["disk_read_write"] = disk_check(args.scratch)
    except OSError as exc:
        checks["disk_read_write"] = False
        results["disk_error"] = str(exc)
    for kind in ("pci", "usb"):
        output = results.get(kind, {}).get("output", "").lower()
        for value in getattr(args, kind):
            vendor, product = value.lower().split(":")
            if system == "Windows":
                prefix, suffix = ("ven", "dev") if kind == "pci" else ("vid", "pid")
                found = f"{prefix}_{vendor}&{suffix}_{product}" in output
            elif system == "OpenBSD":
                if kind == "pci":
                    found = bool(re.search(rf"vendor id:\s*(?:0x)?{vendor}[^\n]*product id:\s*(?:0x)?{product}\b", output))
                else:
                    found = any(re.search(rf"\b(?:0x)?{vendor}\b", line) and
                                re.search(rf"\b(?:0x)?{product}\b", line)
                                for line in output.splitlines())
            else:
                found = value.lower() in output
            checks[f"{kind}_{value}"] = found
    gpu_pci = None
    if args.gpu in GPU_VENDORS or args.gpu == "venus":
        vulkan = results.get("vulkan", {})
        matches = vulkan_devices(vulkan.get("output", ""), args.gpu, args.pci)
        checks[args.gpu + "_vulkan"] = vulkan.get("status") == 0 and bool(matches)
        if len(matches) == 1 and vulkan.get("status") == 0:
            gpu_pci = matches[0][1]
    if args.gpu in GPU_VENDORS:
        checks["gpu_selection"] = gpu_pci is not None
        # If Vulkan failed, still diagnose the driver independently when
        # the operator requested exactly one PCI model from this vendor.
        requested = gpu_ids(args.gpu, args.pci)
        target = gpu_pci or (next(iter(requested)) if len(requested) == 1 else None)
        if system == "Windows":
            checks["windows_display"] = windows_display(results.get("display", {}), args.gpu, target)
    if args.gpu == "nvidia":
        if system == "Windows":
            checks["nvidia_driver"] = nvidia_display(results.get("gpu", {}), target) is not None
        else:
            checks["nvidia_driver"] = (results["gpu"]["status"] == 0 and
                                       bool(re.search(r"(?m)^[^,\n]+,[ \t]*\d+\b",
                                                      results["gpu"].get("output", ""))))
    elif args.gpu == "amd":
        checks["amd_driver"] = (checks.get("windows_display", False) if system == "Windows" else
                                system == "Linux" and linux_amd_driver(results.get("pci", {}), target))
    elif args.gpu == "virgl":
        gl = results.get("gl", {})
        checks["virgl_renderer"] = (gl.get("status") == 0 and bool(re.search(
            r"OpenGL renderer string:.*virgl", gl.get("output", ""), re.I)))
    frames = getattr(args, "gpu_frames", None)
    if frames:
        if args.gpu not in GPU_VENDORS and args.gpu != "venus":
            raise AcceptanceError("A Vulkan frame test requires --gpu nvidia, amd or venus")
        try:
            if (not checks[args.gpu + "_vulkan"] or not checks.get(args.gpu + "_driver", True) or
                    not checks.get("windows_display", True)):
                raise AcceptanceError("GPU workload skipped after driver or Vulkan checks failed")
            index = vulkan_device(matches)
            results["gpu_workload"] = probe({"gpu_workload": ["vkcube", "--c", str(frames),
                                                    "--gpu_number", str(index), "--suppress_popups"]})["gpu_workload"]
            results["gpu_workload"].update(gpu_number=index, requested_frames=frames)
        except AcceptanceError as exc:
            results["gpu_workload"] = {"status": None, "error": str(exc)}
        checks["gpu_workload"] = results["gpu_workload"]["status"] == 0
    if args.peer:
        if args.peer.startswith("-"):
            raise AcceptanceError("Invalid network peer")
        ping = ["ping", "-n", "3", "-w", "2000"] if system == "Windows" else ["ping", "-c", "3"]
        results["peer"] = probe({"peer": ping + [args.peer]})["peer"]
        checks["network_peer"] = results["peer"]["status"] == 0
    report = {"version": 1, "kind": "guest", "os": actual, "expected_os": args.os,
              "timestamp": time.time(), "platform": platform.platform(), "environment": actual_environment,
              "requirements": {"pci": args.pci, "usb": args.usb, "gpu": args.gpu,
                               "peer": args.peer, "gpu_frames": frames},
              "checks": checks, "passed": all(checks.values()), "inventory": results}
    if gpu_pci:
        report["gpu_pci"] = gpu_pci
    save_report(args.output, report)
    return report["passed"]


def valid_name(value):
    if value in (".", "..") or not NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("invalid VM or profile name")
    return value


def device_id(value):
    if not DEVICE_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("use hexadecimal vendor:device IDs")
    return value.lower()


def pci_selector(value):
    # Match the selectors accepted by vmprofile.sh.
    match = re.fullmatch(r"pci0:(0|[1-9][0-9]{0,2}):(0|[1-9][0-9]?):[0-7]", value)
    if not match or int(match[1]) > 255 or int(match[2]) > 31:
        raise argparse.ArgumentTypeError("use a host selector such as pci0:2:0:0")
    return value


def read_profile(name):
    path = PROFILE_ROOT / (name + ".profile")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise AcceptanceError("The test requires a trusted root-owned profile")
    vm, devices = None, []
    for line in path.read_text().splitlines():
        key, _, value = line.partition("=")
        if key == "vm":
            if value in (".", "..") or not NAME.fullmatch(value):
                raise AcceptanceError("The profile has an invalid VM name")
            vm = value
        elif key == "device":
            devices.append(value.split()[0])
    if vm is None:
        raise AcceptanceError("The profile needs an explicit VM name")
    return path, vm, devices


def journals(vm):
    shared = RUNTIME / "active"
    own = RUNTIME / "guests" / vm / "active"
    result = [own] if own.exists() else []
    try:
        if (shared / "vm").read_text().strip() == vm:
            result.append(shared)
    except FileNotFoundError:
        pass
    return result


def pci_state(devices, *, intx_device=None):
    inventory = run("pciconf", "-l")["output"].splitlines()
    result = {}
    for bdf in devices:
        line = next((line for line in inventory if line.split()[0].endswith("@" + bdf + ":")), None)
        if line is None:
            raise AcceptanceError(f"PCI function disappeared: {bdf}")
        unit = line.partition("@")[0]
        identity = run("pciconf", "-r", bdf, "0")["output"].lower()
        path = run("devinfo", "-p", bdf)["output"].split()
        state = {"id": identity, "driver": re.sub(r"\d+$", "", unit), "path": path}
        kind = re.search(r"\bclass=0x([0-9a-fA-F]{6})\b", line)
        if kind:
            state["class"] = kind[1].lower()
        if state.get("class", "").startswith("03"):
            board = re.search(r"\bsubvendor=0x([0-9a-f]{4})\s+subdevice=0x([0-9a-f]{4})\b",
                              line, re.I)
            if board:
                state["subsystem"] = f"{board[1]}:{board[2]}".lower()
        if unit.startswith("ppt"):
            prefix = "dev.ppt." + unit[3:]
            for field in ("vm", "available", "reset_error", "reset_method", "needs_bus_reset"):
                state[field] = run("sysctl", "-n", f"{prefix}.{field}")["output"]
            if bdf == intx_device:
                counters = run("sysctl", "-n", prefix + ".intx_interrupts",
                               prefix + ".intx_rearms")["output"].split()
                if len(counters) != 2 or not all(c.isdecimal() for c in counters):
                    raise AcceptanceError(f"Unreadable PPT INTx counters: {bdf}")
                state.update(ppt_unit=unit, intx_interrupts=int(counters[0]),
                             intx_rearms=int(counters[1]))
        if len(path) > 2 and re.fullmatch(r"pcib\d+", path[2]):
            prefix = "dev.pcib." + path[2][4:]
            state["bridge"] = run("sysctl", "-i", prefix + ".reset_count",
                                  prefix + ".reset_failures", prefix + ".reset_method",
                                  prefix + ".reset_error")["output"]
        result[bdf] = state
    return result


def pci_identity(device):
    # devinfo -p starts with the driver unit, which changes when binding
    # ppt. The upstream bus and bridge path must stay the same.
    return (device["id"], device.get("class"), device.get("subsystem"),
            device.get("path", [])[1:])


def check_ppt_reset(bdf, device):
    if device.get("reset_error", "0") != "0" or device.get("needs_bus_reset", "0") != "0":
        raise AcceptanceError(f"PCI reset error or pending bus reset: {bdf}")


def require_pci_capture(devices, *, baseline=False):
    # Older reports can still be inspected outside Workstation qualification.
    # For qualification, missing observations cannot stand in for a clean reset.
    for bdf, device in devices.items():
        path = device.get("path")
        if (not isinstance(path, list) or len(path) < 3 or
                not all(isinstance(unit, str) and unit.strip() for unit in path)):
            raise EvidencePending(f"Missing PCI device, bus or bridge path: {bdf}")
        if device.get("driver") == "ppt":
            for field in ("vm", "available", "reset_error", "needs_bus_reset"):
                if not isinstance(device.get(field), str):
                    raise EvidencePending(f"Missing PPT {field}: {bdf}")
            if baseline:
                check_ppt_reset(bdf, device)
                if device["available"] != "1" or device["vm"]:
                    raise AcceptanceError(f"PCI function unavailable before recovery test: {bdf}")


def confirm_assigned(before, assigned, vm):
    if assigned.keys() != before.keys() or (before and not vm):
        raise AcceptanceError("Incomplete VM or PCI assignment")
    for bdf, state in before.items():
        actual = assigned[bdf]
        if (pci_identity(state) != pci_identity(actual) or actual.get("driver") != "ppt" or
                actual.get("vm") != vm or actual.get("available", "0") != "0"):
            raise AcceptanceError(f"Missing exclusive PCI device assignment: {bdf}")
        check_ppt_reset(bdf, actual)


def confirm_restored(before, after):
    if after.keys() != before.keys():
        raise AcceptanceError("Restored PCI functions differ from the baseline")
    for bdf, state in before.items():
        actual = after[bdf]
        if pci_identity(state) != pci_identity(actual) or state["driver"] != actual["driver"]:
            raise AcceptanceError(f"Device ownership or identity was not restored: {bdf}")
        if actual["driver"] == "ppt":
            check_ppt_reset(bdf, actual)
            if actual.get("available") != "1" or actual.get("vm") != "":
                raise AcceptanceError(f"PCI function unavailable after recovery: {bdf}")


def worker_pid(runner, vm):
    # The owned runner starts a bhyve monitor, which forks the VM worker.
    # Verify both parent relationships and the worker's VM-specific title.
    output = run("ps", "-axww", "-o", "pid=,ppid=,comm=,args=")["output"]
    processes = [line.split(None, 3) for line in output.splitlines()]
    monitors = {row[0] for row in processes if len(row) == 4 and
                row[1] == str(runner) and row[2] == "bhyve"}
    workers = [int(row[0]) for row in processes if len(row) == 4 and row[1] in monitors and
               row[2] == "bhyve" and row[3].strip() in
               (f"bhyve: {vm}", f"bhyve: {vm} (bhyve)")]
    return workers[0] if len(workers) == 1 else None


def wait_ready(proc, vm, args, cycle):
    deadline = time.monotonic() + args.timeout
    last_check_error = "Guest readiness timed out"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AcceptanceError(f"Profile exited before guest readiness ({proc.returncode})")
        if (VMM / vm).exists() and worker_pid(proc.pid, vm):
            try:
                if args.ssh:
                    # PPT units can change on each boot. Resolve the BDF again
                    # immediately before each attempt, including SSH retries.
                    target = getattr(args, "intx_device", None)
                    if target:
                        cycle["intx_before"] = pci_state([target], intx_device=target)
                    # The configured SSH target must use a verified host key.
                    check = run("ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                                "-o", "ConnectTimeout=5",
                                "--", args.ssh, args.guest_command, timeout=60, required=False)
                    if check["status"] == 0:
                        report = json.loads(check["output"])
                        if (report.get("kind") != "guest" or report.get("os") != args.os or
                                report.get("passed") is not True):
                            raise AcceptanceError("Guest acceptance checks did not pass")
                        return report
                    if check["status"] != 255:
                        last_check_error = "Guest acceptance failed: " + check["output"][:4096]
                else:
                    reply = run(CTL, "vm-agent", vm, "info", timeout=30, required=False)
                    if reply["status"] == 0:
                        info = json.loads(reply["output"])
                        osinfo = info.get("os", {})
                        guest_id = osinfo.get("id", "").lower()
                        if args.os == "windows":
                            matches = guest_id == "mswindows" and (osinfo.get("version-id") == "11" or
                                      "windows 11" in osinfo.get("pretty-name", "").lower())
                        else:
                            matches = guest_id == args.os
                        if not matches:
                            raise AcceptanceError(f"Unexpected guest identity: {osinfo}")
                        return info
            except (subprocess.TimeoutExpired, OSError):
                pass
        time.sleep(1)
    raise AcceptanceError(last_check_error)


def stop_guest(proc, vm, args):
    if args.mode == "shutdown":
        if args.ssh:
            # The explicitly selected guest SSH account must permit shutdown.
            run("ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                "-o", "ConnectTimeout=5", "--",
                args.ssh, args.shutdown_command, timeout=15, required=False)
        else:
            run(CTL, "vm-agent", vm, "shutdown", timeout=15)
    elif args.mode == "poweroff":
        run("bhyvectl", f"--vm={vm}", "--force-poweroff")
    else:
        pid = worker_pid(proc.pid, vm)
        if pid is None or proc.poll() is not None:
            raise AcceptanceError("Cannot verify the owned bhyve worker for crash injection")
        os.kill(pid, signal.SIGKILL)


def finish_failed_cycle(proc, vm, args, cycle):
    try:
        if proc.poll() is None and worker_pid(proc.pid, vm):
            if args.allow_crash:
                run("bhyvectl", f"--vm={vm}", "--force-poweroff")
            elif args.ssh and args.shutdown_command:
                run("ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                    "-o", "ConnectTimeout=5", "--", args.ssh, args.shutdown_command,
                    required=False)
            else:
                run(CTL, "vm-agent", vm, "shutdown")
            proc.wait(timeout=args.timeout)
        if proc.poll() is not None and not (VMM / vm).exists() and journals(vm):
            cycle["recovery_retry"] = run(RUNNER, "recover", vm, timeout=args.timeout,
                                          required=False)
    except (AcceptanceError, OSError, subprocess.SubprocessError) as exc:
        cycle["cleanup_error"] = str(exc)
    if proc.poll() is None:
        cycle["runner_pid"] = proc.pid


def host_id():
    # Link a wireless run and all recovery modes to the same installation
    # and kernel build, without copying the machine UUID into the reports.
    uuid = run("sysctl", "-n", "kern.hostuuid", required=False)["output"].lower()
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", uuid) or \
            len(set(uuid.replace("-", ""))) < 2:
        return None
    kernel = run("sysctl", "-n", "kern.version")["output"]
    return hashlib.sha256((uuid + "\n" + kernel).encode()).hexdigest()


def wireless_sample(interface, peer):
    route = run("route", "-n", "get", str(peer), required=False)
    if route["status"] or not re.search(r"(?m)^\s*interface:\s*" + re.escape(interface) + r"\s*$", route["output"]):
        raise AcceptanceError("The test peer is routed through another interface")
    status = run("wpa_cli", "-i", interface, "status")["output"]
    fields = dict(line.split("=", 1) for line in status.splitlines() if "=" in line)
    ap = fields.get("bssid", "").lower()
    if not re.fullmatch(r"[0-9a-f][02468ace](?::[0-9a-f]{2}){5}", ap) or ap == "00:00:00:00:00:00":
        raise AcceptanceError("No associated access point reported")
    # Compare APs locally. Never persist SSIDs, addresses or credentials.
    keys = ("wpa_state", "freq", "key_mgmt", "pmf", "sae_h2e", "pairwise_cipher", "group_cipher")
    return ap, {key: fields.get(key) for key in keys}


def workstation_evidence(report):
    if report.get("kind") != "workstation":
        raise AcceptanceError("Expected a Workstation host report")
    if report.get("host_environment") != "bare-metal" or not report.get("host_id"):
        raise EvidencePending("Requires an identified physical FreeBSD host")
    if report.get("passed") is not True or report.get("error"):
        raise AcceptanceError(report.get("error") or "Workstation check did not complete")
    return {"host_id": report["host_id"], **wifi_evidence(report["wifi"])}


def wifi_evidence(wifi):
    if (not re.fullmatch(r"wlan\d+", wifi["interface"]) or wifi.get("same_ap") is not True or wifi["sent"] != 10 or
            wifi["received"] != 10 or wifi["before"] != wifi["after"]):
        raise AcceptanceError("Wireless path changed or lost packets")
    link = wifi["before"]
    key, pmf, freq = link["key_mgmt"], link.get("pmf"), int(link["freq"])
    modern = ("SAE", "SAE-EXT-KEY", "OWE", "WPA2-EAP-SHA256")
    ciphers = ("CCMP", "CCMP-256", "GCMP", "GCMP-256")
    if (link["wpa_state"] != "COMPLETED" or not (2400 <= freq <= 2500 or 4900 <= freq <= 7125) or
            any(link.get(field) not in ciphers for field in ("pairwise_cipher", "group_cipher")) or
            key not in (*modern, "WPA2-PSK", "WPA2-EAP", "WPA2/IEEE 802.1X/EAP") or
            (key in modern and pmf not in ("1", "2")) or
            (freq >= 5925 and (key not in modern or pmf != "2"))):
        raise AcceptanceError("Missing secure Wi-Fi association or required protected management frames")
    if freq >= 5925 and key in ("SAE", "SAE-EXT-KEY") and link.get("sae_h2e") != "1":
        raise AcceptanceError("Capture a fresh 6 GHz SAE association with confirmed hash-to-element")
    return {"frequency_mhz": freq, "key_mgmt": key, "packets": 10}


def workstation(args):
    if platform.system() != "FreeBSD" or not re.fullmatch(r"wlan\d+", args.interface):
        raise AcceptanceError("Specify a FreeBSD wlan interface")
    peer = ipaddress.IPv4Address(args.peer)
    if peer.is_loopback or peer.is_unspecified or peer.is_multicast or peer.is_reserved:
        raise AcceptanceError("Choose a unicast Wi-Fi test peer")
    report = {"version": 1, "kind": "workstation", "timestamp": time.time(), "host_id": host_id(),
              "host_environment": environment(probe({"virtualization": ["sysctl", "-n", "kern.vm_guest"]}),
                                              "FreeBSD"), "passed": False}
    try:
        if report["host_environment"] != "bare-metal" or not report["host_id"]:
            raise EvidencePending("Requires an identified physical FreeBSD host")
        ap, before = wireless_sample(args.interface, peer)
        reply = run("ping", "-n", "-c", "10", str(peer), timeout=30, required=False)
        counts = re.search(r"(\d+) packets transmitted, (\d+) packets received", reply["output"])
        if reply["status"] or not counts:
            raise AcceptanceError("Unable to measure Wi-Fi packet delivery")
        current, after = wireless_sample(args.interface, peer)
        report["wifi"] = dict(interface=args.interface, before=before, after=after, same_ap=ap == current,
                              sent=int(counts[1]), received=int(counts[2]))
        wifi_evidence(report["wifi"])
        report["passed"] = True
    except subprocess.TimeoutExpired:
        report["error"] = "Wireless test timed out"
    except (OSError, ValueError, TypeError, AcceptanceError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
    save_report(args.output, report)
    return report["passed"]


def run_cycles(args):
    if platform.system() != "FreeBSD" or os.geteuid() != 0:
        raise AcceptanceError("Host recovery tests require root on FreeBSD")
    if args.mode != "shutdown" and not args.allow_crash:
        raise AcceptanceError("Use --allow-crash on a disposable test guest for abrupt termination")
    if args.ssh and (not args.guest_command or (args.mode == "shutdown" and not args.shutdown_command)):
        raise AcceptanceError("SSH tests require a guest-check command and, for shutdown mode, a shutdown command")
    profile, vm, devices = read_profile(args.profile)
    target = getattr(args, "intx_device", None)
    if target and (target not in devices or not args.ssh):
        raise AcceptanceError("--intx-device needs a profile device and SSH guest checks")
    if (VMM / vm).exists() or journals(vm):
        raise AcceptanceError("Stop and recover the selected profile before the test")
    run(RUNNER, "check", str(profile), timeout=60)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = pci_state(devices)
    for device in baseline.values():
        if device["id"] in ("ffffffff", "00000000", "ffff0001"):
            raise AcceptanceError("A selected PCI function is not ready")
    report = {"version": 1, "kind": "host", "profile": args.profile, "vm": vm,
              "expected_os": args.os, "mode": args.mode, "requested_cycles": args.count,
              "host": platform.platform(), "host_id": host_id(), "host_environment": environment(
                  probe({"virtualization": ["sysctl", "-n", "kern.vm_guest"]}), "FreeBSD"),
              "baseline": baseline, "cycles": [], "passed": False}
    output = args.output / "results.json"
    save_report(output, report)
    for number in range(1, args.count + 1):
        cycle = {"number": number, "passed": False}
        start = time.monotonic()
        report["cycles"].append(cycle)
        with (args.output / f"cycle-{number:04d}.log").open("x") as log:
            proc = subprocess.Popen([RUNNER, "run", str(profile)], stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            try:
                cycle["guest"] = wait_ready(proc, vm, args, cycle)
                cycle["ready_seconds"] = time.monotonic() - start
                # Sample the selected display before querying any other devices.
                order = [target] + [d for d in devices if d != target] if target else devices
                cycle["assigned"] = pci_state(order, intx_device=target)
                confirm_assigned(baseline, cycle["assigned"], vm)
                stop = time.monotonic()
                stop_guest(proc, vm, args)
                cycle["runner_status"] = proc.wait(timeout=args.timeout)
                if (args.mode != "vmm-crash" and proc.returncode != 0) or journals(vm) or (VMM / vm).exists():
                    raise AcceptanceError("The profile did not finish device recovery")
                cycle["restored"] = pci_state(devices)
                confirm_restored(baseline, cycle["restored"])
                cycle["recovery_seconds"] = time.monotonic() - stop
                cycle["passed"] = True
                print(f"Cycle {number}/{args.count}: recovered in {cycle['recovery_seconds']:.3f} seconds", flush=True)
            except (Exception, KeyboardInterrupt) as exc:
                cycle["error"] = str(exc) or type(exc).__name__
                finish_failed_cycle(proc, vm, args, cycle)
                raise
            finally:
                save_report(output, report)
    report["passed"] = True
    save_report(output, report)
    return True


def load_evidence(base, location):
    if not location:
        raise EvidencePending("Evidence path has not been configured")
    path = base / location
    with path.open(encoding="utf-8") as file:
        report = json.load(file)
    if not isinstance(report, dict) or report.get("version") != 1:
        raise AcceptanceError(f"Unsupported evidence format in {path}")
    return report


def guest_evidence(report, expected_os, requirement):
    if report.get("kind") != "guest" or report.get("os") != expected_os:
        raise AcceptanceError("Guest report has the wrong operating system")
    checks = report.get("checks", {})
    if report.get("passed") is not True or not all(value is True for value in checks.values()):
        raise AcceptanceError("Guest checks failed")
    if report.get("environment") != "bhyve":
        raise EvidencePending("A booted bhyve guest report is required")
    required = {"operating_system", "cpu", "disk_read_write", "network_peer"}
    for kind in ("pci", "usb"):
        required.update(f"{kind}_{device_id(value)}" for value in requirement.get(kind, []))
    gpu = requirement.get("gpu")
    if gpu in GPU_VENDORS:
        required.update((gpu + "_driver", gpu + "_vulkan"))
        if expected_os == "windows":
            required.add("windows_display")
        selected = report.get("gpu_pci")
        if not selected:
            raise EvidencePending("Need the PCI ID of the selected Vulkan display")
        requested = gpu_ids(gpu, requirement.get("pci", ()))
        if (not DEVICE_ID.fullmatch(selected) or selected[:4] != GPU_VENDORS[gpu] or
                (requested and selected not in requested)):
            raise AcceptanceError("Selected Vulkan display differs from requested PCI device")
    elif gpu == "virgl":
        required.add("virgl_renderer")
    elif gpu == "venus":
        required.add("venus_vulkan")
    elif gpu is not None:
        raise AcceptanceError("Invalid expected GPU renderer")
    frames = requirement.get("gpu_frames", 0)
    if frames:
        required.add("gpu_workload")
        if (report.get("requirements", {}).get("gpu_frames") or 0) < frames:
            raise EvidencePending("The Vulkan render workload needs more completed frames")
    missing = sorted(key for key in required if checks.get(key) is not True)
    if missing:
        raise EvidencePending("Missing guest checks: " + ", ".join(missing))
    return {"checks": sorted(required), "environment": report["environment"]}


def host_displays(baseline, gpu):
    """pciconf -r returns the device and vendor in one 32-bit register."""
    ids = [d["id"].lower() for d in baseline.values() if d.get("class", "").startswith("03")]
    return {value[4:] + ":" + value[:4] for value in ids if value.endswith(GPU_VENDORS[gpu])}


def recovery_evidence(report, expected_os, profile, mode, minimum, requirement=None, workstation=None):
    if (report.get("kind") != "host" or report.get("profile") != profile or
            report.get("expected_os") != expected_os or report.get("mode") != mode):
        raise AcceptanceError("Recovery evidence refers to a different profile, OS or mode")
    if report.get("host_environment") != "bare-metal":
        raise EvidencePending("Physical FreeBSD host recovery evidence is required")
    if type(minimum) is not int or minimum < 1:
        raise AcceptanceError("Invalid minimum recovery cycles")
    if workstation is not None and expected_os == "cachyos":
        minimum = max(minimum, 34 if mode == "shutdown" else 33)
    cycles = report.get("cycles", [])
    if report.get("passed") is not True or any(cycle.get("passed") is not True for cycle in cycles):
        raise AcceptanceError("A recovery cycle failed")
    if len(cycles) < minimum or len(cycles) != report.get("requested_cycles"):
        raise EvidencePending(f"Completed {len(cycles)} of {minimum} required recovery cycles")
    baseline = report["baseline"]
    requirement = requirement or {}
    if workstation is not None:
        if not workstation.get("host_id") or not report.get("host_id"):
            raise EvidencePending("Matching Workstation host evidence is required")
        if report["host_id"] != workstation["host_id"]:
            raise AcceptanceError("Different FreeBSD installation or kernel build")
        require_pci_capture(baseline, baseline=True)
        if expected_os == "cachyos":
            displays = host_displays(baseline, "nvidia")
            if (requirement.get("gpu") != "nvidia" or type(requirement.get("gpu_frames")) is not int or
                    requirement["gpu_frames"] < 1 or
                    not displays.intersection(requirement.get("pci", ())) or not requirement.get("usb") or
                    not any(d.get("class") == "0c0330" for d in baseline.values())):
                raise EvidencePending("Require the measured NVIDIA display, xHCI controller and guest USB device")
    # A device test must recheck the guest after every reset. A guest-agent
    # readiness response alone cannot establish that a driver recovered.
    verify_devices = any(requirement.get(key) for key in ("pci", "usb", "gpu", "gpu_frames"))
    gpu = requirement.get("gpu")
    if gpu in GPU_VENDORS:
        displays = host_displays(baseline, gpu)
        if not displays:
            raise EvidencePending(f"No {gpu.upper()} display in the recovery profile")
    for index, cycle in enumerate(cycles, 1):
        if cycle.get("number") != index or not cycle.get("guest"):
            raise AcceptanceError("Incomplete recovery cycle evidence")
        if verify_devices or cycle["guest"].get("kind") == "guest":
            if cycle["guest"].get("kind") != "guest":
                raise EvidencePending("Full guest device checks are required after every reset")
            guest_evidence(cycle["guest"], expected_os, requirement)
            if gpu in GPU_VENDORS and cycle["guest"]["gpu_pci"] not in displays:
                raise AcceptanceError(f"Cycle {index} used a different GPU from the host profile")
        if workstation is not None:
            require_pci_capture(cycle["assigned"])
            require_pci_capture(cycle["restored"])
        confirm_assigned(baseline, cycle["assigned"], report.get("vm"))
        confirm_restored(baseline, cycle["restored"])
    return {"cycles": len(cycles), "mode": mode, "host_environment": report["host_environment"]}


def intx_evidence(cycle, report, bdf):
    """Compare samples only within one successful guest command and PPT attachment."""
    before = cycle.get("intx_before", {})
    if bdf not in before:
        raise EvidencePending(f"Missing --intx-device {bdf} capture")
    require_pci_capture(before)
    confirm_assigned({bdf: report["baseline"][bdf]}, before, report["vm"])
    first, last = before[bdf], cycle["assigned"][bdf]
    unit = first.get("ppt_unit", "")
    if (not re.fullmatch(r"ppt\d+", unit) or last.get("ppt_unit") != unit or
            first["path"][0] != unit or last["path"][0] != unit):
        raise AcceptanceError("PPT unit changed during guest checks")
    deltas = {}
    for field in ("intx_interrupts", "intx_rearms"):
        if any(type(sample.get(field)) is not int or not 0 <= sample[field] < 2**64
               for sample in (first, last)):
            raise EvidencePending(f"Missing or invalid {field} samples")
        deltas[field] = last[field] - first[field]
        if deltas[field] < 0:
            raise AcceptanceError(f"{unit} {field} decreased during guest checks")
    return deltas


def windows_gpu_boot(guest, gpu, pci, subsystem, frames):
    """Re-evaluate the captured probes independently of the summary check flags."""
    inventory = guest.get("inventory", {})
    required = ["windows_boot", "virtualization", "pci", "display", "vulkan", "gpu_workload", "peer"]
    if gpu == "nvidia":
        required.append("gpu")
    for name in required:
        if name not in inventory:
            raise EvidencePending(f"Recapture the Windows guest with the {name} probe")
        status = inventory[name].get("status")
        if type(status) is not int or status != 0:
            raise AcceptanceError(f"Windows {name} probe failed")
    if environment(inventory, "Windows") != "bhyve":
        raise AcceptanceError("The Windows system inventory does not identify bhyve")
    boot = json.loads(inventory["windows_boot"]["output"])
    build, stamp = boot["BuildNumber"], boot["BootTime"]
    if (not re.fullmatch(r"[0-9]{5,6}", str(build)) or int(build) < 22000 or
            type(boot["ProductType"]) is not int or boot["ProductType"] != 1 or
            type(stamp) is not int or stamp <= 0):
        raise AcceptanceError("Invalid Windows 11 desktop boot evidence")
    adapter = windows_adapter(inventory["display"], gpu, pci)
    if not adapter:
        raise AcceptanceError(f"Unhealthy or ambiguous Windows display controller {pci}")
    instance = adapter["PNPDeviceID"].lower()
    # Windows puts the subsystem device before the subsystem vendor.
    board = re.fullmatch(r"pci\\ven_[0-9a-f]{4}&dev_[0-9a-f]{4}&subsys_([0-9a-f]{4})"
                         r"([0-9a-f]{4})(?:&rev_[0-9a-f]{2})?\\[^\\]+", instance)
    if not board or f"{board[2]}:{board[1]}" != subsystem:
        raise AcceptanceError(f"Windows display does not match host PCI subsystem {subsystem}")
    present = json.loads(inventory["pci"]["output"])
    if isinstance(present, dict):
        present = [present]
    devices = [d for d in present if isinstance(d, dict) and
               d.get("InstanceId", "").lower() == instance]
    if len(devices) != 1 or devices[0].get("Status") != "OK":
        raise AcceptanceError(f"Missing or unhealthy Plug and Play device for {pci}")
    index = vulkan_device(vulkan_devices(inventory["vulkan"]["output"], gpu, [pci]))
    workload = inventory["gpu_workload"]
    requested = workload.get("requested_frames")
    req = guest["requirements"]
    if (guest["checks"].get("gpu_selection") is not True or
            req.get("gpu") != gpu or pci not in req.get("pci", ()) or not req.get("peer") or
            type(workload.get("gpu_number")) is not int or workload["gpu_number"] != index or
            type(requested) is not int or requested != req["gpu_frames"] or requested < frames):
        raise AcceptanceError("Vulkan workload differs from the selected adapter or frame count")
    result = {"windows_build": int(build), "display_driver": adapter["DriverVersion"],
              "vulkan_index": index, "requested_frames": requested}
    if gpu == "nvidia":
        result["nvidia_smi"] = nvidia_display(inventory["gpu"], pci)
        if not result["nvidia_smi"]:
            raise AcceptanceError(f"NVIDIA-SMI did not identify exactly one {pci} adapter")
    return stamp, instance, result


def windows_gpu_evidence(report, profile, bdf, frames, require_intx):
    baseline = report["baseline"]
    if (not report.get("host", "").startswith("FreeBSD-") or
            not re.fullmatch("[0-9a-f]{64}", report.get("host_id") or "")):
        raise EvidencePending("A FreeBSD host identity is required")
    require_pci_capture(baseline, baseline=True)
    display = baseline.get(bdf, {})
    identity = display.get("id", "").lower()
    gpu = next((key for key, vendor in GPU_VENDORS.items() if identity.endswith(vendor)), None)
    if (not gpu or not re.fullmatch(r"[0-9a-f]{8}", identity) or
            not re.fullmatch(r"03[0-9a-f]{4}", display.get("class", ""))):
        raise AcceptanceError(f"Expected an NVIDIA or AMD host display at {bdf}")
    if sum(d.get("id", "").lower() == identity for d in baseline.values()) != 1:
        raise AcceptanceError("Multiple assigned cards share the requested PCI model")
    subsystem = display.get("subsystem", "")
    if not DEVICE_ID.fullmatch(subsystem) or subsystem[:4] in ("0000", "ffff"):
        raise EvidencePending("Recapture the host display with its PCI subsystem IDs")
    pci = identity[4:] + ":" + identity[:4]
    requirement = {"gpu": gpu, "pci": [pci], "gpu_frames": frames}
    result = recovery_evidence(report, "windows", profile, "shutdown", 2, requirement)
    boots = []
    last_boot = 0
    configuration = None
    for cycle in report["cycles"]:
        if type(cycle.get("runner_status")) is not int or cycle["runner_status"] != 0:
            raise AcceptanceError("Missing clean profile shutdown")
        require_pci_capture(cycle["assigned"])
        require_pci_capture(cycle["restored"])
        stamp, instance, boot = windows_gpu_boot(cycle["guest"], gpu, pci, subsystem, frames)
        if stamp <= last_boot:
            raise AcceptanceError("Windows boot times did not advance across recovery cycles")
        last_boot = stamp
        # PPT units and Vulkan enumeration may change on a fresh boot.
        # A different Windows build, adapter or driver needs its own run.
        current = (instance, boot["windows_build"], boot["display_driver"], boot.get("nvidia_smi"))
        if configuration is not None and current != configuration:
            raise AcceptanceError(f"Cycle {cycle['number']} changed Windows build, GPU or driver")
        configuration = current
        if require_intx or "intx_before" in cycle:
            deltas = intx_evidence(cycle, report, bdf)
            boot.update(deltas)
            if require_intx and min(deltas.values()) < 2:
                raise EvidencePending(f"Cycle {cycle['number']} lacks repeated INTx assertions and rearms")
        boots.append(boot)
    return dict(result, profile=profile, host_id=report["host_id"], device=bdf, gpu=gpu, pci=pci,
                subsystem=subsystem, require_intx=require_intx, boots=boots)


def windows_gpu(args):
    if args.output != Path("-") and args.output.resolve() == args.report.resolve():
        raise AcceptanceError("Choose a separate output file for the qualification result")
    result = evaluate(lambda: windows_gpu_evidence(
        load_evidence(args.report.parent, args.report.name), args.profile,
        args.device, args.min_frames, args.require_intx))
    save_report(args.output, {"version": 1, "kind": "windows-gpu", **result})
    return result["status"] == "passed"


def measurement(report, key):
    values = report["measurements"]
    if key in ("vr.dropped_pct", "vr.reprojected_pct"):
        vr = values["vr"]
        return 100 * vr[key.split(".")[1].removesuffix("_pct")] / vr["frames"]
    for part in key.split("."):
        values = values[part]
    return float(values)


def performance_evidence(native, guest, requirement):
    if (native.get("target") != "native" or guest.get("target") != "guest" or
            native.get("workload") != guest.get("workload") or
            native.get("settings") != guest.get("settings")):
        raise AcceptanceError("Native and guest workload/settings differ")
    for report, expected in ((native, "bare-metal"), (guest, "bhyve")):
        inventory = report.get("inventory", {})
        if environment(inventory, inventory.get("system")) != expected:
            raise EvidencePending(f"A verified {expected} performance capture is required")
    a, b = native["measurements"], guest["measurements"]
    required = set(requirement.get("required", []))
    if not required or not required <= a.keys() & b.keys():
        raise EvidencePending("Matching required workload measurements are missing")
    if requirement.get("same_gpu"):
        selected = []
        for report in (native, guest):
            uuids = set(re.findall(r"GPU-[0-9a-f-]+", report["inventory"].get("gpu", {}).get("output", ""), re.I))
            uuid = report.get("gpu_uuid")
            if uuid is None and len(uuids) == 1:
                uuid = next(iter(uuids))
            if uuid is None:
                raise EvidencePending("Record the measured GPU UUID when the inventory is ambiguous")
            if uuid not in uuids:
                raise AcceptanceError("Selected GPU UUID is absent from the capture inventory")
            selected.append(uuid)
        if selected[0] != selected[1]:
            raise AcceptanceError("The native and guest captures use different GPUs")
    if "shared_probe" in required:
        for field in ("rate_hz", "scheduled"):
            if a["shared_probe"].get(field) != b["shared_probe"].get(field):
                raise AcceptanceError("Shared-memory probe rates or durations differ")
    if "wakeup_us" in required:
        for stats in (a["wakeup_us"], b["wakeup_us"]):
            if not isinstance(stats, dict):
                raise AcceptanceError("Invalid wake-up summary")
            samples = stats.get("samples")
            period = stats.get("period_us")
            missed = stats.get("missed")
            if (type(samples) is not int or not 1 <= samples <= 1000000 or
                    type(period) is not int or not 100 <= period <= 1000000 or
                    type(missed) is not int or not 0 <= missed <= samples):
                raise AcceptanceError("Invalid wake-up schedule or missed period count")
            values = [stats.get(key) for key in ("p50", "p95", "p99", "p999", "p9999", "max")]
            if (any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values)
                    or values != sorted(values) or bool(missed) != (stats["max"] >= period)):
                raise AcceptanceError("Invalid wake-up distribution")
        if any(a["wakeup_us"][key] != b["wakeup_us"][key] for key in ("period_us", "samples")):
            raise AcceptanceError("Wake-up periods or sample counts differ")
        if "wakeup_us.p9999" in requirement.get("limits", {}) and a["wakeup_us"]["samples"] < 10000:
            raise EvidencePending("At least 10000 scheduled samples are needed to resolve p99.99")
    if "hid" in required:
        if not a["hid"].get("device_id") or not b["hid"].get("device_id"):
            raise EvidencePending("Evdev hardware identities are required")
        if (a["hid"]["device_id"] != b["hid"]["device_id"] or
                a["hid"]["duration_seconds"] != b["hid"]["duration_seconds"]):
            raise AcceptanceError("HID device identity or sample duration differs")
    if "vr" in required:
        for metric in (a["vr"], b["vr"]):
            if not metric.get("source") or not metric.get("hmd_serial") or not metric.get("refresh_hz"):
                raise EvidencePending("VR compositor and headset identity evidence is missing")
            if (type(metric.get("frames")) is not int or metric["frames"] <= 0 or
                    any(type(metric.get(key)) is not int or not 0 <= metric[key] <= metric["frames"]
                        for key in ("dropped", "reprojected"))):
                raise AcceptanceError("Invalid VR compositor counts")
        if any(a["vr"][key] != b["vr"][key] for key in ("source", "hmd_serial", "refresh_hz")):
            raise AcceptanceError("The VR compositor, headset or refresh rate differs between captures")
    limits = requirement.get("limits", {})
    if not limits or any(not any(key.startswith(metric + ".") for key in limits) for metric in required):
        raise EvidencePending("Acceptance limits need to be specified for each required measurement")
    evaluated = {}
    for key, constraints in limits.items():
        if not constraints or set(constraints) - {"max", "max_exclusive", "min", "max_ratio", "min_ratio"}:
            raise AcceptanceError(f"Invalid performance limit for {key}")
        baseline, actual = measurement(native, key), measurement(guest, key)
        if (not all(math.isfinite(value) and value >= 0 for value in (baseline, actual)) or
                any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                    for value in constraints.values())):
            raise AcceptanceError(f"Invalid performance value for {key}")
        ratio = actual / baseline if baseline else None
        passed = (("max" not in constraints or actual <= constraints["max"]) and
                  ("max_exclusive" not in constraints or actual < constraints["max_exclusive"]) and
                  ("min" not in constraints or actual >= constraints["min"]) and
                  ("max_ratio" not in constraints or actual <= baseline * constraints["max_ratio"]) and
                  ("min_ratio" not in constraints or actual >= baseline * constraints["min_ratio"]))
        evaluated[key] = {"native": baseline, "guest": actual, "ratio": ratio,
                          "limits": constraints, "passed": passed}
    return {"passed": all(item["passed"] for item in evaluated.values()),
            "measurements": sorted(required), "limits": evaluated}


def evaluate(function):
    try:
        result = function()
        return {"status": "passed" if result.get("passed", True) else "failed", **result}
    except (EvidencePending, FileNotFoundError) as exc:
        return {"status": "pending", "reason": str(exc)}
    except (AcceptanceError, OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError,
            argparse.ArgumentTypeError) as exc:
        return {"status": "failed", "reason": str(exc)}


def matrix(args):
    manifest = load_evidence(args.manifest.parent, args.manifest.name)
    base = args.manifest.parent
    guests = manifest.get("guests", {})
    report = {"version": 1, "kind": "matrix", "timestamp": time.time(), "guests": {}, "performance": {}}
    if args.run:
        report["execution_errors"] = execute_matrix(guests, base, args.allow_crash)

    strict = getattr(args, "workstation", False) or "workstation" in manifest
    if strict:
        report["workstation"] = evaluate(lambda: workstation_evidence(
            load_evidence(base, manifest.get("workstation", {}).get("report"))))
    for expected_os in OS_NAMES:
        config = guests.get(expected_os, {})
        guest = evaluate(lambda: guest_evidence(load_evidence(base, config.get("report")), expected_os, config))
        recovery = {}
        modes = tuple(dict.fromkeys((RECOVERY_MODES if expected_os == "cachyos" else ("shutdown",)) +
                                    tuple(config.get("cycles", {}))))
        configuration = None

        def check_mode(mode):
            nonlocal configuration
            cycle = config.get("cycles", {}).get(mode, {})
            evidence = load_evidence(base, cycle.get("report"))
            result = recovery_evidence(evidence, expected_os, config.get("profile"), mode,
                                       cycle.get("minimum", 1), config, report.get("workstation"))
            if strict and expected_os == "cachyos":
                # The host ID covers the installation and kernel, but a
                # profile can be edited between the three recovery runs.
                current = (evidence["vm"], {bdf: (pci_identity(dev), dev["driver"])
                                           for bdf, dev in evidence["baseline"].items()})
                if configuration is not None and current != configuration:
                    raise AcceptanceError("Different VM or PCI configuration across recovery modes")
                configuration = current
            return result

        for mode in modes:
            recovery[mode] = evaluate(lambda: check_mode(mode))
        report["guests"][expected_os] = {"guest": guest, "recovery": recovery}

    covered = set()
    for item in manifest.get("performance", []):
        name = item["name"]
        if name in report["performance"]:
            raise AcceptanceError(f"Duplicate performance comparison {name}")
        result = evaluate(lambda: performance_evidence(load_evidence(base, item.get("native")),
                                                        load_evidence(base, item.get("guest")), item))
        report["performance"][name] = result
        if strict and set(item.get("required", ())) & {"frame_ms", "vr"} and not item.get("same_gpu"):
            result.update(status="failed", passed=False, reason="GPU workloads require matching GPU identities")
        if strict and result["status"] == "passed" and "wakeup_us" in result["measurements"]:
            limits = result["limits"]
            if any("wakeup_us." + key not in limits for key in ("p99", "p9999", "missed", "samples", "period_us")):
                result.update(status="pending", passed=False, reason="Incomplete wake-up limits")
            elif limits["wakeup_us.samples"]["guest"] < 100000 or limits["wakeup_us.period_us"]["guest"] != 1000:
                result.update(status="pending", passed=False, reason="Need 100000 one-millisecond deadlines")
            elif (limits["wakeup_us.p99"]["guest"] >= 50 or limits["wakeup_us.p9999"]["guest"] >= 100
                  or limits["wakeup_us.missed"]["guest"] != 0):
                result.update(status="failed", passed=False, reason="Workstation wake-up target missed")
        if result["status"] == "passed":
            covered.update(result["measurements"])
    required = set(manifest.get("required_measurements", ("frame_ms", "latency_us", "vr")))
    if strict:
        required.update(("frame_ms", "latency_us", "hid", "shared_probe", "vr", "wakeup_us"))
    report["pending_measurements"] = sorted(required - covered)
    report["passed"] = (not report.get("execution_errors") and
                        (not strict or report["workstation"]["status"] == "passed") and
                        not report["pending_measurements"] and bool(required) and
                        all(item["guest"]["status"] == "passed" and
                            all(cycle["status"] == "passed" for cycle in item["recovery"].values())
                            for item in report["guests"].values()) and
                        all(item["status"] == "passed" for item in report["performance"].values()))
    save_report(args.output, report)
    return report["passed"]


def execute_matrix(guests, base, allow_crash):
    if platform.system() != "FreeBSD" or os.geteuid() != 0:
        raise AcceptanceError("Executing the matrix requires root on an installed FreeBSD host")
    errors = {}
    for expected_os in OS_NAMES:
        config = guests.get(expected_os, {})
        for mode, cycle in config.get("cycles", {}).items():
            name = f"{expected_os}/{mode}"
            try:
                if mode not in RECOVERY_MODES or not cycle.get("report"):
                    raise AcceptanceError("Invalid recovery mode or missing report path")
                output = base / cycle["report"]
                if output.exists():
                    continue
                if mode != "shutdown" and not allow_crash:
                    raise EvidencePending("Pass --allow-crash to exercise abrupt termination on disposable guests")
                if any(config.get(key) for key in ("pci", "usb", "gpu", "gpu_frames")) and not config.get("ssh"):
                    raise EvidencePending("Device recovery requires an SSH guest acceptance command")
                if output.name != "results.json":
                    raise AcceptanceError("The cycle report path must end in results.json")
                minimum = positive(str(cycle.get("minimum", 1)))
                options = SimpleNamespace(profile=valid_name(config["profile"]), os=expected_os,
                                          mode=mode, count=minimum, timeout=positive(str(config.get("timeout", 180))),
                                          allow_crash=allow_crash, ssh=config.get("ssh"),
                                          guest_command=config.get("guest_command"),
                                          shutdown_command=config.get("shutdown_command"), output=output.parent)
                run_cycles(options)
                # SSH acceptance returns the full device inventory on every
                # cycle. Reuse it as the initial guest evidence when needed.
                if config.get("report") and not (base / config["report"]).exists():
                    result = load_evidence(base, cycle["report"])["cycles"][-1]["guest"]
                    if result.get("kind") == "guest":
                        target = base / config["report"]
                        target.parent.mkdir(parents=True, exist_ok=True)
                        save_report(target, result)
            except (AcceptanceError, OSError, ValueError, KeyError, TypeError,
                    subprocess.SubprocessError, argparse.ArgumentTypeError) as exc:
                errors[name] = str(exc)
    return errors


def positive(value):
    number = int(value)
    if number <= 0 or number > 10000:
        raise argparse.ArgumentTypeError("value must be between 1 and 10000")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    host = sub.add_parser("workstation", help="record physical FreeBSD Wi-Fi association and delivery")
    host.add_argument("--interface", required=True)
    host.add_argument("--peer", required=True, help="IPv4 address of a reachable wireless test peer")
    host.add_argument("--output", type=Path, required=True)
    guest = sub.add_parser("guest")
    guest.add_argument("--os", choices=OS_NAMES, required=True)
    guest.add_argument("--output", type=Path, required=True, help="use - for JSON on stdout")
    guest.add_argument("--pci", type=device_id, action="append", default=[])
    guest.add_argument("--usb", type=device_id, action="append", default=[])
    guest.add_argument("--gpu", choices=(*GPU_VENDORS, "virgl", "venus"))
    guest.add_argument("--gpu-frames", type=positive, help="render this many vkcube frames in the selected guest desktop")
    guest.add_argument("--environment", choices=("bare-metal", "bhyve", "kvm"))
    guest.add_argument("--peer")
    guest.add_argument("--scratch", type=Path, default=Path(tempfile.gettempdir()))
    cycles = sub.add_parser("cycles")
    cycles.add_argument("--profile", type=valid_name, required=True)
    cycles.add_argument("--os", choices=OS_NAMES, required=True)
    cycles.add_argument("--count", type=positive, default=10)
    cycles.add_argument("--timeout", type=positive, default=180)
    cycles.add_argument("--mode", choices=("shutdown", "poweroff", "vmm-crash"), default="shutdown")
    cycles.add_argument("--allow-crash", action="store_true")
    cycles.add_argument("--ssh", help="guest SSH target with an already trusted host key")
    cycles.add_argument("--guest-command", help="guest vmaccept command returning JSON on stdout")
    cycles.add_argument("--shutdown-command", help="guest SSH command for graceful shutdown")
    cycles.add_argument("--intx-device", type=pci_selector,
                        help="sample this host PPT function before and after each SSH check")
    cycles.add_argument("--output", type=Path, required=True, help="new directory for results and logs")
    gpu = sub.add_parser("windows-gpu", help="verify Windows GPU shutdown cycles offline")
    gpu.add_argument("--report", type=Path, required=True, help="cycles results.json")
    gpu.add_argument("--profile", type=valid_name, required=True)
    gpu.add_argument("--device", type=pci_selector, required=True, help="host display PCI selector")
    gpu.add_argument("--min-frames", type=positive, default=120)
    gpu.add_argument("--require-intx", action="store_true",
                     help="require repeated assertions and rearms on every boot")
    gpu.add_argument("--output", type=Path, default=Path("-"), help="default is stdout")
    matrix_parser = sub.add_parser("matrix", help="evaluate the complete physical guest and latency acceptance matrix")
    matrix_parser.add_argument("--manifest", type=Path, required=True)
    matrix_parser.add_argument("--output", type=Path, required=True, help="use - for JSON on stdout")
    matrix_parser.add_argument("--run", action="store_true", help="execute configured missing host recovery cases")
    matrix_parser.add_argument("--allow-crash", action="store_true")
    matrix_parser.add_argument("--workstation", action="store_true", help="require physical Workstation evidence")
    args = parser.parse_args()
    try:
        action = {"guest": guest_check, "cycles": run_cycles, "matrix": matrix,
                  "workstation": workstation, "windows-gpu": windows_gpu}[args.action]
        return 0 if action(args) else 1
    except (AcceptanceError, OSError, ValueError, TypeError, KeyError, AttributeError,
            subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"vmaccept: {exc or type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
