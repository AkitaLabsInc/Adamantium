# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the Ports application helper without a host package manager."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import portsapps


ROWS = """editor++\t1.2_3,1\teditors/editor\t/usr/local\teditors wayland\tA graphical editor
tool\t1\tdevel/tool\t/usr/local\tdevel\tLibrary
browser\t2\twww/browser\t/usr/local\twww kde\tWeb browser
FreeBSD-kernel\t1\tbase/kernel\t/\tbase\tKernel
base-utils\t1\tbase/utils\t/usr/local\tsysutils\tBase utilities
oss\t1\taudio/oss\t/usr/local\taudio kld\tDriver
acpi_call\t1\tsysutils/acpi_call\t/usr/local\tkld sysutils\tDriver
drm-kmod\t1\tgraphics/drm-kmod\t/usr/local\tgraphics\tDrivers
widget\t1\tx11/widget\t/usr/local\tx11 kde-plasma\tPlasma component
shell\t1\tx11/plasma6-plasma-workspace\t/usr/local\tx11\tShell
outside\t1\tdevel/outside\t/usr\tdevel\tWrong prefix
ambiguous\t1\twww/ambiguous\t/usr/local\twww\tBrowser
ambiguous\t1\tdevel/ambiguous\t/usr/local\tdevel\tLibrary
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

    def test_pkg_dependency_annotation_must_match_checked_transaction(self):
        apps = self.catalog()
        plan = PLAN.replace("1 [FreeBSD-ports]", "1 (required by editor++)")
        self.assertEqual(portsapps.check_plan(plan, "editor++", apps), {"editor++", "tool"})
        for invalid in ("1 (required by other)", "2 (required by editor++)",
                        "1 [other] (required by editor++)", "1 (unexpected)"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                portsapps.check_plan(PLAN.replace("1 [FreeBSD-ports]", invalid), "editor++", apps)

    def test_list_is_offline_and_filters_all_categories(self):
        output = io.StringIO()
        replies = [SimpleNamespace(stdout=ROWS), SimpleNamespace(stdout="browser\n")]
        with patch.object(portsapps.guard, "verify_repository") as verify, \
                patch("subprocess.run", side_effect=replies) as run, \
                redirect_stdout(output):
            portsapps.main(["list"])
        verify.assert_called_once_with()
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
        self.assertEqual(remote.args[0][-1], "%n\t%v\t%o\t%p\t%C%{%Cn%| %}\t%c")
        self.assertEqual(local.args[0][-3:], ["query", "-a", "%n"])

    def test_eva_python_is_resolved_from_the_signed_catalog(self):
        rows = ("python314\t3.14.11\tlang/python314\t/usr/local\tlang python\tPython 3.14\n"
                "py314-sqlite3\t3.14.11_10\tdatabases/py-sqlite3\t/usr/local\tdatabases python\tSQLite module\n"
                "uv\t0.14.0\tdevel/uv\t/usr/local\tdevel\tPython package manager\n")
        with patch.object(portsapps, "pkg", side_effect=[rows, ""]):
            apps = portsapps.catalog()
        self.assertEqual(set(apps), {"python314", "py314-sqlite3", "uv"})
        self.assertTrue(all(not app["installed"] for app in apps.values()))

    def test_missing_catalog_requires_explicit_refresh(self):
        with patch.object(portsapps.guard, "verify_repository"), \
                patch.object(portsapps, "pkg", side_effect=subprocess.CalledProcessError(1, "pkg")) as run:
            with self.assertRaisesRegex(ValueError, "Refresh"):
                portsapps.main(["list"])
            run.assert_called_once()

    def test_changed_repository_stops_before_accessing_catalog(self):
        with patch("os.geteuid", return_value=0), \
                patch("os.uname", return_value=SimpleNamespace(sysname="FreeBSD")), \
                patch.object(portsapps.guard, "verify_repository", side_effect=ValueError("changed")), \
                patch.object(portsapps, "pkg") as run:
            for args in (["list"], ["refresh"], ["install", "tool"]):
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, "changed"):
                    portsapps.main(args)
            run.assert_not_called()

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
                patch.object(portsapps.guard, "verify_repository"), \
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
                     PLAN.replace("[FreeBSD-ports]", "[FreeBSD-base]"),
                     PLAN.replace("2 package(s)", "3 package(s)"), PLAN.replace("installed: 2", "installed: 1"),
                     PLAN.replace("editor++:", "tool:"), PLAN.replace("editor++:", "nvidia-kmod:"),
                     PLAN.replace("New packages to be INSTALLED:", "Installed packages to be UPGRADED:"),
                     PLAN.replace("1.2_3,1", "1.2_3,1 (vulnerable!)"), "unexpected output"):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                portsapps.check_plan(plan, "editor++", apps)

    def test_archive_must_match_one_new_catalog_entry(self):
        apps = self.catalog()
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            (cache / "download.pkg").touch()
            for metadata in ("tool\t2\tdevel/tool", "tool\t1\tother/tool",
                             "browser\t2\twww/browser", "oss\t1\taudio/oss"):
                with self.subTest(metadata=metadata), \
                        patch.object(portsapps, "pkg", return_value=metadata), \
                        self.assertRaisesRegex(ValueError, "Unapproved package"):
                    portsapps.check_files(cache, apps)
            (cache / "second.pkg").touch()
            metadata = "tool\t1\tdevel/tool"
            with patch.object(portsapps, "pkg", side_effect=[metadata, "", metadata]), \
                    self.assertRaisesRegex(ValueError, "Unapproved package"):
                portsapps.check_files(cache, apps)

    def test_archive_must_preserve_existing_files_and_absent_platform_paths(self):
        apps = self.catalog()
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            (cache / "tool.pkg").touch()
            for filename in ("/usr/local/bin/local-tool", "/usr/local/bin/adamantium-discover",
                             "/usr/local/etc/xdg/kdeglobals", "/usr/local/share/adamantium/new",
                             "/usr/local/share/plasma/look-and-feel/org.adamantium.desktop/new",
                             "/usr/local/share/examples/vm-bhyve/new", "/usr/local/../bin/tool",
                             "/opt/tool", "/boot/kernel/kernel"):
                exists = filename == "/usr/local/bin/local-tool"
                with self.subTest(filename=filename), \
                        patch.object(portsapps, "pkg", side_effect=["tool\t1\tdevel/tool", filename]), \
                        patch("os.path.lexists", return_value=exists), \
                        self.assertRaisesRegex(ValueError, "existing or protected file"):
                    portsapps.check_files(cache, apps)
            with patch.object(portsapps, "pkg", side_effect=[
                    "tool\t1\tdevel/tool", "/usr/local/share/redirected/tool"]), \
                    patch("os.path.lexists", return_value=False), \
                    patch.object(Path, "resolve", return_value=Path("/boot")), \
                    self.assertRaisesRegex(ValueError, "Redirected installation directory"):
                portsapps.check_files(cache, apps)

    def run_install(self, final_plan, downloads="editor++ tool", legacy=False):
        # Exercise both pkg prompts over real pipes. -F writes archives
        # plus a name-version symlink. The install must reuse the same cache.
        fake = r"""
