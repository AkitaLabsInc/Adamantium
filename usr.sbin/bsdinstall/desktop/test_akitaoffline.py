# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the optional media path without touching host applications."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import akitaoffline as kit
import akitalabs


def load(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


admin = load("akita_admin", HERE / "desktop-admin.py")
media = load("akita_media", HERE.parents[2] / "release/tools/stage-akita-apps.py")


class OfflineManuals(unittest.TestCase):
    def test_every_bundled_app_has_both_guides(self):
        self.assertEqual(set(kit.REQUIRED), set(akitalabs.APP_ORDER))
        index = (HERE / "manuals/README.md").read_text()
        for app in kit.REQUIRED:
            for section in ("setup", "user"):
                with self.subTest(app=app, section=section):
                    self.assertIn(f"]({app}-{section}.md)", index)
                    guide = akitalabs.read_manual(app, section)
                    self.assertTrue(guide.startswith("# " + akitalabs.APP_NAMES[app]))
                    self.assertIn("## ", guide)

    def test_invalid_or_missing_guide(self):
        for app, section in (("../wais", "user"), ("t150", "../README")):
            with self.assertRaises(ValueError):
                akitalabs.read_manual(app, section)
        with tempfile.TemporaryDirectory() as tmp, patch.object(akitalabs, "MANUALS", Path(tmp)):
            for content in (None, b"", b"\xff"):
                if content is not None:
                    (Path(tmp) / "wais-user.md").write_bytes(content)
                with self.assertRaisesRegex(ValueError, "WAIS Catalog.*unavailable"):
                    akitalabs.read_manual("wais", "user")

    def test_manual_buttons_and_search_without_admin(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        import hostsettings as gui
        self.qt_application = QApplication.instance() or QApplication([])
        window = gui.Workstation("akita", initial_refresh=False)
        window.timer.stop()
        self.addCleanup(window.close)
        window.show()
        opened = []
        with patch.object(gui.AppManuals, "exec", lambda dialog: opened.append(dialog)), \
             patch.object(window, "privileged") as privileged:
            for installed in (False, True):
                rows = {key: {"installed": installed} for key in kit.REQUIRED}
                window.update_akita_inventory({"version": 1, "apps": rows})
                window.update_akita_controls(admin=False)
                for key, title in akitalabs.APP_NAMES.items():
                    button = window.destinations[title + " manuals"][1]
                    self.assertTrue(button.isVisible() and button.isEnabled())
                    button.click()
                    reader = opened.pop()
                    self.assertEqual(reader.choice.currentData(), key)
                    self.assertEqual(reader.tabs.currentIndex(), int(installed))
                    self.assertIn(title, reader.tabs.currentWidget().toPlainText())
            with patch.object(gui.QDialog, "exec", lambda dialog: opened.append(dialog)):
                window.show_help()
            buttons = opened.pop().findChild(gui.QDialogButtonBox).buttons()
            next(b for b in buttons if b.text() == "App manuals…").click()
            reader = opened.pop()
            privileged.assert_not_called()
        reader.choice.setCurrentIndex(reader.choice.findData("t150"))
        reader.tabs.setCurrentIndex(1)
        reader.search.setText("Autocenter strength")
        for _ in range(2):
            reader.search.returnPressed.emit()
            self.assertEqual(reader.tabs.currentWidget().textCursor().selectedText(), reader.search.text())
        reader.search.setText("no such phrase")
        reader.search.returnPressed.emit()
        self.assertIn("No matches", reader.message.text())
        reader.tabs.setCurrentIndex(0)
        self.assertFalse(reader.message.text())
        self.assertIn("Verify detection", reader.tabs.currentWidget().toPlainText())


class OfflineApps(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        payload = self.root / "payload"
        for key, required in kit.REQUIRED.items():
            folder = payload / key
            folder.mkdir(parents=True)
            for name in required | {"LICENSE"}:
                (folder / name).write_text(key)
            for prefix in kit.WHEELS.get(key, ()):
                with zipfile.ZipFile(folder / (prefix + "1.whl"), "w") as wheel:
                    wheel.writestr("METADATA", key)
        (payload / "decepticon/AreiosDecepticon").write_text(
            "Akita Decepticon by Akita Labs Inc. · info@akitalabs.ca")
        (self.root / "usr").mkdir()
        (self.root / "METALOG").touch()
        media.stage(payload, self.root)
        self.cache = self.root / "usr/freebsd-akita"

    def test_controls_without_connected_wheel(self):
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        import hostsettings
        app = QApplication.instance() or QApplication([])
        self.qt_application = app  # Keep Qt alive through cleanup of the window.
        window = hostsettings.Workstation("akita", initial_refresh=False)
        window.timer.stop()
        self.addCleanup(window.close)
        window.show()
        for installed in (False, True):
            rows = {key: {"installed": installed, "available": True, "uninstallable": installed,
                          "uninstall_admin": True} for key in kit.REQUIRED}
            window.update_akita_inventory({"version": 1, "apps": rows, "t150": {"units": []}})
            window.update_akita_controls(admin=True)
            app.processEvents()
            controls = (window.akita_uninstall_controls if installed else window.akita_install_controls)
            for key in kit.REQUIRED:
                with self.subTest(app=key, installed=installed), \
                        patch.object(window, "admin_ready", return_value=True), \
                        patch.object(window, "privileged") as run:
                    button = controls[key]
                    self.assertTrue(button.isVisible() and button.isEnabled())
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                        button.click()
                    run.assert_not_called()
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                        button.click()
                    run.assert_called_once_with("akita", "uninstall" if installed else "install", key)
            self.assertFalse(window.akita_t150_unit.isVisible())

    def test_private_catalog_is_not_required_for_desktop_inventory(self):
        with patch.object(akitalabs, "_discover_wais", return_value=None), \
                patch("os.stat", side_effect=PermissionError("private catalog")):
            self.assertFalse(akitalabs.wais_status()["installed"])
        self.assertIn("HideShells=/usr/sbin/nologin", (HERE / "sddm.conf").read_text())

    def test_staging_is_data_only(self):
        self.assertEqual(kit.verify(self.cache).keys(), kit.REQUIRED.keys())
        self.assertEqual((self.cache / "wais/install.py").stat().st_mode & 0o777, 0o444)
        self.assertIn("mode=444 gid=0 uid=0 type=file", (self.root / "METALOG").read_text())
        self.assertNotIn("usr/local", (self.root / "METALOG").read_text())

    def test_current_app_contacts_in_release_inputs(self):
        payload = self.root / "payload"
        kit.verify_publisher(payload)
        for file in ("ospreyvr/ospreyvr", "ospreyvr/ospreyvr-app.py", "t150/LICENSE"):
            path = payload / file
            original = path.read_bytes()
            path.write_bytes(b"info@AkitaEngineering.com")
            with self.assertRaisesRegex(ValueError, "Outdated Akita Labs contact"):
                kit.verify_publisher(payload)
            path.write_bytes(original)
        reader = payload / "decepticon/AreiosDecepticon"
        original = reader.read_bytes()
        reader.write_bytes(b"Old reader")
        with self.assertRaisesRegex(ValueError, "Rebuild the Akita Decepticon reader"):
            kit.verify_publisher(payload)
        reader.write_bytes(original)
        with zipfile.ZipFile(next((payload / "supermodem").glob("akita_*.whl")), "a") as wheel:
            wheel.writestr("app/index.html", "https://www.akitaengineering.com")
        with self.assertRaisesRegex(ValueError, "index.html"):
            kit.verify_publisher(payload)

    def test_modified_missing_and_extra_files(self):
        file = self.cache / "wais/install.py"
        file.chmod(0o644)
        file.write_text("tampered")
        with self.assertRaises(ValueError):
            kit.verify(self.cache)
        file.unlink()
        with self.assertRaises(ValueError):
            kit.verify(self.cache, "wais")
        (self.cache / "supermodem/unlisted.whl").touch()
        with self.assertRaises(ValueError):
            kit.verify(self.cache, "supermodem")
        kit.verify(self.cache, "ospreyvr")

    def test_symlink_rejected_even_with_same_content(self):
        path = self.cache / "decepticon/AreiosDecepticon"
        path.unlink()
        path.symlink_to("LICENSE")
        with self.assertRaises(ValueError):
            kit.verify(self.cache)

    def test_manifest_paths_and_abi(self):
        source = self.cache / "manifest.json"
        source.chmod(0o644)
        doc = json.loads(source.read_text())
        for bad in (dict(doc, abi="FreeBSD:14:amd64"), dict(doc, kernel=1),
                    dict(doc, apps={}), []):
            source.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                kit.verify(self.cache)
        doc["apps"]["wais"]["../untrusted"] = "0" * 64
        source.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            kit.verify(self.cache)

    def test_only_fixed_administrator_actions(self):
        for app in kit.REQUIRED:
            args = ["akita", "install", app]
            self.assertEqual(admin.operation(args), args)
        for args in (["install", "../custom"], ["install", "t150", "/tmp/pkg"],
                     ["install"], ["wais-web", "enable"], ["wais-web", "start", "other"]):
            with self.assertRaises(ValueError):
                admin.operation(["akita", *args])

    def test_failure_rolls_back_only_new_files(self):
        path = self.root / "target"
        receipt = self.root / "receipts"
        def fail(app):
            path.write_text("partial")
            raise ValueError("interrupted")
        with patch.object(kit, "TARGETS", {"decepticon": (path,)}), \
                patch.object(kit, "RECEIPTS", receipt), patch.object(kit, "CACHE", self.cache), \
                patch.object(kit, "protected"), patch.object(kit.os, "geteuid", return_value=0), \
                patch.object(kit.os, "umask"), patch.object(kit.sys, "platform", "freebsd16"), \
                patch.object(kit.sys, "version_info", (3, 12)), patch.object(kit.os, "uname") as uname, \
                patch.object(kit, "deploy", side_effect=fail) as deploy:
            uname.return_value.machine = "amd64"
            uname.return_value.release = "16.0-CURRENT"
            with self.assertRaisesRegex(ValueError, "interrupted"):
                kit.change("decepticon", True)
            self.assertFalse(path.exists())
            self.assertFalse(kit.managed("decepticon"))
            path.write_text("already here")
            with self.assertRaisesRegex(ValueError, "occupied"):
                kit.change("decepticon", True)
            self.assertEqual(path.read_text(), "already here")
            deploy.assert_called_once_with("decepticon")


if __name__ == "__main__":
    unittest.main()
