# SPDX-License-Identifier: BSD-2-Clause
"""Exercise power transactions without invoking real power or VM commands."""

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import vmsleep
from vmagent import AgentError


class SleepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root / "runtime"
        self.vmm = self.root / "vmm"
        self.vmm.mkdir()
        self.runtime.mkdir()
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.calls = []
        for name, value in (("RUNTIME", self.runtime), ("VMM", self.vmm),
                            ("PROFILE_ROOT", self.profiles),
                            ("power_ready", lambda: True), ("command", self.command),
                            ("run_action", self.agent)):
            mock = patch.object(vmsleep, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        # The real production helper enforces root ownership of profiles.
        mock = patch.object(vmsleep, "profile_path",
                            lambda name, vm: self.profiles / (name + ".profile"))
        mock.start()
        self.addCleanup(mock.stop)

    def start(self, vm):
        journal = self.runtime / "guests" / vm / "active"
        journal.mkdir(parents=True)
        (journal / "vm").write_text(vm + "\n")
        (journal / "view").write_text(f"vm={vm}\nprofile={vm}\nagent=managed\n")
        (self.profiles / (vm + ".profile")).write_text(f"vm={vm}\n")
        (self.vmm / vm).touch()

    def agent(self, vm, action):
        self.calls.append((vm, action))
        if action == "shutdown":
            (self.vmm / vm).unlink()
            shutil.rmtree(self.runtime / "guests" / vm / "active")
        return {"ready": True}

    def command(self, *args, timeout=10):
        self.calls.append(args)
        if args[-1] in ("kern.power.suspend", "kern.power.hibernate"):
            return "fw_suspend" if args[-1].endswith("suspend") else "fw_hibernate"
        if args[-1] == "kern.power.supported_stype":
            return "awake fw_suspend fw_hibernate"
        if args[0] == vmsleep.CTL and args[1] == "vm-start":
            self.start(args[2])
        return ""

    def test_graceful_sleep_resume(self):
        self.start("gaming")
        self.start("dev")
        vmsleep.request("sleep", True)
        self.assertTrue((self.runtime / vmsleep.GUARD).exists())
        self.assertEqual(vmsleep.read_transaction()["phase"], "requested")
        pings = [index for index, call in enumerate(self.calls) if call[-1] == "ping"]
        stops = [index for index, call in enumerate(self.calls) if call[-1] == "shutdown"]
        self.assertLess(max(pings), min(stops))
        self.assertFalse(list(self.vmm.iterdir()))
        vmsleep.preflight()
        vmsleep.resume()
        self.assertEqual(sorted(item.name for item in self.vmm.iterdir()), ["dev", "gaming"])
        self.assertIsNone(vmsleep.read_transaction())
        self.assertFalse((self.runtime / vmsleep.GUARD).exists())

    def test_unresponsive_agent_cancels_before_shutdown(self):
        self.start("gaming")
        with patch.object(vmsleep, "run_action", side_effect=AgentError("unresponsive")):
            with self.assertRaises(vmsleep.SleepError):
                vmsleep.request("sleep", True)
        self.assertTrue((self.vmm / "gaming").exists())
        self.assertIsNone(vmsleep.read_transaction())
        self.assertNotIn(("/usr/sbin/zzz",), self.calls)

    def test_direct_suspend_veto(self):
        self.start("gaming")
        with self.assertRaises(vmsleep.SleepError):
            vmsleep.preflight()
        self.assertFalse((self.runtime / vmsleep.GUARD).exists())


if __name__ == "__main__":
    unittest.main()
