# SPDX-License-Identifier: BSD-2-Clause

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import subprocess
import unittest
from unittest.mock import patch

import vmpressure as vm


CONFIG = '''{"reserve_mib":2048,"step_mib":64,"guests":{
    "fedora":{"floor_mib":384,"limit_mib":512},
    "debian":{"floor_mib":256,"limit_mib":256}}}'''

REPORT = """balloon_enabled=1
balloon_sample=51
balloon_age_ms=300
balloon_capacity_bytes=1073741824
balloon_target_bytes=0
balloon_actual_bytes=0
balloon_guest_total=1048576000
balloon_guest_available=805306368
balloon_guest_swap_out=0
balloon_guest_oom_kills=0
balloon_guest_alloc_stalls=0
"""


class PressureTests(unittest.TestCase):
    def setUp(self):
        self.controller = vm.Controller(vm.parse_config(CONFIG))
        self.sample = vm.parse_sample(REPORT)

    def cycle(self, host, now=100, target=0, **values):
        data = dict(token=now, target=target, actual_bytes=target * vm.MIB)
        data.update(values)
        return self.controller.plan(host, {"fedora": replace(self.sample, **data)}, now)

    def test_numa_reserves(self):
        policy = CONFIG.replace('"guests"', '"domains":{"0":512,"1":768},"guests"').replace(
            '"fedora":{', '"fedora":{"domain":0,').replace('"debian":{', '"debian":{"domain":1,')
        config = vm.parse_config(policy)

        def plan(host, domains, fedora=self.sample, debian=self.sample):
            return vm.Controller(config).plan(host, {"fedora": fedora, "debian": debian},
                                              1, preview=True, domain_mib=domains)

        self.assertIsNone(plan(0, {}))
        self.assertIsNone(plan(4096, {0: 512, 1: 768}))
        change = plan(4096, {0: 500, 1: 1024})
        self.assertEqual((change.name, change.target, change.reason), ("fedora", 12, "domain 0 below reserve"))
        self.assertEqual(plan(0, {0: 400, 1: 1024}).name, "fedora")
        inflated = replace(self.sample, target=64, actual_bytes=64 * vm.MIB)
        self.assertIsNone(plan(4096, {0: 516}, fedora=inflated))
        self.assertEqual(plan(4096, {0: 700}, fedora=inflated).target, 0)
        urgent = replace(inflated, available=100)
        self.assertEqual(plan(0, {0: 0}, debian=urgent).name, "debian")
        for bad in ('"domain":true', '"domain":2', '"domain":"0"', '"domain":null'):
            with self.assertRaises(ValueError):
                vm.parse_config(policy.replace('"domain":0', bad))
        for bad in ('"00":512', '"-1":512', '"0":false', '"256":512'):
            with self.assertRaises(ValueError):
                vm.parse_config(policy.replace('"0":512', bad))

    @patch.object(vm, "counters", return_value=[400, 200, 88])
    def test_numa_headroom(self, counters):
        with patch.object(vm.os, "sysconf", return_value=4096):
            self.assertEqual(vm.domain_available(2), 2)
            counters.assert_called_once_with("vm.domain.2.stats.", "free_count inactive free_target")
            counters.return_value = [0, 0, 512]
            self.assertEqual(vm.domain_available(2), 0)

    def test_bad_policies(self):
        for value in ('{}', CONFIG.replace('debian', 'fedora'),
                      CONFIG.replace('debian', '../vm'), CONFIG.replace('64', '257'),
                      CONFIG.replace('256', 'true'), CONFIG.replace('512', '0'),
                      CONFIG.replace('limit_mib', 'limit_mb')):
            with self.assertRaises(ValueError):
                vm.parse_config(value)
        for value in ("1", "0", '"true"', "null", "{}"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "strict_memory"):
                vm.parse_config(CONFIG.replace('"step_mib"', f'"strict_memory":{value},"step_mib"'))

    def test_unsupported_disabled_stale_or_untrusted(self):
        for output in ('balloon_enabled=0', REPORT.replace('enabled=1', 'enabled=0'),
                       REPORT.replace('ms=300', 'ms=5000'), REPORT + 'balloon_sample=1',
                       REPORT.replace('bytes=0', 'bytes=4096'), REPORT.replace('=51', '=-2'),
                       REPORT.replace('805306368', '1258291200'), REPORT.replace('1048576000', '0')):
            with self.assertRaises(ValueError):
                vm.parse_sample(output)

    def test_host_deficit_and_headroom(self):
        self.assertIsNone(self.cycle(1900))
        self.assertIsNone(self.cycle(1900))  # duplicate sample
        self.assertIsNone(self.cycle(1900, 105, available=448))
        self.assertEqual(self.cycle(1900, 110, available=453).target, 5)
        self.assertEqual(self.cycle(2040, 115).target, 8)
        self.assertIsNone(self.cycle(1900, 120, pressure=(0, None, 0)))
        self.assertIsNone(self.cycle(1900, 185, pressure=(0, None, 0)))

    def test_limits_and_pending_target(self):
        self.assertIsNone(self.cycle(1200, target=496))
        self.assertIsNone(self.cycle(1200, 105, target=496, actual_bytes=492 * vm.MIB))
        self.assertEqual(self.cycle(1200, 110, target=496).target, 512)
        self.assertIsNone(self.cycle(1200, 115, target=496, capacity=992))

    def test_above_cap_returns_memory_and_does_not_inflate(self):
        self.assertIsNone(self.cycle(1200, target=600))
        change = self.cycle(1200, 105, target=600, available=100)
        self.assertEqual((change.target, change.reason), (536, "guest pressure"))
        self.controller = vm.Controller(vm.parse_config(CONFIG))
        change = self.cycle(2176, target=600)
        self.assertEqual((change.target, change.reason), (536, "host surplus"))

    def test_oom_stalls_and_swap_out(self):
        for counters in ((1, 0, 0), (0, 42, 0), (0, 0, 1)):
            self.setUp()
            self.assertIsNone(self.cycle(1200, target=64))
            change = self.cycle(1200, 105, target=64, pressure=counters)
            self.assertEqual(change.target, 0)
            self.controller.expected["fedora"] = 0
            self.assertIsNone(self.cycle(1200, 110, pressure=counters))
            self.assertEqual(self.cycle(1200, 165, pressure=counters).target, 64)

    def test_surplus_hysteresis_and_floor(self):
        self.assertIsNone(self.cycle(2150, target=128))
        self.assertEqual(self.cycle(2176, 105, target=128).target, 64)
        self.assertEqual(self.cycle(1500, 110, target=128, available=320).target, 64)

    def test_manual_override(self):
        self.cycle(1200)
        self.assertIsNone(self.cycle(1200, 105, target=32))
        self.assertIsNone(self.cycle(1200, 110))
        self.assertIn("fedora", self.controller.paused)

    def test_shared_budget_priority_and_rotation(self):
        samples = {"fedora": self.sample, "debian": self.sample}
        self.controller.plan(1500, samples, 100)
        samples = {k: replace(v, token=52) for k, v in samples.items()}
        first = self.controller.plan(1500, samples, 105)
        self.assertEqual(first.name, "debian")
        self.controller.last_change[first.name] = 105
        self.controller.expected[first.name] = first.target
        samples = {"fedora": replace(self.sample, token=53),
                   "debian": replace(self.sample, token=53, target=64, actual_bytes=64 * vm.MIB)}
        self.assertEqual(self.controller.plan(1500, samples, 110).name, "fedora")
        samples = {k: replace(v, token=54) for k, v in samples.items()}
        samples["debian"] = replace(samples["debian"], available=32)
        change = self.controller.plan(1500, samples, 115)
        self.assertEqual((change.name, change.target), ("debian", 0))

    @patch("vmpressure.command")
    def test_host_estimate(self, run):
        pages = "4096\n2048\n512\n256\n512\n"
        run.side_effect = [pages, "5242880 3145728 4194304 0 0 0"]
        self.assertEqual(vm.host_available(), 5)
        run.side_effect = [pages, subprocess.CalledProcessError(1, "sysctl")]
        self.assertEqual(vm.host_available(), 3)
        run.side_effect = ["0 0 1 2 3"]
        with self.assertRaises(ValueError):
            vm.host_available()

    @patch("vmpressure.counters")
    def test_strict_free_pages_skip_arc_and_round_after_target(self, counters):
        counters.return_value = [4096, 2048, 513, 258, 1024]
        self.assertEqual(vm.host_available(strict=True), 0)
        counters.return_value = [4096, 2048, 514, 258, 1024]
        self.assertEqual(vm.host_available(strict=True), 1)
        counters.return_value = [4096, 2048, 254, 258, 1024]
        self.assertEqual(vm.host_available(strict=True), 0)
        self.assertEqual(counters.call_count, 3)
        self.assertTrue(all(c.args[0] == "vm.stats.vm.v_" for c in counters.call_args_list))

    @patch("vmpressure.domain_available", return_value=1024)
    @patch("vmpressure.host_available", return_value=2000)
    @patch("vmpressure.command", side_effect=[REPORT, ""])
    def test_strict_preview_preserves_balloon_limits(self, command, host, domain):
        data = CONFIG.replace('"guests"', '"strict_memory":true,"domains":{"0":512},"guests"')
        data = data.replace('"fedora":{', '"fedora":{"domain":0,')
        controller = vm.Controller(vm.parse_config(data))
        with redirect_stdout(StringIO()) as output:
            controller.tick(preview=True)
        host.assert_called_once_with(strict=True)
        domain.assert_called_once_with(0, strict=True)
        self.assertIn("Strict memory policy", output.getvalue())
        self.assertIn("Would request fedora balloon 0 -> 48 MiB", output.getvalue())
        self.assertEqual(command.call_count, 2)

    @patch("vmpressure.host_available", return_value=1800)
    @patch("vmpressure.command")
    def test_check_before_apply(self, run, host):
        offline = subprocess.CalledProcessError(1, "bhyvectl")
        run.side_effect = [REPORT, offline, REPORT, offline,
                           REPORT.replace("=51", "=52"), offline, ""]
        with redirect_stdout(StringIO()) as output:
            vm.Controller(vm.parse_config(CONFIG)).tick(preview=True)
            self.assertIn("Would request", output.getvalue())
            self.assertEqual(run.call_count, 2)
            self.controller.tick()
            self.assertEqual(run.call_count, 4)
            self.controller.tick()
        run.assert_called_with(vm.CTL, "--vm=fedora", "--set-balloon=64M",
                               "--if-balloon-sample=52")
        self.assertEqual(self.controller.expected, {"fedora": 64})

    @patch("vmpressure.host_available", return_value=1800)
    @patch("vmpressure.command")
    def test_rejected_write_never_falls_back(self, run, host):
        run.side_effect = [REPORT, "", REPORT.replace("=51", "=52"), "",
                           subprocess.CalledProcessError(1, "stale")]
        self.controller.tick()
        with self.assertRaises(subprocess.CalledProcessError):
            self.controller.tick()
        self.assertEqual(run.call_count, 5)
        self.assertEqual(self.controller.expected["fedora"], 0)


if __name__ == "__main__":
    unittest.main()
