#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Manage Adamantium Workstation and Core."""

import argparse
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
import fcntl
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import beupdate
import hostbroker as broker
import packageguard
import releasecheck
import vmpressure as pressure
import zfsmgr
from hostbroker import require

SYSCTL = "/sbin/sysctl"
VM = "/usr/local/sbin/vm"


def optional(*args):
    try:
        return pressure.command(*args)
    except (OSError, subprocess.SubprocessError):
        return None


def pci_inventory(output):
    devices = {}
    for line in output.splitlines():
        match = re.match(r"(\w+?)([0-9]+)@(pci\d+:\d+:\d+:\d+):\s", line)
        if not match:
            continue
        driver, unit, address = match.groups()
        fields = dict(re.findall(r"\b(class|vendor|device)=0x([0-9a-fA-F]+)", line))
        if set(fields) != {"class", "vendor", "device"}:
            continue
        devices[address] = dict(unit=driver + unit, driver=driver, pci_class=fields["class"],
                                id=fields["vendor"] + ":" + fields["device"],
                                prefix=f"dev.{driver}.{unit}.")
    keys = [d["prefix"] + field for d in devices.values()
            for field in (("%domain", "%iommu", "vm", "available", "irq_cpu")
                          if d["driver"] == "ppt" else ("%domain", "%iommu"))]
    values = {}
    for start in range(0, len(keys), 128):
        raw = optional(SYSCTL, "-i", *keys[start:start + 128]) or ""
        for line in raw.splitlines():
            key, _, value = line.partition(":")
            values[key] = value.strip()
    for row in devices.values():
        prefix = row.pop("prefix")
        domain = values.get(prefix + "%domain", "")
        row.update(domain=int(domain) if domain.isdecimal() else None,
                   iommu=values.get(prefix + "%iommu") or None)
        if row["driver"] == "ppt":
            row.update(vm=values.get(prefix + "vm"), available=values.get(prefix + "available"),
                       irq_cpu=values.get(prefix + "irq_cpu"))
    return devices


def interrupts():
    output = optional("/usr/bin/vmstat", "-i")
    if output is None:
        return None
    rows = []
    for match in re.finditer(r"^irq(\d+):\s*(.*?)\s+(\d+)\s+(\d+)\s*$", output, re.M):
        irq, source, count, rate = match.groups()
        mask = optional("/bin/cpuset", "-g", "-x", irq)
        cpus = None
        if mask and " mask: " in mask:
            cpus = sorted(broker.cpus(mask.split(" mask: ", 1)[1].splitlines()[0]))
        rows.append(dict(irq=int(irq), source=source, count=int(count), rate=int(rate), cpus=cpus))
    return rows


