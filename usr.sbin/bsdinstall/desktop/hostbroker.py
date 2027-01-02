#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Resource admission for launches serialized by the bhyve profile registry."""

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vmpressure as pressure

POLICY = Path("/etc/bhyve/workloads.json")
ROOT = Path("/var/run/bhyve-profile")
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def distinct(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate policy field {key}")
        result[key] = value
    return result


def integer(n, low=0, high=1 << 30):
    return type(n) is int and low <= n <= high


def cpu_list(value):
    return (isinstance(value, list) and 0 < len(value) <= 4096 and
            all(integer(n, 0, 4095) for n in value) and len(value) == len(set(value)))


def pci_address(value):
    if not isinstance(value, str):
        return False
    match = re.fullmatch(r"pci0:(0|[1-9][0-9]{0,2}):(0|[1-9][0-9]?):[0-7]", value)
    return bool(match and int(match[1]) <= 255 and int(match[2]) <= 31)


def parse(data):
    cfg = json.loads(data, object_pairs_hook=distinct)
    require(isinstance(cfg, dict) and set(cfg) - {"strict_memory"} == {
        "host_mib", "desktop_cpus", "io_cpus", "domains", "guests", "jails"
    }, "expected host_mib, desktop_cpus, io_cpus, domains, guests and jails")
    pressure.strict_memory(cfg)
    require(integer(cfg["host_mib"], 1) and cpu_list(cfg["desktop_cpus"]), "invalid desktop reserve")
    io = cfg["io_cpus"]
    require(isinstance(io, dict) and set(io) <= {"foreground", "background"} and
            all(cpu_list(c) for c in io.values()), "invalid I/O CPU pools")
    domains = cfg["domains"]
    require(isinstance(domains, dict) and all(re.fullmatch(r"0|[1-9][0-9]?", k)
            and integer(v, 1) for k, v in domains.items()), "invalid domain reserves")
    for kind in ("guests", "jails"):
        require(isinstance(cfg[kind], dict) and len(cfg[kind]) <= 256, f"invalid {kind}")
        for name, spec in cfg[kind].items():
            fields = {"memory_mib", "cpus"}
            if kind == "guests":
                fields.add("io")
            optional = {"domain", "cache_level"}
            if kind == "guests":
                optional.update(("pci", "exclude_irqs"))
            require(NAME.fullmatch(name) and isinstance(spec, dict) and
                    set(spec) - optional == fields, f"invalid {kind} entry {name}")
            require(integer(spec["memory_mib"], 1) and cpu_list(spec["cpus"]),
                    f"invalid memory or CPUs for {name}")
            if "cache_level" in spec:
                require(integer(spec["cache_level"], 1, 4), f"invalid shared cache level for {name}")
            if "pci" in spec:
                devices = spec["pci"]
                require(isinstance(devices, list) and len(devices) <= 64 and
                        all(pci_address(d) for d in devices) and len(devices) == len(set(devices)),
                        f"invalid PCI functions for {name}")
            if "exclude_irqs" in spec:
                irqs = spec["exclude_irqs"]
                require(isinstance(irqs, list) and len(irqs) <= 64 and
                        all(integer(n, 0, 65535) for n in irqs) and len(set(irqs)) == len(irqs),
                        f"invalid IRQ exclusions for {name}")
            if kind == "guests":
                require(type(spec["io"]) is str and spec["io"] in io, f"unknown I/O pool for {name}")
            if domains or "domain" in spec:
                require(integer(spec.get("domain")) and str(spec["domain"]) in domains,
                        f"missing domain reserve for {name}")
    return cfg


def load():
    meta = POLICY.parent.lstat()
    require(stat.S_ISDIR(meta.st_mode) and not meta.st_uid and not meta.st_mode & 0o022,
            "unsafe workload policy directory")
    with os.fdopen(os.open(POLICY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        meta = os.fstat(f.fileno())
        require(stat.S_ISREG(meta.st_mode) and not meta.st_uid and not meta.st_mode & 0o022
                and meta.st_size <= 65536, "unsafe workload policy")
        return parse(f.read(65537))


def cpus(text):
    result = set()
    for field in text.strip().split(","):
        match = re.fullmatch(r"([0-9]{1,4})(?:-([0-9]{1,4}))?", field.strip())
        require(match, f"invalid CPU list {text!r}")
        first = int(match[1])
        last = int(match[2] or match[1])
        require(first <= last < 4096 and result.isdisjoint(range(first, last + 1)),
                f"invalid CPU range {field}")
        result.update(range(first, last + 1))
    return result


def topology(xml, physical, logical):
    # The leaf groups with SMT flags represent indivisible physical cores.
    siblings = {}
    for group in ET.fromstring(xml).iter("group"):
        if group.find("./children/group") is not None:
            continue
        ids = cpus(group.findtext("cpu", ""))
        shared = any(flag.get("name") in {"HTT", "SMT", "THREAD"} for flag in group.iter("flag"))
        for cpu in ids:
            require(cpu not in siblings, "overlapping CPU topology groups")
            siblings[cpu] = min(ids) if shared else cpu
    require(len(siblings) == logical and len(set(siblings.values())) == physical,
            "incomplete physical CPU topology")
    return siblings


def cache_groups(xml):
    return [(int(g.get("cache-level")), cpus(g.findtext("cpu", "")))
            for g in ET.fromstring(xml).iter("group") if g.get("cache-level") in ("1", "2", "3", "4")]


def check_vm(cfg, name, dump):
    spec = cfg["guests"].get(name)
    require(spec is not None, f"VM {name} has no workload budget")
    values = dict(line.split("=", 1) for line in dump.splitlines() if "=" in line)
    require(values.get("name") == name, "VM identity changed during admission")
    size = re.fullmatch(r"([1-9][0-9]{0,10})([mMgG])(?:[bB])?", values.get("memory.size", "256M"))
    require(size and int(size[1]) * (1024 if size[2].lower() == "g" else 1) <= spec["memory_mib"],
            f"{name} needs a larger memory budget or an explicit M/G size")
    count = int(values.get("cpus", "0")) or (
        int(values.get("sockets", "1")) * int(values.get("cores", "1")) * int(values.get("threads", "1")))
    require(0 < count <= len(spec["cpus"]), f"too few CPUs for {name}")
    for index in range(count):
        mask = cpus(values.get(f"vcpu.{index}.cpuset", ""))
        require(mask <= set(spec["cpus"]), f"vCPU {index} outside CPU reservation for {name}")
    require(cpus(values.get("io.cpuset", "")) == set(cfg["io_cpus"][spec["io"]]),
            f"{name} requires the {spec['io']} io.cpuset")
    if "pci" in spec:
        actual = []
        for key, value in values.items():
            if value != "passthru" or not re.fullmatch(r"pci\.\d+\.\d+\.\d+\.device", key):
                continue
            prefix = key.removesuffix("device")
            device = "pci0:" + ":".join(values.get(prefix + k, "") for k in ("bus", "slot", "func"))
            require(not values.get(prefix + "pptdev") and pci_address(device),
                    f"{name} needs explicit PCI bus, slot and function")
            actual.append(device)
        require(sorted(actual) == sorted(spec["pci"]), f"PCI assignment differs from the budget for {name}")


def plan(cfg, owners, live, siblings, total, available, local, caches=(), irq_masks=None):
    """Charge outstanding starts against live headroom and all commitments against capacity."""
    cores = {}
    def own(owner, ids):
        for cpu in ids:
            require(cpu in siblings, f"unknown CPU {cpu}")
            core = siblings[cpu]
            other = cores.setdefault(core, owner)
            require(owner == other, f"physical core conflict on CPU {cpu} between {other} and {owner}")

    own("desktop", cfg["desktop_cpus"])
    for pool, ids in cfg["io_cpus"].items():
        own(f"{pool} I/O", ids)
    memory = pending = 0
    waiting = Counter()
    devices = {}
    detail = []
    for kind, name in sorted(owners):
        spec = cfg[kind].get(name)
        require(spec is not None, f"unbudgeted {kind} entry {name}")
        own(f"{kind}/{name}", spec["cpus"])
        if "cache_level" in spec:
            level = spec["cache_level"]
            require(any(n == level and set(spec["cpus"]) <= group for n, group in caches),
                    f"{name} requires a common L{level} cache")
        for irq in spec.get("exclude_irqs", ()):
            mask = (irq_masks or {}).get(irq)
            require(mask and mask <= siblings.keys(), f"missing CPU mask for IRQ {irq}")
            require({siblings[c] for c in spec["cpus"]}.isdisjoint(siblings[c] for c in mask),
                    f"IRQ {irq} can run on a physical core reserved for {name}")
        for device in spec.get("pci", []):
            require(device not in devices, f"{device} is already reserved by {devices.get(device)}")
            devices[device] = name
        amount = spec["memory_mib"]
        memory += amount
        domain = spec.get("domain")
        if domain is not None:
            require(domain in local and set(spec["cpus"]) <= local[domain][0],
                    f"{name} is outside NUMA domain {domain}")
        running = (kind, name) in live
        if not running:
            pending += amount
            if domain is not None:
                waiting[domain] += amount
        detail.append(dict(kind=kind, name=name, live=running, **spec))
    require(memory + cfg["host_mib"] <= total, "memory commitments exceed physical RAM")
    strict = pressure.strict_memory(cfg)
    needed = pending + cfg["host_mib"]
    limit = f" (strict_memory needs {needed} MiB, {available} MiB free above target)" if strict else ""
    require(needed <= available, "insufficient host memory for pending starts" + limit)
    for domain, demand in waiting.items():
        require(demand + cfg["domains"][str(domain)] <= local[domain][1],
                f"insufficient memory on domain {domain}")
    return dict(reserved_mib=memory, pending_mib=pending, available_mib=available, strict_memory=strict,
                host_mib=cfg["host_mib"], cores=cores, workloads=detail,
                domain_available_mib={d: v[1] for d, v in local.items()})


def registry(root):
    owners = {("guests", p.name) for p in (root / "vm-bhyve-resources").glob("*") if p.is_file()}
    for journal in (root / "active", *(root / "guests").glob("*/active")):
        if journal.is_dir():
            owners.add(("guests", (journal / "vm").read_text().strip()))
            owners.update(("jails", name) for name in (journal / "jails").read_text().splitlines() if name)
    return owners


def mask(*args):
    value = pressure.command("/bin/cpuset", "-g", *args)
    return cpus(value.split(" mask: ", 1)[-1].splitlines()[0])


def report(cfg, requested):
    owners = registry(ROOT)
    live = {("jails", n) for n in pressure.command("/usr/sbin/jls", "name").splitlines()
            if n in cfg["jails"]}
    owners |= requested | live
    live.update((k, n) for k, n in owners if k == "guests" and (Path("/dev/vmm") / n).exists())
    cores, threads = pressure.counters("kern.smp.", "cores cpus")
    xml = pressure.command("/sbin/sysctl", "-n", "kern.sched.topology_spec")
    groups = topology(xml, cores, threads)
    strict = pressure.strict_memory(cfg)
    local = {int(d): (mask("-d", d), pressure.domain_available(int(d), strict=strict))
             for d in cfg["domains"]}
    irqs = {n for kind, name in owners for n in cfg[kind].get(name, {}).get("exclude_irqs", ())}
    irq_masks = {n: mask("-x", str(n)) for n in irqs}
    return plan(cfg, owners, live, groups, pressure.counters("hw.", "physmem")[0] // pressure.MIB,
                pressure.host_available(strict=strict), local, cache_groups(xml), irq_masks)


def bind_jail(cfg, name):
    require(name in cfg["jails"], f"no jail budget for {name}")
    spec = cfg["jails"][name]
    jid = pressure.command("/usr/sbin/jls", "-j", name, "jid").strip()
    require(jid.isdecimal() and int(jid) > 0, "missing jail identity")
    args = ["-l", ",".join(map(str, spec["cpus"]))]
    if "domain" in spec:
        args.extend(["-n", f"prefer:{spec['domain']}"])
    pressure.command("/bin/cpuset", *args, "-j", jid)
    require(mask("-j", jid) == set(spec["cpus"]), f"CPU binding changed for jail {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "guest", "jail", "bind"))
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    require(os.geteuid() == 0, "requires root")
    cfg = load()
    if args.action == "status":
        require(not args.names, "unexpected name")
        ROOT.mkdir(mode=0o700, exist_ok=True)
        with (ROOT / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            print(json.dumps(report(cfg, set()), sort_keys=True))
        return
    # The launchers hold the registry lock across admission and journal
    # publication. The journal itself retains the claim throughout recovery.
    require(args.names and all(NAME.fullmatch(n) for n in args.names), "invalid workload name")
    name, *jails = args.names
    if args.action == "guest":
        check_vm(cfg, name, sys.stdin.read())
        report(cfg, {("guests", name)} | {("jails", n) for n in jails})
    else:
        require(not jails, "expected a single jail")
        if args.action == "jail":
            report(cfg, {("jails", name)})
        else:
            bind_jail(cfg, name)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        sys.exit(f"hostbroker: {error}")