from pathlib import Path
import signal
import sys
signal.alarm(10)
initial, final, downloads, *args = sys.argv[1:]
assert args[0] == '-o' and args[1].startswith('PKG_CACHEDIR=') and args[2] == 'install'
cache = Path(args[1].split('=', 1)[1])
archives = [cache / (name + '.pkg') for name in downloads.split()]
fetch = args[3] == '-F'
assert args[4 if fetch else 3:] == ['-U', '-C', '--no-remove', '-r', 'FreeBSD-ports', '--', 'editor++']
if fetch:
    assert not any(cache.iterdir())
    print(initial + '\nProceed with this download? [y/N]: ', end='', flush=True)
else:
    assert all(archive.is_file() for archive in archives)
    print(final + '\nProceed with this action? [y/N]: ', end='', flush=True)
assert sys.stdin.readline() == 'y\n'
assert sys.stdin.readline() == ''
if fetch:
    for archive in archives:
        archive.touch()
    (cache / 'editor++-1.2_3,1.pkg').symlink_to('editor++.pkg')
print('Approved download' if fetch else 'Approved install')
"""
        apps = self.catalog()

        def query(*args):
            if args == ("query", "-a", "%n"):
                return "editor++\ntool\n"
            self.assertEqual(args[:2], ("query", "-F"))
            archive = Path(args[2])
            self.assertTrue(archive.is_file())
            name = archive.stem
            if args[3] == "%n\t%v\t%o":
                return f"{name}\t{apps[name]['version']}\t{apps[name]['origin']}\n"
            self.assertEqual(args[3], "%Fp")
            return f"/usr/local/bin/test-portsapps-{name}\n"

        if legacy:
            fake = fake.replace("Proceed with this download?", "Proceed with this action?")
        command = (sys.executable, "-I", "-c", fake, PLAN, final_plan, downloads)
        with patch.object(portsapps, "PKG", command), \
                patch.object(portsapps, "pkg", side_effect=query), \
                redirect_stdout(io.StringIO()) as output:
            portsapps.install("editor++", apps)
        return output.getvalue()

    def test_only_confirm_each_verified_plan_once(self):
        output = self.run_install(PLAN)
        self.assertIn("Approved download", output)
        self.assertIn("Approved install", output)
        self.assertIn("Installed editor++.", output)

    def test_same_prompt_for_fetch_and_install(self):
        self.assertIn("Installed editor++.", self.run_install(PLAN, legacy=True))

    def test_final_solver_cannot_drop_a_planned_dependency(self):
        smaller = PLAN.replace("\ttool: 1 [FreeBSD-ports]\n", "").replace(
            "2 package(s)", "1 package(s)").replace("installed: 2", "installed: 1")
        self.assertEqual(portsapps.check_plan(smaller, "editor++", self.catalog()), {"editor++"})
        with self.assertRaisesRegex(ValueError, "plan changed after download"):
            self.run_install(smaller)
        # The final plan now matches the cache, but both differ from the
        # approved fetch. Reject this even if the smaller plan is valid.
        with self.assertRaisesRegex(ValueError, "downloaded packages differ"):
            self.run_install(smaller, downloads="editor++")


if __name__ == "__main__":
    unittest.main()
