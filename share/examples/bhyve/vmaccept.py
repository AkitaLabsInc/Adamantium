#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify guest devices and repeatedly exercise managed bhyve recovery."""

import argparse
import hashlib
import json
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


OS_NAMES = ("cachyos", "fedora", "debian", "windows", "openbsd")
PROFILE_ROOT = Path("/etc/bhyve")
RUNTIME = Path("/var/run/bhyve-profile")
VMM = Path("/dev/vmm")
CTL = "/usr/local/sbin/desktopctl"
RUNNER = "/usr/local/sbin/vmprofile"
NAME = re.compile(r"[a-zA-Z0-9_.][a-zA-Z0-9_.-]*\Z")
DEVICE_ID = re.compile(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\Z")


class AcceptanceError(Exception):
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
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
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
                        gl=["glxinfo", "-B"])
    elif system == "OpenBSD":
        commands.update(pci=["pcidump", "-v"], usb=["usbdevs", "-v"],
                        interfaces=["ifconfig", "-a"], cpu=["sysctl", "hw"],
                        gl=["glxinfo", "-B"])
    elif system == "Windows":
        powershell = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
        commands.update(pci=powershell + ["Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'PCI*' | Select-Object Status,InstanceId,FriendlyName | ConvertTo-Json"],
                        usb=powershell + ["Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'USB*' | Select-Object Status,InstanceId,FriendlyName | ConvertTo-Json"],
                        interfaces=powershell + ["Get-NetAdapter | Select-Object Name,Status,LinkSpeed | ConvertTo-Json"],
                        cpu=powershell + ["Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors | ConvertTo-Json"])
    results = probe(commands)
    actual = guest_os()
    checks = {"operating_system": actual == args.os, "cpu": bool(os.cpu_count())}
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
    if args.gpu == "nvidia":
        checks["nvidia_driver"] = (results["gpu"]["status"] == 0 and
                                   bool(results["gpu"].get("output")))
        vulkan = results["vulkan"].get("output", "")
        checks["nvidia_vulkan"] = (results["vulkan"]["status"] == 0 and
                                   re.search(r"deviceName\s*=.*NVIDIA", vulkan, re.I) is not None)
    elif args.gpu == "virgl":
        renderer = results.get("gl", {}).get("output", "")
        checks["virgl_renderer"] = bool(re.search(r"OpenGL renderer string:.*virgl", renderer, re.I))
    elif args.gpu == "venus":
        vulkan = results.get("vulkan", {})
        checks["venus_vulkan"] = (vulkan.get("status") == 0 and bool(re.search(
            r"(?:driverID\s*=\s*DRIVER_ID_MESA_VENUS\b|driverName\s*=\s*venus\b)",
            vulkan.get("output", ""), re.I)))
    if args.peer:
        if args.peer.startswith("-"):
            raise AcceptanceError("Invalid network peer")
        ping = ["ping", "-n", "3", "-w", "2000"] if system == "Windows" else ["ping", "-c", "3"]
        results["peer"] = probe({"peer": ping + [args.peer]})["peer"]
        checks["network_peer"] = results["peer"]["status"] == 0
    report = {"version": 1, "kind": "guest", "os": actual, "expected_os": args.os,
              "timestamp": time.time(), "platform": platform.platform(),
              "checks": checks, "passed": all(checks.values()), "inventory": results}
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


def pci_state(devices):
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
        if unit.startswith("ppt"):
            prefix = "dev.ppt." + unit[3:]
            for field in ("vm", "available", "reset_error", "reset_method", "needs_bus_reset"):
                state[field] = run("sysctl", "-n", f"{prefix}.{field}")["output"]
        if len(path) > 2 and re.fullmatch(r"pcib\d+", path[2]):
            prefix = "dev.pcib." + path[2][4:]
            state["bridge"] = run("sysctl", "-i", prefix + ".reset_count",
                                  prefix + ".reset_failures", prefix + ".reset_method",
                                  prefix + ".reset_error")["output"]
        result[bdf] = state
    return result


def confirm_restored(before, after):
    for bdf, state in before.items():
        actual = after[bdf]
        if (state["id"], state["driver"]) != (actual["id"], actual["driver"]) or (
                actual["driver"] == "ppt" and (actual.get("available") != "1" or actual.get("vm"))):
            raise AcceptanceError(f"Device ownership or identity was not restored: {bdf}")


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


def wait_ready(proc, vm, args):
    deadline = time.monotonic() + args.timeout
    last_check_error = "Guest readiness timed out"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AcceptanceError(f"Profile exited before guest readiness ({proc.returncode})")
        if (VMM / vm).exists() and worker_pid(proc.pid, vm):
            try:
                if args.ssh:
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


def run_cycles(args):
    if platform.system() != "FreeBSD" or os.geteuid() != 0:
        raise AcceptanceError("Host recovery tests require root on bare-metal FreeBSD")
    if args.mode != "shutdown" and not args.allow_crash:
        raise AcceptanceError("Use --allow-crash on a disposable test guest for abrupt termination")
    if args.ssh and (not args.guest_command or (args.mode == "shutdown" and not args.shutdown_command)):
        raise AcceptanceError("SSH tests require a guest-check command and, for shutdown mode, a shutdown command")
    profile, vm, devices = read_profile(args.profile)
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
              "host": platform.platform(), "baseline": baseline, "cycles": [], "passed": False}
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
                cycle["guest"] = wait_ready(proc, vm, args)
                cycle["ready_seconds"] = time.monotonic() - start
                cycle["assigned"] = pci_state(devices)
                for bdf, device in cycle["assigned"].items():
                    if device.get("driver") != "ppt" or device.get("vm") != vm:
                        raise AcceptanceError(f"Expected ownership of {bdf} by {vm}")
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


def positive(value):
    number = int(value)
    if number <= 0 or number > 10000:
        raise argparse.ArgumentTypeError("value must be between 1 and 10000")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    guest = sub.add_parser("guest")
    guest.add_argument("--os", choices=OS_NAMES, required=True)
    guest.add_argument("--output", type=Path, required=True, help="use - for JSON on stdout")
    guest.add_argument("--pci", type=device_id, action="append", default=[])
    guest.add_argument("--usb", type=device_id, action="append", default=[])
    guest.add_argument("--gpu", choices=("nvidia", "virgl", "venus"))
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
    cycles.add_argument("--output", type=Path, required=True, help="new directory for results and logs")
    args = parser.parse_args()
    try:
        return 0 if (guest_check(args) if args.action == "guest" else run_cycles(args)) else 1
    except (AcceptanceError, OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"vmaccept: {exc or type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