def inventory():
    cores, threads = pressure.counters("kern.smp.", "cores cpus")
    xml = pressure.command(SYSCTL, "-n", "kern.sched.topology_spec")
    siblings = broker.topology(xml, cores, threads)
    groups = defaultdict(list)
    for cpu, core in sorted(siblings.items()):
        groups[core].append(cpu)
    domains = []
    for n in range(pressure.counters("vm.", "ndomains")[0]):
        domains.append(dict(id=n, cpus=sorted(broker.mask("-d", str(n))),
                            available_mib=pressure.domain_available(n)))
    total, = pressure.counters("hw.", "physmem")
    page, wired = pressure.counters("vm.stats.vm.v_", "page_size wire_count")
    memory = pressure.memory_budget()
    memory.update(total_mib=total // pressure.MIB, wired_mib=page * wired // pressure.MIB)
    devices = optional("/usr/sbin/pciconf", "-l")
    return dict(host=pressure.command(SYSCTL, "-n", "kern.vm_guest").strip(),
                cpu=pressure.command(SYSCTL, "-n", "hw.model").strip(),
                cores=list(groups.values()), allowed=sorted(broker.mask("-p", str(os.getpid()))),
                caches=[dict(level=level, cpus=sorted(ids)) for level, ids in broker.cache_groups(xml)],
                domains=domains, memory=memory, interrupts=interrupts(),
                pci=pci_inventory(devices) if devices is not None else None,
                capabilities={tool: os.access(path, os.X_OK) for tool, path in {
                    "bhyve": "/usr/sbin/bhyve", "vm": "/usr/local/sbin/vm",
                    "vmprofile": "/usr/local/sbin/vmprofile", "acceptance": "/usr/local/bin/vmaccept",
                    "plasma": "/usr/local/bin/desktop-settings"}.items()},
                boot_environments=optional(beupdate.BECTL, "check") is not None)


def function_domains(host, devices, warnings):
    require(all(broker.pci_address(d) for d in devices) and len(set(devices)) == len(devices),
            "expected distinct PCI functions such as pci0:1:0:0")
    locality = set()
    for address in devices:
        row = (host["pci"] or {}).get(address)
        require(row, f"missing PCI function {address}")
        require(row["driver"] == "ppt", f"{address} is bound to {row['unit']}, check the host device path first")
        require(row["vm"] == "" and row["available"] == "1",
                f"{address} is unavailable or owned by {row['vm'] or 'an unknown VM'}")
        if row["domain"] is None:
            warnings.append(f"{address} has no reported NUMA domain")
        else:
            locality.add(row["domain"])
    require(len(locality) <= 1, "selected PCI functions span NUMA domains")
    if devices:
        warnings.append("Check IOMMU isolation, sibling functions, reset support and host access before assignment")
    return locality


def compact(host, count, demand, reserve, local, busy):
    """Prefer a common last-level cache and avoid cores targeted by narrow IRQ masks."""
    allowed = set(host["allowed"])
    choices = [group for group in host["cores"] if set(group) <= allowed and busy.isdisjoint(group)]
    directed = set()
    for irq in host["interrupts"] or ():
        if irq["cpus"] and len(irq["cpus"]) < len(allowed):
            directed.update(irq["cpus"])
    caches = host["caches"]
    level = max((c["level"] for c in caches), default=0)
    candidates = []
    for domain in host["domains"]:
        if local and domain["id"] not in local:
            continue
        if domain["available_mib"] < demand + reserve:
            continue
        cpus = set(domain["cpus"])
        free = [g for g in choices if set(g) <= cpus]
        free.sort(key=lambda g: (not directed.isdisjoint(g), g[0]))
        if len(free) < count + 1:
            continue
        for cache in [set(c["cpus"]) for c in caches if c["level"] == level] + [cpus]:
            selected = [g for g in free if set(g) <= cache][:count]
            if len(selected) != count:
                continue
            io = next(g for g in reversed(free) if g not in selected)
            score = (sum(not directed.isdisjoint(g) for g in selected), len(cache),
                     -domain["available_mib"], domain["id"], selected[0][0])
            candidates.append((score, [g[0] for g in selected], io, domain["id"]))
    require(candidates, "no NUMA domain fits the guest, I/O core and memory reserve")
    return min(candidates)[1:]


def placement(host, count, demand, reserve, devices, budget=None):
    warnings = []
    local = function_domains(host, devices, warnings)
    memory = host["memory"]
    if budget is None:
        require(1 <= count <= 4096 and demand > 0 and reserve > 0, "invalid CPU or memory request")
        require(demand + reserve <= min(memory["total_mib"], memory["available_mib"]),
                "insufficient memory after the host reserve")
        allowed = set(host["allowed"])
        retained = [g for g in host["cores"] if set(g) <= allowed][:1]
        require(retained, "no complete physical core available for the host")
        cpus, io, domain = compact(host, count, demand, reserve, local, set(retained[0]))
    else:
        cpus, io, retained, domain = budget
        require(set(cpus + io) <= set(host["allowed"]), "CPU budget is outside the current mask")
        if domain is None:
            domain = next((d["id"] for d in host["domains"] if set(cpus) <= set(d["cpus"])), None)
        require(not local or domain in local, "budgeted CPUs conflict with PCI locality")
    siblings = [g for g in host["cores"] if not set(g).isdisjoint(cpus)]
    used = {cpu for group in siblings for cpu in group}
    shared = sorted({c["level"] for c in host["caches"] if used <= set(c["cpus"])})
    if not shared:
        warnings.append("No single shared cache reported for these cores")
    irqs = host["interrupts"]
    if irqs is None or any(row["cpus"] is None for row in irqs):
        warnings.append("Interrupt affinity is incomplete")
    overlap = [row for row in irqs or [] if not used.isdisjoint(row["cpus"] or [])]
    if overlap:
        warnings.append("Host IRQ masks include guest cores. Review affinity under load")
    settings = dict(cpu_affinity=",".join(map(str, cpus)), io_affinity=",".join(map(str, io)),
                    wired_memory="yes", perf_reserve_memory=f"{reserve}M")
    if domain is not None:
        settings["cpu_numa_domain"] = str(domain)
    return dict(vm_bhyve=settings, vcpus=len(cpus), guest_cores=siblings, host_cores=retained,
                shared_cache_levels=shared, memory_mib=demand, host_mib=reserve,
                available_mib=memory["available_mib"], reclaimable_arc_mib=memory["reclaimable_arc_mib"],
                pci={address: host["pci"][address] for address in devices},
                irq_overlap=overlap, warnings=warnings)


def preview(args):
    require(os.geteuid() == 0, "run the planner with sudo to inspect active reservations")
    # Do the potentially slow per-interrupt probes before taking a shared
    # registry lock. Actual launches recheck their own admission constraints.
    host = inventory()
    lock = broker.ROOT / "lock"
    with lock.open("rb") if lock.exists() else nullcontext() as handle:
        if handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        vmm = Path("/dev/vmm")
        active = {p.name for p in vmm.iterdir()} if vmm.is_dir() else set()
        owners = broker.registry(broker.ROOT)
        require(not active - {n for kind, n in owners if kind == "guests"},
                "unmanaged active VM, verify CPU ownership first")
        if args.guest:
            require(not any(v is not None for v in (args.cores, args.memory_mib, args.reserve_mib))
                    and not args.pci, "a named preview uses its workload policy without overrides")
            cfg = broker.load()
            spec = cfg["guests"].get(args.guest)
            require(spec, "unknown guest budget")
            request = {("guests", args.guest)}
            require(not request & owners, "guest is running or needs recovery")
            report = broker.report(cfg, request)
            retained = [g for g in host["cores"] if not set(g).isdisjoint(cfg["desktop_cpus"])]
            budget = spec["cpus"], cfg["io_cpus"][spec["io"]], retained, spec.get("domain")
            result = placement(host, None, spec["memory_mib"], cfg["host_mib"], spec.get("pci", []), budget)
            if report["strict_memory"]:
                result["available_mib"] = report["available_mib"]
            return dict(admission=report, **result)
        require(not broker.POLICY.exists(), "workload policy installed, use plan --guest NAME")
        require(not owners and not pressure.command("/usr/sbin/jls", "name").strip(),
                "automatic placement needs an idle host or an explicit workload policy")
        require(args.cores is not None and args.memory_mib is not None, "specify --cores and --memory-mib")
        reserve = args.reserve_mib if args.reserve_mib is not None else max(1024, host["memory"]["total_mib"] // 8)
        return placement(host, args.cores, args.memory_mib, reserve, args.pci)


def manager(args):
    require(os.geteuid() == 0, "vm-bhyve operations require sudo")
    if args.operation == "list":
        require(args.name is None, "list takes no guest name")
        command = ["list"]
    else:
        require(args.name and broker.NAME.fullmatch(args.name), "expected a guest or profile name")
        command = ["perf", "plan"] if args.operation == "plan" else [args.operation]
    if args.json:
        require(args.operation in ("list", "plan"), "JSON is available for VM list and plan")
        command.append("-J")
    if args.name:
        command.append(args.name)
    if not args.json:
        os.execv(VM, [VM, *command])
    rows = json.loads(subprocess.check_output([VM, *command], text=True, timeout=60))
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "invalid vm-bhyve table")
    return dict(operation=args.operation, rows=rows)


def qualify(manifest, structured):
    # Never invoke --run from a report viewer. The manifest may be selected
    # by an ordinary desktop user and can contain guest shell commands.
    process = subprocess.run([sys.executable, "-I", "/usr/local/bin/vmaccept", "matrix",
                              "--workstation", "--manifest", str(manifest.absolute()), "--output", "-"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, timeout=120)
    require(process.returncode in (0, 1) and process.stdout, "cannot read the acceptance manifest")
    report = json.loads(process.stdout)
    require(report.get("kind") == "matrix" and report.get("version") == 1 and "workstation" in report,
            "unsupported qualification report")
    if structured:
        print(process.stdout, end="")
    else:
        def row(name, value):
            print(f"{name}  {value['status']}  {value.get('reason', '')}".rstrip())
        row("Wi-Fi and host", report["workstation"])
        for name, details in report["guests"].items():
            row(name, details["guest"])
            for mode, result in details["recovery"].items():
                row("  " + mode, result)
        for name, result in report["performance"].items():
            row(name, result)
        if report["pending_measurements"]:
            print("Outstanding measurements  " + ", ".join(report["pending_measurements"]))
        print("Workstation matrix passed" if report["passed"] else "Workstation matrix incomplete or failed")
    return process.returncode


def product_version():
    info = platform.freedesktop_os_release()
    require(all(info.get(k) for k in ("ADAMANTIUM_VERSION", "BUILD_ID", "VERSION_ID",
                "ADAMANTIUM_CHANNEL", "FREEBSD_VERSION", "ADAMANTIUM_UPSTREAM_COMMIT",
                "ADAMANTIUM_PORTS", "ADAMANTIUM_PACKAGES")),
            "No matching Adamantium release stamp for this userland")
    return {"product": info["ADAMANTIUM_VERSION"], "build": info["BUILD_ID"],
            "channel": info["ADAMANTIUM_CHANNEL"], "upstream": info["FREEBSD_VERSION"],
            "upstream_commit": info["ADAMANTIUM_UPSTREAM_COMMIT"],
            "kernel": os.uname().release, "ports": info["ADAMANTIUM_PORTS"],
            "packages": info["ADAMANTIUM_PACKAGES"],
            "abi": f"FreeBSD:{info['VERSION_ID'].split('.')[0]}:{os.uname().machine}"}


def display(action, data):
    if action == "version":
        print(f"Adamantium {data['product']} ({data['build']}, {data['channel']})")
        print(f"FreeBSD {data['upstream']}  Kernel {data['kernel']}")
        print(f"Ports {data['ports']}  Packages {data['packages']}  ABI {data['abi']}")
    elif action == "inventory":
        print(f"{data['cpu']}  ·  {data['host']}")
        print(f"Physical cores and siblings  {data['cores']}")
        print("Memory (MiB)  " + "  ".join(f"{k.removesuffix('_mib')} {v}" for k, v in data["memory"].items()))
        for row in data["domains"]:
            print(f"NUMA {row['id']}  CPUs {row['cpus']}  {row['available_mib']} MiB available")
        for row in data["caches"]:
            print(f"L{row['level']}  CPUs {row['cpus']}")
        print("Available tools  " + ", ".join(k for k, v in data["capabilities"].items() if v))
        print("ZFS boot environments  " + ("available" if data["boot_environments"] else "unavailable"))
        if data["pci"] is None:
            print("PCI inventory unavailable")
        for address, row in (data["pci"] or {}).items():
            print(f"{address}  {row['unit']}  {row['id']}  NUMA {row['domain']}  VM {row.get('vm') or '—'}")
        if data["interrupts"] is None:
            print("IRQ inventory unavailable")
        for row in data["interrupts"] or ():
            print(f"IRQ {row['irq']}  {row['source']}  CPUs {row['cpus']}")
    elif action == "plan":
        print("Placement preview only. Start through vm-bhyve or vmprofile after checking the settings.")
        print(f"Host cores {data['host_cores']}  Guest cores {data['guest_cores']}")
        print(f"Shared cache levels {data['shared_cache_levels']}  PCI {list(data['pci'])}")
        estimate = ("free above target (strict_memory)" if data.get("admission", {}).get("strict_memory")
                    else f"including {data['reclaimable_arc_mib']} reclaimable ARC")
        print(f"Memory (MiB)  Guest {data['memory_mib']}  Host reserve {data['host_mib']}  "
              f"Available {data['available_mib']} {estimate}")
        for key, value in data["vm_bhyve"].items():
            print(f'{key}="{value}"')
        for irq in data["irq_overlap"]:
            print(f"IRQ {irq['irq']}  {irq['source']}  CPUs {irq['cpus']}")
        for warning in data["warnings"]:
            print(warning)
    elif action == "zfs":
        zfsmgr.display(data)
    else:
        print(f"Running {data['active']}  Default {data['default']}  Trial {data['trial'] or '—'}")
        for name, entry in data["entries"].items():
            print(f"{name}  {entry['flags']}  {entry['mount']}")


def system_release(operation, as_json):
    # The official channel currently publishes release media and notes.
    # Never treat a notice or a checksum link as an installable system.
    result = releasecheck.check()
    update = result["update"]
    if as_json:
        print(json.dumps(dict(kind="system", operation=operation,
                              manual_upgrade=bool(update), **result)))
    else:
        print(f'Adamantium {result["edition"].title()} {result["version"]}  ·  '
              f'{result["channel"].title()} channel  ·  {result["architecture"]}')
        if update:
            print(f'Adamantium {update["version"]} is available.')
            print("Follow the official release instructions to upgrade.")
            print(update["url"])
        else:
            print("No newer Adamantium release on this channel.")
        if operation == "upgrade":
            print("System upgrades require verified Adamantium release media. No changes made.")
    return 0


def apps(operation, names):
    if operation == "list":
        for name, origin in sorted(packageguard.registered().items()):
            print(f"{name}\t{origin}")
        return 0
    require(os.geteuid() == 0 and sys.platform.startswith("freebsd"), "use sudo on Adamantium")
    if operation in ("update", "upgrade"):
        return subprocess.call(["/usr/local/sbin/desktopctl", "updates" if operation == "update" else "upgrade"])
    helper = "/usr/local/libexec/freebsd-desktop/portsapps.py"
    if operation == "refresh":
        return subprocess.call([helper, "refresh"])
    require(all(packageguard.allowed(name) for name in names), "choose compatible application names")
    for name in names:
        if subprocess.call([helper, "install", name]):
            return 1
    return 0


def main():
    public = Path(sys.argv[0]).name in ("adam", "adamantium")
    parser = argparse.ArgumentParser(description=__doc__,
        epilog="Akita Labs Inc. · Run adam update for system releases, "
               "sudo adam apps update for application updates or desktopctl help for device controls.")
    parser.add_argument("--json", action="store_true", help="emit the versioned local report")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("version", help="show edition, version, channel and build" if public else
                        "show product, upstream, kernel and Ports identity")
    commands.add_parser("inventory", help="show hardware and available host tools")
    akita = commands.add_parser("akita", help="manage optional Akita Labs applications",
                                description="Use sudo for offline installation and removal.",
                                epilog="Read both guides with adam akita manual wais or "
                                       "choose one with adam akita manual wais setup.")
    akita.add_argument("operation", choices=("list", "install", "uninstall", "launch", "manual"))
    akita.add_argument("app", nargs="?", choices=("wais", "ospreyvr", "supermodem",
                                                  "decepticon", "t150"))
    akita.add_argument("section", nargs="?", choices=("setup", "user"),
                       help="select one offline guide for the manual command")
    vm = commands.add_parser("vm", help="delegate to the installed vm-bhyve manager")
    vm.add_argument("operation", choices=("list", "plan", "start", "stop"))
    vm.add_argument("name", nargs="?")
    plan = commands.add_parser("plan", help="preview a placement without changing the host")
    plan.add_argument("--guest", help="guest in /etc/bhyve/workloads.json")
    plan.add_argument("--cores", type=int)
    plan.add_argument("--memory-mib", type=int)
    plan.add_argument("--reserve-mib", type=int)
    plan.add_argument("--pci", action="append", default=[], metavar="pci0:B:S:F")
    network = commands.add_parser(
        "network", help="configure networking and manage VPN clients",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""status | enable-wifi RADIO | mtu INTERFACE BYTES
ipv4 INTERFACE dhcp | ipv4 INTERFACE manual ADDRESS/PREFIX GATEWAY
dns automatic | dns manual SERVER [SERVER ...] | dns {doh,dot} {quad9,cloudflare,google}
vpn list | vpn {save,replace} NAME {wireguard,openvpn} < PROFILE
vpn {connect,disconnect,remove} NAME
tailscale status | install | daemon {on,off} | login | logout | connect | disconnect
mullvad status | daemon {on,off} | login | logout | connect | disconnect | reconnect
mullvad {lockdown,auto-connect} {on,off}
tor status | system {on,off} | vm NAME {enable,disable}
For device scans and connection recovery, see desktopctl help.
Use sudo for changes. Profiles are read from standard input.""")
    network.add_argument("arguments", nargs="*", metavar="ARG")
    commands.add_parser("upgrade", help="show official Adamantium upgrade instructions")
    system = commands.add_parser("system", help="check the official Adamantium system channel")
    system.add_argument("operation", choices=("update", "upgrade"))
    update = commands.add_parser("update", help="check for an official Adamantium release")
    # Preserve existing adamantiumctl update stage/trial/... automation. The
    # public commands reserve update for the OS channel alone.
    if not public:
        update.add_argument("operation", nargs="?", choices=("status", "stage", "trial", "confirm", "rollback"))
        update.add_argument("name", nargs="?")
    application = commands.add_parser("apps", help="manage applications separately from system releases",
                                      description="List managed apps, refresh the catalog or install an app. "
                                      "Use update to review changes and upgrade to stage them on ZFS.")
    application.epilog = ("Use sudo for all operations except list. After upgrade, use status, "
                          "trial NAME, restart, then confirm NAME or rollback NAME. "
                          "Restart to return to the previous default after rollback.")
    application.add_argument("operation", choices=("list", "install", "refresh", "update", "upgrade",
                                                   "status", "trial", "confirm", "rollback"))
    application.add_argument("names", nargs="*", metavar="NAME")
    zfs = commands.add_parser(
        "zfs", help="manage ZFS pools, datasets, snapshots and backups",
        epilog="Use 'adam zfs backup pool/data@today vault/data' for one dataset on another pool. "
               "Repeat with a newer snapshot for incremental transfers. "
               "Use 'adam zfs restore vault/data@today pool/recovered' for a new, offline copy.")
    zfs.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                     help="emit the versioned local report")
    zfs.add_argument("operation", choices=tuple(zfsmgr.OPERATIONS))
    zfs.add_argument("arguments", nargs="*", metavar="ARG")
    check = commands.add_parser("qualify", help="evaluate Workstation hardware and guest evidence")
    check.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action in ("system", "upgrade") or (args.action == "update" and not getattr(args, "operation", None)):
            return system_release(args.operation if args.action == "system" else args.action, args.json)
        if args.action == "network":
            import networksettings
            return networksettings.cli(args.arguments, args.json)
        if args.action == "akita":
            import akitalabs
            if (args.operation == "list") != (args.app is None):
                akita.error("list takes no app ID. Other actions require one app ID.")
            if args.section and args.operation != "manual":
                akita.error("Only manual takes a guide name.")
            if args.json:
                if args.operation != "list":
                    akita.error("--json is only available for list")
                print(json.dumps(akitalabs.inventory(), sort_keys=True))
                return 0
            if args.operation == "manual":
                sections = (args.section,) if args.section else akitalabs.MANUAL_SECTIONS
                print("\n".join(akitalabs.read_manual(args.app, part) for part in sections), end="")
                return 0
            if args.operation == "launch" and os.geteuid() == 0:
                akita.error("Launch applications as your desktop user")
            code, message = akitalabs._main([args.operation] + ([args.app] if args.app else []))
            if message:
                print(message, file=sys.stderr if code else sys.stdout)
            return code
        if args.action == "apps":
            if args.json:
                application.error("--json is unavailable for app commands")
            if args.operation in ("status", "trial", "confirm", "rollback"):
                if len(args.names) != (0 if args.operation == "status" else 1):
                    application.error("status takes no name. trial, confirm and rollback require one name.")
                result = beupdate.update(args.operation, args.names[0] if args.names else None)
                display("update", result)
                return 0
            if (args.operation == "install") != bool(args.names):
                application.error("install requires one or more app names. Other actions take no names.")
            return apps(args.operation, args.names)
        if args.action == "version":
            result = product_version()
            if public and not args.json:
                edition = releasecheck.installed()[3]
                print(f'Adamantium {edition.title()} {result["product"]}  ·  '
                      f'{result["channel"].title()} channel  ·  Build {result["build"]}')
                return 0
        elif args.action == "inventory":
            result = inventory()
        elif args.action == "vm":
            result = manager(args)
        elif args.action == "plan":
            result = preview(args)
        elif args.action == "qualify":
            return qualify(args.manifest, args.json)
        elif args.action == "zfs":
            result = zfsmgr.manage(args.operation, args.arguments)
        else:
            if args.operation == "status" and args.name:
                parser.error("status takes no name")
            automatic = args.operation == "stage" and not args.name
            if automatic:
                args.name = datetime.now(timezone.utc).strftime("adamantium-%Y%m%d-%H%M%S")
            try:
                result = beupdate.update(args.operation, args.name)
            except beupdate.NoAppUpdates:
                # apps upgrade requests an automatically named clone only
                # if needed. Named or JSON requests require a staged result.
                if not automatic or args.json:
                    raise
                return 0
        if args.json:
            print(json.dumps(dict(version=1, kind=args.action, **result)))
        else:
            display(args.action, result)
            if args.action == "update" and args.operation == "stage":
                print(f"Staged {args.name}. To try once, run sudo adam apps trial {args.name}")
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
