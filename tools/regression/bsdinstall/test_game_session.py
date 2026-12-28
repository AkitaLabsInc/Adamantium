# SPDX-License-Identifier: BSD-2-Clause
"""Check guest launcher argument handling and the host cache-warming guard."""

from argparse import Namespace
import fcntl
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


EXAMPLES = Path(__file__).resolve().parents[3] / "share/examples/bhyve"
spec = importlib.util.spec_from_file_location("vmcache", EXAMPLES / "vmcache.py")
vmcache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vmcache)


@unittest.skipIf(os.geteuid() == 0, "game commands require an ordinary user")
class GuestGameTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.launcher = EXAMPLES / "cachyos-game.sh"
        self.env = dict(os.environ, HOME=str(self.root), PATH=f"{self.root}:{os.defpath}",
                        XDG_STATE_HOME=str(self.root / "state"))
        for key in ("PROTONPATH", "WINEPREFIX", "XDG_DATA_HOME"):
            self.env.pop(key, None)

    def tool(self, name, text):
        path = self.root / name
        path.write_text("#!/bin/sh\n" + text + "\n")
        path.chmod(0o755)

    def launch(self, *options):
        return subprocess.run(["/bin/sh", self.launcher, *options],
                              env=self.env, capture_output=True, text=True)

    def test_gpu_check_distinguishes_software_and_virtual_devices(self):
        self.tool("vulkaninfo", 'test "$1" = --summary || exit 2\nprintf "%s\\n" "$SUMMARY"')
        self.tool("pacman", "exit 1")
        cpu = "GPU0:\n    deviceType = PHYSICAL_DEVICE_TYPE_CPU\n    deviceName = llvmpipe"
        virtual_cpu = ("GPU0:\n deviceType = PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU\n"
                       " driverID = DRIVER_ID_GOOGLE_SWIFTSHADER")
        for summary, message, expected in (
                (cpu, "CPU software rendering", 1),
                (virtual_cpu, "CPU software rendering", 1),
                (virtual_cpu + "\nGPU1:\n deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU", "discrete GPU", 0),
                ("GPU0:\n    deviceName = NVIDIA", "No Vulkan GPU", 1),
                (cpu + "\nGPU1:\n deviceType = VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU", "virtual GPU", 0),
                (cpu + "\nGPU1:\n deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU", "discrete GPU", 0),
                ("GPU0:\n deviceType=PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU", "integrated", 0)):
            with self.subTest(summary=summary):
                self.env["SUMMARY"] = summary
                result = self.launch("check", "--require-gpu")
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(message, result.stdout)
                if expected:
                    self.assertIn("matching guest driver", result.stdout)
                self.assertIn("lib32-vulkan-icd-loader unavailable", result.stdout)
        self.env["SUMMARY"] = cpu
        self.assertEqual(self.launch("check").returncode, 0)
        self.tool("vulkaninfo", 'echo "deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"; exit 17')
        self.assertEqual(self.launch("check", "--require-gpu").returncode, 17)

    def test_umu_runner_check_matches_launch_without_starting_a_game(self):
        self.tool("vulkaninfo", "echo 'deviceType = PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU'")
        self.tool("pacman", "exit 1")
        self.tool("umu-run", 'touch "$HOME/started"')
        runner = self.root / "Selected Proton"
        runner.mkdir()
        selected = ("check", "--require-gpu", "--require-proton", "--proton", str(runner))
        binary = runner / "proton"
        binary.mkdir()
        self.assertNotEqual(self.launch(*selected).returncode, 0)
        self.assertNotEqual(self.launch("--umu", "umu-1", "--proton", str(runner),
                                        "--", "Game.exe").returncode, 0)
        binary.rmdir()
        binary.touch(mode=0o600)
        self.assertNotEqual(self.launch(*selected).returncode, 0)
        binary.chmod(0o700)
        result = self.launch(*selected)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Bundled Wine unavailable", result.stdout)
        wine = runner / "files/bin/wine"
        wine.parent.mkdir(parents=True)
        wine.touch(mode=0o700)
        result = self.launch(*selected)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Proton runner found at {runner}", result.stdout)
        self.assertIn(f"Proton includes {wine}", result.stdout)
        self.env["PROTONPATH"] = str(runner)
        self.assertEqual(self.launch("check", "--require-proton").returncode, 0)
        self.assertNotEqual(self.launch("check", "--proton", "relative").returncode, 0)
        self.assertFalse((self.root / "started").exists())
        self.assertFalse((self.root / ".local").exists())

    def test_steam_checks_both_loader_classes_without_running_the_client(self):
        # Use private fixture paths and intercept the ELF loader calls.
        # Never inspect the build machine's Steam installation.
        self.env["PATH"] = str(self.root)
        for tool in ("awk", "od", "tr"):
            (self.root / tool).symlink_to(shutil.which(tool))
        self.tool("steam", 'echo started >"$HOME/client-started"; exit 1')
        self.tool("pacman", 'shift; for pkg do echo "$pkg 1"; done')
        self.tool("vulkaninfo", "echo 'deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'")
        self.tool("timeout", """\
            shift 3
            if [ "$2" = --list ]; then
                case "$1:$3" in
                "$HOME/ld32:$HOME/lib32") echo "${LIB32_DEPS:-libc.so.6 => /usr/lib32/libc.so.6}" ;;
                "$HOME/ld64:$HOME/lib64") echo "libc.so.6 => /usr/lib/libc.so.6" ;;
                *) exit 1 ;;
                esac
            else
                exec "$@"
            fi
        """)
        source = self.launcher.read_text()
        for name, path in (("ld32", "/lib/ld-linux.so.2"), ("ld64", "/lib64/ld-linux-x86-64.so.2"),
                           ("lib32", "/usr/lib32/libvulkan.so.1"), ("lib64", "/usr/lib/libvulkan.so.1")):
            file = self.root / name
            file.write_bytes(b"\x7fELF" + (b"\x01" if name.endswith("32") else b"\x02") + b"\x01")
            file.chmod(0o755)
            source = source.replace(path, '"$HOME/' + name + '"')
        self.launcher = self.root / "game"
        self.launcher.write_text(source)
        check = ("check", "--require-steam", "--require-gpu")
        result = self.launch(*check)
        self.assertEqual(result.returncode, 0, result.stderr)
        for bits in (32, 64):
            self.assertIn(f"{bits}-bit Vulkan loader dependencies resolved", result.stdout)
        self.assertIn("still need separate tests", result.stdout)
        self.assertFalse((self.root / "client-started").exists())
        self.env["LIB32_DEPS"] = "libc.so.6 => not found"
        result = self.launch(*check)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("32-bit loader check failed", result.stdout)
        del self.env["LIB32_DEPS"]
        (self.root / "lib32").write_bytes((self.root / "lib64").read_bytes())
        (self.root / "ld64").unlink()
        (self.root / "steam").unlink()
        result = self.launch(*check)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected a 32-bit ELF", result.stdout)
        self.assertIn("Expected a 64-bit ELF", result.stdout)
        self.assertIn("Steam launcher unavailable", result.stdout)

    def test_wine_version_is_explicit_and_independent_of_proton(self):
        self.tool("vulkaninfo", "echo 'deviceType = PHYSICAL_DEVICE_TYPE_CPU'")
        self.tool("pacman", "exit 1")
        self.tool("wine", 'test "$#" = 1 && test "$1" = --version || exit 1; echo wine-11.23')
        self.env["PROTONPATH"] = str(self.root / "missing")
        result = self.launch("check", "--require-wine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Standalone Wine reports wine-11.23", result.stdout)
        self.tool("wine", "exit 124")
        result = self.launch("check", "--require-wine")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Standalone Wine did not report a version", result.stdout)
        self.assertEqual(self.launch("check").returncode, 0)

    def test_guest_check_keeps_partial_inventory_and_bounds_probes(self):
        self.tool("timeout", """\
            printf '%s\\n' "$*" >>"$HOME/probes"
            shift 3
            exec "$@"
        """)
        self.tool("pacman", "echo 'steam 1'; exit 1")
        self.tool("vulkaninfo", "exit 124")
        result = self.launch("check")
        self.assertEqual(result.returncode, 124)
        self.assertIn("Vulkan driver check timed out", result.stderr)
        self.assertIn("steam 1\n", result.stdout)
        self.assertNotIn("steam unavailable", result.stdout)
        self.assertIn("lib32-vulkan-icd-loader unavailable", result.stdout)
        self.assertEqual((self.root / "probes").read_text().splitlines(), [
            "-k 2 5 pacman -Q steam proton-cachyos-slr vulkan-icd-loader lib32-vulkan-icd-loader",
            "-k 2 20 vulkaninfo --summary"])
        self.tool("pacman", "exit 124")
        self.tool("vulkaninfo", "echo 'deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'")
        result = self.launch("check", "--require-gpu")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Package lookup timed out", result.stdout)
        self.assertIn("steam unknown", result.stdout)

    def test_gamescope_logging_preserves_game_arguments(self):
        self.tool("game-performance", 'echo performance; exec "$@"')
        self.tool("mangoapp", "exit 1")  # Gamescope starts this itself.
        self.tool("gamescope", """\
            while [ "$1" != -- ]; do printf '%s\n' "$1"; shift; done
            shift
            cat "$MANGOHUD_CONFIGFILE"
            exec "$@"
        """)
        result = self.launch("--performance", "--render-height", "1080", "--output-height",
                             "2160", "--fps", "120", "--benchmark", "60", "--",
                             "/bin/printf", "%s\n", "two words")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("performance\n--mangoapp\n-r\n120\n"
                                                 "-h\n1080\n-H\n2160\n"))
        self.assertIn("log_interval=0\nlog_duration=60\n", result.stdout)
        self.assertTrue(result.stdout.endswith("two words\n"))
        self.assertEqual(len(list((self.root / "state").rglob("MangoHud.conf"))), 1)

    def test_umu_prefers_selected_runner_and_uses_a_private_prefix(self):
        runner = self.root / "custom Proton"
        runner.mkdir()
        (runner / "proton").touch(mode=0o755)
        self.tool("umu-run", """\
            printf '%s\n' "$GAMEID" "$WINEPREFIX" "$PROTONPATH"
            printf '<%s>\n' "$@"
        """)
        result = self.launch("--umu", "umu-42", "--proton", str(runner), "--", "Demo Game.exe")
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = self.root / ".local/share/adamantium/games/umu-42/prefix"
        self.assertEqual(result.stdout.splitlines(),
                         ["umu-42", str(prefix), str(runner), "<Demo Game.exe>"])
        self.assertEqual(prefix.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(self.launch("--umu", "../escape", "--", "game.exe").returncode, 0)

    def test_direct_launch_keeps_existing_runner_and_validates_options(self):
        result = self.launch("--", "/bin/printf", "%s", "game started")
        self.assertEqual((result.returncode, result.stdout), (0, "game started"))
        self.assertNotEqual(self.launch("--fps", "0", "--", "/bin/true").returncode, 0)
        self.assertNotEqual(self.launch("--proton", str(self.root), "--", "/bin/true").returncode, 0)

    def test_unlisted_titles_get_distinct_prefixes(self):
        runner = self.root / "proton"
        runner.mkdir()
        (runner / "proton").touch(mode=0o755)
        self.tool("umu-run", 'printf "%s\n" "$WINEPREFIX"')
        options = ("--umu", "umu-0", "--proton", str(runner), "--")
        first = self.launch(*options, str(self.root / "Game A.exe"))
        second = self.launch(*options, str(self.root / "Game B.exe"))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertNotEqual(first.stdout, second.stdout)
        self.assertEqual(self.launch(*options, str(self.root / "Game A.exe")).stdout, first.stdout)
        self.env["WINEPREFIX"] = str(self.root / "existing-prefix")
        self.assertEqual(self.launch(*options, str(self.root / "Game B.exe")).stdout,
                         self.env["WINEPREFIX"] + "\n")


class CacheGuardTest(unittest.TestCase):
    def test_status_keeps_private_profile_checks_for_root(self):
        arc = {"size": 2 << 20, "c_max": 8 << 20, "hits": 7, "misses": 3}
        for uid in (1001, 0):
            with (self.subTest(uid=uid), patch.object(vmcache.sys, "argv", ["vmcache", "status"]),
                  patch.object(vmcache.os, "geteuid", return_value=uid),
                  patch.object(vmcache, "memory_status", return_value=(4 << 20, arc)),
                  patch.object(vmcache, "latency_sensitive_vm", return_value="game") as profiles,
                  patch.object(vmcache, "gaming_workspace") as workspace,
                  patch.object(vmcache.sys, "stdout", new_callable=io.StringIO) as output):
                self.assertEqual(vmcache.main(), 0)
                self.assertIn("ARC hits: 7  misses: 3", output.getvalue())
                self.assertEqual(profiles.called, uid == 0)
                self.assertEqual("deferred while game" in output.getvalue(), uid == 0)
                workspace.assert_not_called()

    def test_manager_confirms_active_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "profile.active"
            with (patch.object(vmcache, "MANAGER_PROFILE", marker),
                  patch.object(vmcache.subprocess, "run") as status):
                self.assertIsNone(vmcache.gaming_workspace())
                status.assert_not_called()
                marker.write_text("gaming\n")
                status.return_value.stdout = "PROFILE\tSTATE\ngaming\tDegraded\n"
                self.assertIsNone(vmcache.gaming_workspace())
                status.return_value.stdout = "PROFILE\tSTATE\ngaming\tActive\n"
                self.assertEqual(vmcache.gaming_workspace(), "the Gaming workspace")
                self.assertEqual(status.call_args.args[0],
                                 [vmcache.MANAGER, "profile", "status", "-T"])

    def test_only_locked_profiles_defer_warming(self):
        with tempfile.TemporaryDirectory() as directory:
            profiles = Path(directory)
            guest = profiles / "game"
            active = guest / "active"
            active.mkdir(parents=True)
            marker = active / "latency-sensitive"
            config = profiles / "other-vm.conf"
            config.write_text("memory.size=2G\n")
            args = Namespace(config=config)
            with patch.object(vmcache, "PROFILE_GUESTS", profiles), (guest / "lock").open("wb") as lock:
                marker.touch()
                self.assertIsNone(vmcache.latency_sensitive_vm())
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(vmcache.latency_sensitive_vm(), "game")
                with patch.object(vmcache, "memory_status") as stats:
                    vmcache.warm(args)
                    stats.assert_not_called()
                marker.unlink()
                self.assertIsNone(vmcache.latency_sensitive_vm())
                marker.touch()
                fcntl.flock(lock, fcntl.LOCK_UN)
                self.assertIsNone(vmcache.latency_sensitive_vm())

    def test_warm_in_progress_yields_at_next_check(self):
        with tempfile.TemporaryDirectory() as directory:
            disk = Path(directory) / "disk"
            hints = Path(directory) / "hints"
            budget = 128 * vmcache.CHUNK
            with disk.open("wb") as backing:
                backing.truncate(budget)
            hints.touch()
            for guest, workspace, expected in (("game", None, "game"),
                                                (None, (1, 1), "the Gaming workspace")):
                with (self.subTest(profile=expected),
                      patch.object(vmcache, "disk_geometry", return_value=(budget, 512)),
                      patch.object(vmcache, "read_profile", return_value=range(0, budget, vmcache.CHUNK)),
                      patch.object(vmcache, "latency_sensitive_vm", side_effect=[None, guest]),
                      patch.object(vmcache, "gaming_workspace_marker", side_effect=[None, workspace]),
                      patch.object(vmcache, "memory_status", return_value=(budget, {})),
                      patch.object(vmcache.os, "pread", return_value=bytes(vmcache.CHUNK)) as read):
                    warmed, active = vmcache.warm_disk(disk, hints, budget, 0, 1 << 40,
                                                       initial_workspace=None)
                    self.assertEqual((warmed, active), (64 * vmcache.CHUNK, expected))
                    self.assertEqual(read.call_count, 64)
