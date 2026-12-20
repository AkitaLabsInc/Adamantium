#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Coordinate host sleep with graceful shutdown and restart of VM profiles."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from vmagent import AgentError, read_state, run_action, valid_name


RUNTIME = Path("/var/run/bhyve-profile")
PERSISTENT = Path("/var/db/freebsd-desktop")
PROFILE_ROOT = Path("/etc/bhyve")
VMM = Path("/dev/vmm")
GUARD = "sleep.guard"
STATE = "sleep.json"
CTL = "/usr/local/sbin/desktopctl"
STOP_TIMEOUT = 90
START_TIMEOUT = 120


class SleepError(Exception):
    pass


def command(*args, timeout=10):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, check=False)
    if result.returncode:
        raise SleepError(result.stderr.strip() or f"{args[0]} exited with {result.returncode}")
    return result.stdout.strip()


@contextmanager
def lock(name, timeout=5):
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(RUNTIME / name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SleepError("VM profile or sleep transaction is busy")
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def read_transaction():
    for directory in (PERSISTENT, RUNTIME):
        try:
            with (directory / STATE).open(encoding="utf-8") as file:
                state = json.load(file)
            break
        except FileNotFoundError:
            continue
    else:
        return None
    if state.get("version") != 1:
        raise SleepError("Unknown VM sleep journal version")
    return state


def save(state):
    PERSISTENT.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = PERSISTENT / (STATE + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(state, file)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp, PERSISTENT / STATE)
    sync_directory(PERSISTENT)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def boot_id():
    return command("/sbin/sysctl", "-n", "-x", "kern.boot_id")


def cold_boot(state):
    return "boot" in state and state["boot"] != boot_id()


def guard(state):
    save(state)
    (RUNTIME / GUARD).touch(mode=0o600)


def release_guard():
    (RUNTIME / GUARD).unlink(missing_ok=True)


def journals():
    paths = [RUNTIME / "active", *RUNTIME.glob("guests/*/active")]
    result = {}
    for path in paths:
        try:
            vm = (path / "vm").read_text().strip()
        except FileNotFoundError:
            if path.exists():
                raise SleepError(f"Incomplete profile journal {path}")
            continue
        if not valid_name(vm) or vm in result:
            raise SleepError(f"Invalid VM ownership journal {path}")
        result[vm] = path
    return result


def running_vms():
    try:
        return {item.name for item in VMM.iterdir()}
    except FileNotFoundError:
        return set()


def profile_path(name, vm):
    if not valid_name(name):
        raise SleepError(f"{vm}: invalid restart profile")
    path = PROFILE_ROOT / (name + ".profile")
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or
            read_state(path).get("vm") != vm):
        raise SleepError(f"{vm}: restart profile is unavailable or changed: {path}")
    return path


def check_devices():
    # PPT exposes owners through its own sysctl tree.
    output = command("/sbin/sysctl", "-i", "dev.ppt", timeout=3)
    for line in output.splitlines():
        key, sep, owner = line.partition(":")
        if sep and key.startswith("dev.ppt.") and key.endswith(".vm") and owner.strip():
            raise SleepError(f"PCI device {key} is still owned by {owner.strip()}")


def check_quiet():
    active = journals()
    running = running_vms()
    if active or running:
        names = ", ".join(sorted(set(active) | running))
        raise SleepError(f"VMs or device recovery still present: {names}")
    check_devices()


def collect(allow_guests):
    active = journals()
    running = running_vms()
    if not allow_guests:
        check_quiet()
        return []
    if set(active) != running:
        raise SleepError("Every running VM must have a complete managed profile journal; "
                         "finish setup, shut down manual VMs, or recover devices first")
    guests = []
    for vm, journal in active.items():
        state = read_state(journal / "view")
        if state.get("agent") != "managed" or state.get("vm") != vm:
            raise SleepError(f"{vm}: a managed guest-agent port is required")
        name = state.get("profile", "")
        path = profile_path(name, vm)
        recorded = journal / "profile-path"
        if recorded.exists() and recorded.read_text().strip() != str(path.resolve()):
            raise SleepError(f"{vm}: launch profile differs from {path}")
        info = journal.stat()
        guests.append((getattr(info, "st_birthtime", info.st_mtime),
                       {"vm": vm, "profile": name, "status": "pending"}))
    return [guest for _, guest in sorted(guests, key=lambda entry: entry[0])]


def quiet_vm(vm):
    return vm not in running_vms() and vm not in journals()


def wait_until(predicate, timeout):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
    return True


def started(guest):
    vm = guest["vm"]
    journal = journals().get(vm)
    if journal is None or vm not in running_vms():
        return False
    try:
        state = read_state(journal / "view")
        return state.get("vm") == vm and state.get("profile") == guest["profile"]
    except OSError:
        return False


def restart(state, manually=False):
    # Persist the restart intent before allowing any new managed launch.
    with lock("lock"):
        state["phase"] = "restart"
        save(state)
        release_guard()
    failures = []
    for guest in state["guests"]:
        vm, status = guest["vm"], guest["status"]
        if status in ("pending", "started"):
            continue
        try:
            profile_path(guest["profile"], vm)
            if status == "stopping" and not quiet_vm(vm):
                # An accepted shutdown can still be in progress. An explicit
                # recovery may preserve a responsive guest after timeout.
                if not manually or not started(guest):
                    raise SleepError("guest shutdown or device recovery is still in progress")
                run_action(vm, "ping")
            elif status != "launching" or not started(guest):
                if not quiet_vm(vm):
                    if not wait_until(lambda: started(guest), START_TIMEOUT):
                        raise SleepError("VM is starting or requires device recovery")
                else:
                    guest["status"] = "launching"
                    save(state)
                    command(CTL, "vm-start", guest["profile"], timeout=15)
                    if not wait_until(lambda: started(guest), START_TIMEOUT):
                        raise SleepError("VM did not start; inspect the profile launch log")
            guest["status"] = "started"
            save(state)
            print(f"{vm}: resumed workspace", flush=True)
        except (OSError, AgentError, SleepError, subprocess.SubprocessError) as exc:
            failures.append(f"{vm}: {exc}")
    if failures:
        raise SleepError("; ".join(failures) + ". Run desktopctl sleep-recover after recovery.")
    with lock("lock"):
        (RUNTIME / STATE).unlink(missing_ok=True)
        (PERSISTENT / STATE).unlink(missing_ok=True)
        if PERSISTENT.exists():
            sync_directory(PERSISTENT)


