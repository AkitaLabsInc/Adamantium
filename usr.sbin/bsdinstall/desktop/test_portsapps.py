# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the Ports application helper without a host package manager."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import portsapps


ROWS = """editor++\t1.2_3,1\teditors/editor\teditors\tA graphical editor
editor++\t1.2_3,1\teditors/editor\twayland\tA graphical editor
tool\t1\tdevel/tool\tdevel\tLibrary
browser\t2\twww/browser\twww\tWeb browser
FreeBSD-kernel\t1\tbase/kernel\tbase\tKernel
base-utils\t1\tbase/utils\tsysutils\tBase utilities
oss\t1\taudio/oss\taudio\tDriver
oss\t1\taudio/oss\tkld\tDriver
acpi_call\t1\tsysutils/acpi_call\tkld\tDriver
acpi_call\t1\tsysutils/acpi_call\tsysutils\tDriver
drm-kmod\t1\tgraphics/drm-kmod\tgraphics\tDrivers
"""
PLAN = """The following 2 package(s) will be affected (of 7 checked):

New packages to be INSTALLED:
\teditor++: 1.2_3,1
\ttool: 1 [FreeBSD-ports]

Number of packages to be installed: 2

1 MiB to be downloaded.
"""


class PortsApps(unittest.TestCase):
    def catalog(self):
        with patch.object(portsapps, "pkg", side_effect=[ROWS, "browser\n"]):
            return portsapps.catalog()

    def test_list_is_offline_and_filters_all_categories(self):
        output = io.StringIO()
        with patch("subprocess.run", side_effect=[SimpleNamespace(stdout=ROWS),
                                                SimpleNamespace(stdout="browser\n")]) as run, \
                redirect_stdout(output):
            portsapps.main(["list"])
        self.assertEqual(json.loads(output.getvalue()), [
            dict(name="editor++", version="1.2_3,1", origin="editors/editor",
                 comment="A graphical editor", installed=False),
            dict(name="tool", version="1", origin="devel/tool", comment="Library", installed=False),
            dict(name="browser", version="2", origin="www/browser", comment="Web browser",
                 installed=True)])
        remote, local = run.call_args_list
        self.assertEqual(remote.args[0][:3], ["/usr/local/sbin/pkg-static", "-R",
                                              "/usr/local/etc/adamantium/ports"])
        self.assertEqual(remote.args[0][-6:-1], ["rquery", "-U", "-r", "FreeBSD-ports", "-a"])
        self.assertIn("%C", remote.args[0][-1])
        self.assertEqual(local.args[0][-3:], ["query", "-a", "%n"])

    def test_missing_catalog_requires_explicit_refresh(self):
        with patch.object(portsapps, "pkg", side_effect=subprocess.CalledProcessError(1, "pkg")) as run:
            with self.assertRaisesRegex(ValueError, "Refresh"):
                portsapps.main(["list"])
            run.assert_called_once()

    def test_authorization_and_arguments(self):
        with patch.object(portsapps, "pkg") as run:
            for args in ([], ["update"], ["refresh", "-f"], ["install", "app", "other"],
                         ["install", "FreeBSD-runtime"], ["install", "nvidia-kmod"],
                         ["install", "/tmp/foo.pkg"], ["install", "foo\n"], ["install", "*"],
                         ["install", "-y"], ["install", "x;reboot"], ["install", "https://x"]):
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, "Usage"):
                    portsapps.main(args)
            for uid, system in ((1001, "FreeBSD"), (0, "Linux")):
                with patch("os.geteuid", return_value=uid), \
                        patch("os.uname", return_value=SimpleNamespace(sysname=system)):
                    for args in (["refresh"], ["install", "tool"]):
                        with self.assertRaisesRegex(ValueError, "Authorize"):
                            portsapps.main(args)
            run.assert_not_called()

    def test_refresh_limits_repo_and_environment(self):
        with patch("os.geteuid", return_value=0), \
                patch("os.uname", return_value=SimpleNamespace(sysname="FreeBSD")), \
                patch.dict(os.environ, {"ASSUME_ALWAYS_YES": "yes", "REPOS_DIR": "/tmp"}), \
                patch("subprocess.run", return_value=SimpleNamespace(stdout="ok")) as run, \
                redirect_stdout(io.StringIO()):
            portsapps.main(["refresh"])
        self.assertEqual(run.call_args.args[0][-3:], ["update", "-r", "FreeBSD-ports"])
        self.assertNotIn("REPOS_DIR", run.call_args.kwargs["env"])
        self.assertNotIn("ASSUME_ALWAYS_YES", run.call_args.kwargs["env"])

    def test_preview_is_read_only(self):
        with patch("os.geteuid", return_value=0), \
                patch("os.uname", return_value=SimpleNamespace(sysname="FreeBSD")), \
                patch("os.execve") as run:
            portsapps.main(["preview"])
            self.assertEqual(run.call_args.args[1], ["/usr/local/sbin/desktopctl", "updates"])
            with self.assertRaises(ValueError):
                portsapps.main(["preview", "upgrade"])
            run.assert_called_once()

    def test_only_new_exact_candidates_can_be_installed(self):
        apps = self.catalog()
        with patch("subprocess.Popen") as start:
            for name in ("browser", "EDITOR++", "oss", "acpi_call", "missing", "FreeBSD-kernel"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    portsapps.install(name, apps)
            start.assert_not_called()

    def test_reject_changed_plans(self):
        apps = self.catalog()
        for plan in (PLAN.replace("tool:", "oss:"), PLAN.replace("tool:", "FreeBSD-kernel:"),
                     PLAN.replace("tool:", "browser:"), PLAN.replace("1.2_3,1", "1.2_4,1"),
                     PLAN.replace("2 package(s)", "3 package(s)"), PLAN.replace("installed: 2", "installed: 1"),
                     PLAN.replace("editor++:", "tool:"), PLAN.replace("editor++:", "nvidia-kmod:"),
                     PLAN.replace("New packages to be INSTALLED:", "Installed packages to be UPGRADED:"),
                     PLAN.replace("1.2_3,1", "1.2_3,1 (vulnerable!)"), "unexpected output"):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                portsapps.check_plan(plan, "editor++", apps)

    def test_only_confirm_the_verified_plan_once(self):
        # Drive real stdin and stdout pipes, including a solver retry.
        fake = f"""
import sys
assert sys.argv[1:] == ['install', '-U', '-C', '--no-remove', '-r', 'FreeBSD-ports', '--', 'editor++']
sys.stdout.buffer.write({PLAN.encode()!r} + {portsapps.PROMPT!r})
sys.stdout.flush()
assert sys.stdin.readline() == 'y\\n'
assert sys.stdin.readline() == ''
print('Installed editor++.')
"""
        apps = self.catalog()
        with patch.object(portsapps, "PKG", (sys.executable, "-I", "-c", fake)), \
                patch.object(portsapps, "pkg", return_value="editor++\n"), \
                redirect_stdout(io.StringIO()) as output:
            portsapps.install("editor++", apps)
        self.assertIn("Installed editor++.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
