# SPDX-License-Identifier: BSD-2-Clause
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hostbroker as broker


class Workloads(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "host_mib": 512, "desktop_cpus": [0], "io_cpus": {"foreground": [1], "background": [4]},
            "domains": {"0": 128, "1": 128},
            "guests": {"game": {"memory_mib": 1536, "cpus": [2], "domain": 1, "io": "foreground"}},
            "jails": {"build": {"memory_mib": 256, "cpus": [3], "domain": 1}},
        }
        self.active = {("guests", "game"), ("jails", "build")}
        self.topo = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 2}
        self.dump = "name=game\ncpus=1\nvcpu.0.cpuset=2\nmemory.size=1G\nio.cpuset=1"

    def plan(self, live=frozenset(), available=3000, local=2048, total=4096):
        return broker.plan(broker.parse(json.dumps(self.cfg)), self.active, live, self.topo, total,
                           available, {0: ({0, 1, 4}, 1024), 1: ({2, 3, 5}, local)})

    def test_reserve_before_start(self):
        self.assertEqual(self.plan()["pending_mib"], 1792)
        with self.assertRaisesRegex(ValueError, "host memory"):
            self.plan(available=2303)
        with self.assertRaisesRegex(ValueError, "domain 1"):
            self.plan(local=1919)

    def test_strict_admission_uses_free_host_and_domain_pages(self):
        # Two pending starts need 1792 MiB plus 512 MiB for the host.
        def report(strict, host_free=2303, domain_free=1920):
            cfg = broker.parse(json.dumps(dict(self.cfg, strict_memory=strict)))
            mib = broker.pressure.MIB
            pages = mib // 4096
            samples = [
                [5, 6], [1024 * pages, 0, 0], [(domain_free + 64) * pages, 128 * pages, 64 * pages],
                [4096 * mib], [4096, 4096 * pages, (host_free + 64) * pages, 64 * pages, 0],
                [512 * mib, 128 * mib, 256 * mib, 0, 0, 0],
            ]
            with patch.object(broker, "registry", return_value=set()), \
                 patch.object(broker.Path, "exists", return_value=False), \
                 patch.object(broker, "topology", return_value=self.topo), \
                 patch.object(broker, "mask", side_effect=[{0, 1, 4}, {2, 3, 5}]), \
                 patch.object(broker.pressure, "command", side_effect=["", "<groups/>"]), \
                 patch.object(broker.pressure.os, "sysconf", return_value=4096), \
                 patch.object(broker.pressure, "counters", side_effect=samples):
                return broker.report(cfg, self.active)

        self.assertEqual(report(False)["available_mib"], 2559)
        with self.assertRaisesRegex(ValueError, "strict_memory needs 2304 MiB, 2303 MiB"):
            report(True)
        with self.assertRaisesRegex(ValueError, "domain 1"):
            report(True, host_free=2304, domain_free=1919)
        accepted = report(True, host_free=2304)
        self.assertTrue(accepted["strict_memory"])
        self.assertEqual(accepted["available_mib"], 2304)
        self.assertEqual(accepted["domain_available_mib"][1], 1920)

    def test_running_and_capacity(self):
        report = self.plan({("guests", "game")}, available=768, local=384)
        self.assertEqual((report["reserved_mib"], report["pending_mib"]), (1792, 256))
        with self.assertRaisesRegex(ValueError, "physical RAM"):
            self.plan(self.active, total=2303)

    def test_sibling_and_domain(self):
        self.cfg["jails"]["build"]["cpus"] = [5]
        with self.assertRaisesRegex(ValueError, "physical core"):
            self.plan()
        self.cfg["jails"]["build"].update(cpus=[3], domain=0)
        with self.assertRaisesRegex(ValueError, "outside NUMA"):
            self.plan()

    def test_io_and_vm_constraints(self):
        broker.check_vm(self.cfg, "game", self.dump)
        for value in ("memory.size=4G", "cpus=2", "vcpu.0.cpuset=3", "io.cpuset=4", "name=bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                broker.check_vm(self.cfg, "game", self.dump + "\n" + value)
        self.cfg["io_cpus"]["background"] = [1]
        with self.assertRaisesRegex(ValueError, "physical core"):
            self.plan()

    def test_cache_locality_and_exact_passthrough(self):
        device = "pci0:2:0:1"
        self.cfg["guests"]["game"].update(pci=[device], cache_level=3)
        cfg = broker.parse(json.dumps(self.cfg))
        config = self.dump + ("\npci.0.5.0.device=passthru\npci.0.5.0.bus=2"
                              "\npci.0.5.0.slot=0\npci.0.5.0.func=1")
        broker.check_vm(cfg, "game", config)
        for dump in (self.dump, config + "\npci.0.5.0.func=0", config + "\npci.0.5.0.pptdev=ppt0"):
            with self.assertRaisesRegex(ValueError, "PCI"):
                broker.check_vm(cfg, "game", dump)
        local = {1: ({2, 3, 5}, 2048)}
        with self.assertRaisesRegex(ValueError, "common L3"):
            self.plan()
        caches = broker.cache_groups('<groups><group cache-level="3"><cpu>2,3,5</cpu></group></groups>')
        broker.plan(cfg, self.active, set(), self.topo, 4096, 3000, local, caches)
        cfg["guests"]["other"] = dict(cfg["guests"]["game"], cpus=[3])
        with self.assertRaisesRegex(ValueError, "already reserved"):
            broker.plan(cfg, {("guests", "game"), ("guests", "other")}, set(), self.topo,
                        4096, 3000, local, caches)

    def test_optional_budget_validation(self):
        for spec in (dict(cache_level=True), dict(cache_level=5), dict(pci="ppt0"),
                     dict(exclude_irqs=[True]), dict(exclude_irqs=[23, 23]),
                     dict(pci=["pci0:256:0:0"]), dict(pci=["pci0:0:0:0"] * 2)):
            self.cfg["guests"]["game"].update(spec)
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                broker.parse(json.dumps(self.cfg))
            for field in spec:
                del self.cfg["guests"]["game"][field]

    def test_irq_must_avoid_both_siblings(self):
        self.cfg["guests"]["game"].update(exclude_irqs=[24])
        cfg = broker.parse(json.dumps(self.cfg))
        args = cfg, self.active, set(), self.topo, 4096, 3000, {1: ({2, 3, 5}, 2048)}
        broker.plan(*args, irq_masks={24: {1}})
        for masks in ({24: {5}}, {24: {0, 2}}, {24: {10}}, {}):
            with self.assertRaisesRegex(ValueError, "IRQ 24"):
                broker.plan(*args, irq_masks=masks)

    def test_topology(self):
        xml = """<groups><group><cpu>0,1,2</cpu><children>
        <group><cpu>0, 2</cpu><flags><flag name="THREAD"/></flags></group>
        <group><cpu>1</cpu></group></children></group></groups>"""
        self.assertEqual(broker.topology(xml, 2, 3), {0: 0, 2: 0, 1: 1})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            broker.topology(xml, 3, 3)

    def test_invalid_policy(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            broker.parse('{"host_mib": 1, "host_mib": 2}')
        for value in (0, 1, None, "true", []):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "strict_memory"):
                broker.parse(json.dumps(dict(self.cfg, strict_memory=value)))
        for value in ([], [-1], [False], [1, 1], ["2"], [999999]):
            self.cfg["desktop_cpus"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.plan()

    def test_recovery_journals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            journal = root / "guests/game/active"
            journal.mkdir(parents=True)
            (journal / "vm").write_text("game\n")
            (journal / "jails").write_text("build\n")
            resources = root / "vm-bhyve-resources"
            resources.mkdir()
            (resources / "other").touch()
            self.assertEqual(broker.registry(root), self.active | {("guests", "other")})