def power_ready():
    return (command("/sbin/sysctl", "-n", "kern.power.request_pending") == "0" and
            command("/sbin/sysctl", "-n", "hw.acpi.pending_sleep_type") == "awake" and
            not Path("/var/run/rc.suspend.pid").exists())


def request(mode, allow_guests):
    configured = command("/sbin/sysctl", "-n",
                         "kern.power.hibernate" if mode == "hibernate" else "kern.power.suspend")
    supported = command("/sbin/sysctl", "-n", "kern.power.supported_stype").split()
    if (configured not in supported or configured in ("awake", "poweroff") or
            (mode == "hibernate" and "hibernate" not in configured)):
        raise SleepError(f"The kernel has no configured, supported {mode} sleep type")
    command("/usr/sbin/service", "desktop_sleep", "enabled")
    command("/usr/sbin/service", "devd", "onestatus")
    with lock("sleep.operation", timeout=0):
        with lock("lock"):
            if read_transaction() is not None or (RUNTIME / GUARD).exists():
                raise SleepError("A sleep transaction already exists; run desktopctl sleep-status")
            if not power_ready():
                raise SleepError("Another power transition is in progress")
            guests = collect(allow_guests)
            state = {"version": 1, "mode": mode, "phase": "quiescing",
                     "created": time.time(), "boot": boot_id(), "guests": guests}
            guard(state)
        try:
            # Verify every agent before requesting shutdown from any of them.
            for guest in guests:
                run_action(guest["vm"], "ping")
            for guest in reversed(guests):
                vm = guest["vm"]
                print(f"{vm}: requesting graceful shutdown", flush=True)
                guest["status"] = "stopping"
                save(state)
                if not quiet_vm(vm):
                    run_action(vm, "shutdown")
                if not wait_until(lambda: quiet_vm(vm), STOP_TIMEOUT):
                    raise SleepError(f"{vm}: shutdown or device recovery timed out")
                guest["status"] = "stopped"
                save(state)
            with lock("lock"):
                check_quiet()
                state["phase"] = "requested"
                save(state)
            args = ["/usr/sbin/zzz"]
            if mode == "hibernate":
                args.append("-H")
            command(*args)
        except (OSError, AgentError, SleepError, subprocess.SubprocessError) as exc:
            # If the power request was accepted despite a transport error,
            # leave the guard in place for the resume hook.
            if state["phase"] == "requested" and not power_ready():
                raise
            restart(state)
            raise SleepError(f"Sleep cancelled: {exc}") from exc
        print("Power transition requested. Stopped profiles restart on resume.", flush=True)


def preflight():
    """The suspend rc hook also covers direct zzz and desktop power events."""
    with lock("lock", timeout=1):
        state = read_transaction()
        if state is not None and cold_boot(state):
            raise SleepError("A previous boot has a pending workspace recovery")
        if state is not None and state["phase"] != "requested":
            raise SleepError(f"VM sleep transaction in phase {state['phase']}")
        check_quiet()
        if state is None:
            if (RUNTIME / GUARD).exists():
                raise SleepError("Stale sleep guard; run desktopctl sleep-recover")
            state = {"version": 1, "mode": "external", "phase": "suspending",
                     "created": time.time(), "boot": boot_id(), "guests": []}
        else:
            state["phase"] = "suspending"
        guard(state)


def resume(manually=False):
    with lock("sleep.operation", timeout=5):
        with lock("lock"):
            state = read_transaction()
            if state is None:
                if manually and power_ready():
                    release_guard()
                return
            if manually and not power_ready():
                raise SleepError("Power transition is still in progress")
            if cold_boot(state):
                if not manually:
                    return
                # After a cold boot the old running guests are gone. A new
                # managed instance can already exist, so check ownership.
                for guest in state["guests"]:
                    guest["status"] = "started" if started(guest) else "stopped"
                state["boot"] = boot_id()
                save(state)
            if not manually and state["phase"] not in ("requested", "suspending"):
                return
        restart(state, manually)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("sleep", "hibernate", "preflight", "resume",
                                           "recover", "status"))
    parser.add_argument("--guests", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run through sudo desktopctl")
    if args.guests and args.action not in ("sleep", "hibernate"):
        parser.error("--guests is valid for sleep and hibernate")
    try:
        if args.action in ("sleep", "hibernate"):
            request(args.action, args.guests)
        elif args.action == "preflight":
            preflight()
        elif args.action == "status":
            with lock("lock"):
                state = read_transaction()
                if state is not None:
                    state["cold_boot"] = cold_boot(state)
                print(json.dumps(state or {"phase": "idle"}, indent=2))
        else:
            resume(manually=args.action == "recover")
    except (OSError, ValueError, AgentError, SleepError, subprocess.SubprocessError) as exc:
        print(f"vmsleep: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
