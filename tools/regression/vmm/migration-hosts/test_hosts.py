# SPDX-License-Identifier: BSD-2-Clause
"""Synthetic hosts only. Never invoke a live host probe."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("hosts", Path(__file__).with_name("hosts.py"))
hosts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosts)


def fixture(amd=False):
    vendor = "AuthenticAMD" if amd else "GenuineIntel"
    data = {"kern.hostuuid": "7a1cc160-01ca-11ee-b5be-0242ac120002", "kern.vm_guest": "none",
            "hw.model": "test model", "security.jail.jailed": "0", "kern.smp.cpus": "2",
            "kern.bootfile": "/boot/kernel/kernel", "kern.conftxt": "options\tBHYVE_SNAPSHOT",
            "kern.version": "FreeBSD 16.0-CURRENT", "kern.timecounter.invariant_tsc": "1",
            "kern.timecounter.smp_tsc": "1", "machdep.tsc_freq": "2300000000"}
    data.update({"hw.vmm." + key: "1" for key in hosts.BACKENDS[vendor]})

    def command(path, *args, **opts):
        if path == "/sbin/sysctl":
            return data[args[1]]
        if path == "/usr/sbin/bhyvectl":
            assert not args and opts["usage"]
            return "[--suspend=...] [--precopy=...] [--suspend-delta=...] [--check-snapshot]"
        return {"/sbin/kldstat": " 3   1 0x000 2000 vmm.ko (/boot/kernel/vmm.ko)\n",
                "/usr/bin/nm": "0000 T vm_snapshot_req\n0010 T vm_restore_time",
                "/usr/bin/ldd": "\tlibvmmapi.so.7 => /usr/lib/libvmmapi.so.7 (0x0)"}[path]

    values = {"max_basic": 0x1f, "max_ext": 0x8000000a, "1.ecx": 0x0c000000 if amd else 0x0c000020,
              "xcr0.lo": 7, "xsave_size": 832, "80000001.ecx": 4 if amd else 0, "svm": int(amd)}
    line = vendor + " " + " ".join(f"{values.get(key, 0):08x}" for key in hosts.REGS)
    with patch.object(hosts, "command", command), patch.object(hosts, "fingerprint", hosts.digest), \
            patch.object(hosts.os, "uname", return_value=SimpleNamespace(sysname="FreeBSD", machine="amd64")), \
            patch.object(Path, "read_bytes", return_value=b"check_snapshot\0suspend_delta\0"):
        return hosts.collect(hosts.parse_cpu(["0 " + line, "1 " + line]))


class MigrationHosts(unittest.TestCase):
    def setUp(self):
        self.a = fixture()
        self.b = deepcopy(self.a)
        self.b["host_id"] = "b" * 64

    def test_fixture_collection_and_offline_cli(self):
        for amd in (False, True):
            report = fixture(amd)
            self.assertEqual(hosts.check(report), [])
            self.assertEqual(report["libvmmapi"], hosts.digest("/usr/lib/libvmmapi.so.7"))
            self.assertEqual(report["vmm.ko"], hosts.digest("/boot/kernel/vmm.ko"))
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("source.json", "destination.json")]
            for path, report in zip(paths, (self.a, self.b)):
                path.write_text(json.dumps(report))
            cmd = [sys.executable, "-B", hosts.__file__, "compare"]
            proc = subprocess.run(cmd + paths, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("untested", proc.stderr)
            proc = subprocess.run(cmd + [paths[0]] * 2, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("same host", proc.stderr)

    def test_nested_partial_and_unavailable(self):
        for key, value in (("guest", "kvm"), ("guest", "bhyve"), ("jail", "1"),
                           ("ncpus", "4"), ("smp_tsc", "0"), ("arch", "arm64"),
                           ("invariant", "0"), ("tsc_hz", "2345000000"), ("vmm", {})):
            with self.subTest(key=key):
                self.assertTrue(hosts.compare(self.a, {**self.b, key: value}))
        for key in (*hosts.PROBES, "host_id", *hosts.HASHES):
            with self.subTest(key=key):
                self.assertTrue(hosts.compare(self.a, {**self.b, key: None}))
        for key in hosts.HASHES:
            with self.subTest(key=key):
                self.assertIn(f"{key} differs", hosts.compare(self.a, {**self.b, key: "c" * 64}))

    def test_cpu_and_backend(self):
        self.b["vmm"]["vmx.cap.posted_interrupts"] = "0"
        self.assertIn("hw.vmm.vmx.cap.posted_interrupts differs", str(hosts.compare(self.a, self.b)))
        for key in ("1.ecx", "7.0.ebx", "xcr0.lo", "xsave_size", "d.7.offset"):
            other = deepcopy(self.b)
            for cpu in other["cpus"].values():
                cpu[key] = "8c000020"
            self.assertIn(f"CPU {key} differs", str(hosts.compare(self.a, other)))
            if key == "1.ecx":
                self.assertIn("hypervisor", str(hosts.check(other)))
        self.b["cpus"]["1"]["1.edx"] = "00000001"
        self.assertIn("heterogeneous", str(hosts.check(self.b)))
        self.b["vmm"]["vmx.initialized"] = "0"
        self.assertIn("VMX", str(hosts.check(self.b)))
        self.assertIn("vendor differs", str(hosts.compare(self.a, fixture(True))))
        with self.assertRaises(ValueError):
            hosts.parse_cpu(["0 GenuineIntel 00000001"])
