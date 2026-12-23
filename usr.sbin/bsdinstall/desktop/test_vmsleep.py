# SPDX-License-Identifier: BSD-2-Clause
"""Exercise power transactions without invoking real power or VM commands."""

from pathlib import Path
import fcntl
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import vmsleep
from vmagent import AgentError

REAL_POWER_READY = vmsleep.power_ready
SLEEP_SCRIPT = Path(__file__).with_name("desktop-sleep.sh")


class SleepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root / "runtime"
        self.persistent = self.root / "persistent"
        self.vmm = self.root / "vmm"
        self.vmm.mkdir()
        self.runtime.mkdir()
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.view = self.root / "view"
        self.manager_lock = self.root / "manager.lock"
        self.configs = self.root / "configs"
        self.configs.mkdir()
        self.calls = []
        for name, value in (("RUNTIME", self.runtime), ("PERSISTENT", self.persistent),
                            ("VMM", self.vmm), ("boot_id", lambda: "first boot"),
                            ("PROFILE_ROOT", self.profiles),
                            ("VIEW_ROOT", self.view), ("VM_MANAGER_LOCK", self.manager_lock),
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
        # Runtime ownership records on the installed system are root-owned.
        lstat = Path.lstat

        def root_records(path):
            info = lstat(path)
            if path.parent in (self.runtime / "vm-bhyve", self.configs):
                return SimpleNamespace(st_uid=0, st_mode=info.st_mode)
            return info

        self.enterContext(patch.object(Path, "lstat", root_records))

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

    def start_manager(self, vm):
        config = self.configs / (vm + ".conf")
        config.write_text("desktop_agent=yes\n")
        record = self.runtime / "vm-bhyve" / vm
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(f"vm={vm}\nmanager=vm-bhyve\nconfig={config}\n")
        state = self.view / vm / "state"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(f"vm={vm}\nmanager=vm-bhyve\nagent=managed\nphase=running\n")
        (self.vmm / vm).touch()

    def command(self, *args, timeout=10):
        self.calls.append(args)
        if args[-1] in ("kern.power.suspend", "kern.power.hibernate"):
            return "fw_suspend" if args[-1].endswith("suspend") else "fw_hibernate"
        if args[-1] == "kern.power.supported_stype":
            return "awake fw_suspend fw_hibernate"
        if args[0] == vmsleep.CTL and args[1] == "vm-start":
            self.start(args[2])
        if args[0] == vmsleep.VM_MANAGER:
            if args[1:3] == ("desktop", "config"):
                return str(self.configs / (args[3] + ".conf"))
            if args[1:3] == ("desktop", "agent") and args[-1] == "shutdown":
                (self.vmm / args[3]).unlink()
                (self.runtime / "vm-bhyve" / args[3]).unlink()
                shutil.rmtree(self.view / args[3])
            if args[1] == "start":
                self.start_manager(args[2])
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

    def test_software_hibernate_without_polled_storage_keeps_guests_running(self):
        self.start("gaming")

        def command(*args, timeout=10):
            if args[-1] == "kern.power.hibernate":
                return "sw_hibernate"
            if args[-1] == "kern.power.supported_stype":
                return "awake sw_hibernate"
            if args[-1] == "hw.hibernate.storage":
                return "vtbd1p1"
            if args[-1] == "hw.hibernate.polled_writer":
                return "0"
            return self.command(*args, timeout=timeout)

        with patch.object(vmsleep, "command", command):
            with self.assertRaisesRegex(vmsleep.SleepError, "polled writer"):
                vmsleep.request("hibernate", True)
        self.assertTrue((self.vmm / "gaming").exists())
        self.assertIsNone(vmsleep.read_transaction())
        self.assertFalse((self.runtime / vmsleep.GUARD).exists())
        self.assertEqual(self.calls, [])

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

    def test_cold_boot_recovery(self):
        self.start("gaming")
        vmsleep.request("hibernate", True)
        shutil.rmtree(self.runtime)
        self.runtime.mkdir()
        with patch.object(vmsleep, "boot_id", return_value="second boot"):
            vmsleep.resume()
            self.assertFalse(list(self.vmm.iterdir()))
            self.assertIsNotNone(vmsleep.read_transaction())
            vmsleep.resume(manually=True)
        self.assertTrue((self.vmm / "gaming").exists())
        self.assertIsNone(vmsleep.read_transaction())

    def test_mixed_manager_sleep_resume(self):
        self.start("gaming")
        self.start_manager("fedora")
        vmsleep.request("sleep", True)
        transaction = vmsleep.read_transaction()
        manager = next(guest for guest in transaction["guests"] if guest["vm"] == "fedora")
        self.assertEqual(manager["manager"], "vm-bhyve")
        self.assertEqual(manager["status"], "stopped")
        pings = [i for i, call in enumerate(self.calls) if call[-1] == "ping"]
        stops = [i for i, call in enumerate(self.calls) if call[-1] == "shutdown"]
        self.assertEqual(len(pings), 2)
        self.assertLess(max(pings), min(stops))
        vmsleep.preflight()
        vmsleep.resume()
        self.assertEqual(vmsleep.running_vms(), {"gaming", "fedora"})
        self.assertIn((vmsleep.VM_MANAGER, "start", "fedora"), self.calls)
        self.assertIsNone(vmsleep.read_transaction())

    def test_manager_profile_transition_veto(self):
        self.start_manager("fedora")
        with self.manager_lock.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(vmsleep.SleepError, "profile operation"):
                vmsleep.request("sleep", True)
        self.assertFalse((self.runtime / vmsleep.GUARD).exists())
        self.assertEqual(vmsleep.running_vms(), {"fedora"})

    def test_duplicate_manager_reservation(self):
        self.start("gaming")
        self.start_manager("gaming")
        with self.assertRaises(vmsleep.SleepError):
            vmsleep.request("sleep", True)
        self.assertFalse((self.runtime / vmsleep.GUARD).exists())

    def test_leftover_suspend_pid_does_not_block_the_next_request(self):
        pid = self.root / "rc.suspend.pid"
        pid.write_text("999999\n")

        def command(*args, timeout=10):
            return {"kern.power.request_pending": "0",
                    "hw.acpi.pending_sleep_type": "awake"}[args[-1]]

        with patch.object(vmsleep, "SUSPEND_PID", pid), patch.object(vmsleep, "command", command):
            self.assertTrue(REAL_POWER_READY())
            pid.write_text("")
            self.assertTrue(REAL_POWER_READY())
            holder = self.root / "hold.py"
            holder.write_text(
                "import fcntl, os, sys, time\n"
                "fd = os.open(sys.argv[1], os.O_RDWR)\n"
                "fcntl.lockf(fd, fcntl.LOCK_SH)\n"
                "sys.stdout.write('locked\\n')\n"
                "sys.stdout.flush()\n"
                "time.sleep(30)\n")
            proc = subprocess.Popen([sys.executable, str(holder), str(pid)],
                                    stdout=subprocess.PIPE, text=True)
            self.addCleanup(proc.kill)
            self.assertEqual(proc.stdout.readline(), "locked\n")
            self.assertFalse(REAL_POWER_READY())
            proc.kill()
            proc.wait(timeout=5)
            proc.stdout.close()
            self.assertTrue(REAL_POWER_READY())

    def test_failed_resume_scan_keeps_device_inventory(self):
        source = SLEEP_SCRIPT.read_text()
        match = re.search(r"^recover_devices\(\)\n\{.*?\n\}", source, re.M | re.S)
        self.assertIsNotNone(match)
        log = self.root / "sleep-log"
        state = self.root / "devices-before"
        bindir = self.root / "bin"
        log.mkdir()
        bindir.mkdir()
        state.write_text("nvme0 (suspended)\n")
        marker = self.root / "devinfo-calls"
        devinfo = bindir / "devinfo"
        devinfo.write_text(
            "#!/bin/sh\n"
            f"if [ -e {shlex.quote(str(marker))} ]; then exit 1; fi\n"
            f"touch {shlex.quote(str(marker))}\n"
            "exit 0\n")
        devinfo.chmod(0o755)
        script = self.root / "recover.sh"
        script.write_text(
            match.group(0) + "\n"
            f"sleep_log={shlex.quote(str(log))}\n"
            f"device_state={shlex.quote(str(state))}\n"
            "recover_devices\n")
        env = dict(os.environ, PATH=f"{bindir}:/usr/bin:/bin")
        failed = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0, failed.stderr)
        self.assertEqual(state.read_text(), "nvme0 (suspended)\n")
        self.assertFalse((log / "pending.devices").exists())
        marker.unlink()
        devinfo.write_text("#!/bin/sh\nexit 0\n")
        devinfo.chmod(0o755)
        cleared = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True)
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertFalse(state.exists())

    def test_manager_record_retired_during_poll(self):
        self.start_manager("fedora")
        record = self.runtime / "vm-bhyve" / "fedora"

        def retire(path):
            path.unlink()
            raise FileNotFoundError(path)

        with patch.object(vmsleep, "read_state", side_effect=retire):
            self.assertEqual(vmsleep.manager_journals(), {})
        self.assertFalse(record.exists())


if __name__ == "__main__":
    unittest.main()
