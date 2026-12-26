# SPDX-License-Identifier: BSD-2-Clause
"""Exercise launcher, layout and display behavior without touching a real dock."""

from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt, QProcess
from PyQt6.QtGui import QColor, QIcon, QPalette
from PyQt6.QtQml import QJSEngine
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import rfbclient
from vmcenter import ConsoleCanvas, DisplayWorkspace, Guest, QuickLaunch, VMCenter, plasma_fallback
from vmquick import CleanCopy, SystemHealth
from vmworkspace import (WorkspaceStore, applications, clean_command, dock_entry,
                         dock_script, guest_id, valid_id)


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {f"XDG_{part}_HOME": str(self.root / part)
                                     for part in ("CONFIG", "DATA", "STATE")})
        env.start()
        self.addCleanup(env.stop)
        self.store = WorkspaceStore()
        self.a = Guest("profile/dev", "Atlas", "dev", {"console": "managed"},
                       (), (), True, "running", True)
        self.b = Guest("vm/Boreal", "Boreal", None, {"console": "managed"},
                       (), (), True, "running", True)

    def test_stock_palette_fallback_leaves_custom_schemes_alone(self):
        config = self.root / "CONFIG"
        config.mkdir()
        source = Path(__file__).parent
        colors = (source / "appearance/Adamantium.colors").read_text()
        (config / "kdeglobals").write_text(colors + "\n[Icons]\nTheme=Adamantium\n")
        self.addCleanup(QIcon.setThemeName, QIcon.themeName())
        self.addCleanup(self.app.setPalette, self.app.palette())
        QIcon.setThemeName("hicolor")
        palette = self.app.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#efefef"))
        self.app.setPalette(palette)
        plasma_fallback(self.app)
        self.assertEqual(self.app.palette().window().color().name(), "#181b21")
        self.assertEqual(QIcon.themeName(), "Adamantium")
        QIcon.setThemeName("hicolor")
        self.app.setPalette(palette)
        (config / "kdeglobals").write_text("[General]\nColorScheme=Custom\n")
        plasma_fallback(self.app)
        self.assertEqual(self.app.palette().window().color().name(), "#efefef")

    def test_recent_limits_and_recovery(self):
        self.store.update(recent=[])
        self.store.path.write_text("[")
        self.assertFalse(self.store.read()["recent"])
        for i in range(20):
            self.store.remember(used=f"vm/Test{i}")
        self.store.remember(used="vm/Test10")
        history = self.store.read()["recent"]
        self.assertEqual((len(history), history[0], history[1]), (12, "vm/Test10", "vm/Test19"))
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        for key in ("app/../bad", "profile/other", "vm/..", "app/bad%F", "vm/one\ntwo", 42):
            self.assertFalse(valid_id(key))
        self.store.update(layout={"vm/test": ["LCD", 0, 0, 500, 500, "false"],
                                  "vm/bad": ["LCD", -20, 0, 1, 1, False]}, recent=42)
        self.assertFalse(self.store.read()["layout"])
        self.assertFalse(self.store.read()["recent"])

    def test_exported_app_and_quick_search(self):
        apps = self.root / "CONFIG/linuxbox/launchers"
        apps.mkdir(parents=True)
        (apps / "editor.json").write_text(json.dumps(
            {"profile": "native", "title": "Linux Editor", "argv": ["edit", "private name"]}))
        (apps / "bad.json").write_text('{"profile": [], "argv": []}')
        desktop = self.root / "DATA/applications/linuxbox-editor.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.touch()
        item, = applications()
        self.assertEqual(dock_entry(item), desktop.name)
        self.store.update(used=item.key)
        self.assertNotIn("private name", self.store.path.read_text())
        picker = QuickLaunch([self.a], self.store)
        self.addCleanup(picker.close)
        picker.show()
        self.assertEqual(picker.title.text(), "Continue Working")
        self.assertEqual(picker.selected(), item)
        self.assertEqual(picker.open_button.text(), "Open app")
        with patch("vmquick.pin") as pin:
            picker.pin_selected()
            pin.assert_called_once_with(item)
        picker.clear_recent()
        self.assertEqual(picker.selected(), self.a)
        picker.search.setText("editor")
        QTest.keyClick(picker.search, Qt.Key.Key_Return)
        self.assertEqual(picker.choice, item)
        self.assertFalse(self.store.read()["recent"])

    def test_dock_script_and_profile_binding(self):
        name = dock_entry(self.a)
        entry = (self.root / "DATA/applications" / name).read_text()
        self.assertIn("Exec=/usr/local/bin/vmcenter --open profile/dev/Atlas\n", entry)
        self.assertNotIn("--start", entry)
        self.assertNotEqual(name, dock_entry(replace(self.a, vm="Different")))
        with self.assertRaises(ValueError):
            dock_script('bad");print(1)')
        js = QJSEngine()
        js.evaluate("""
            var result = "", writes = 0, value = "applications:old.desktop";
            function print(s) { result = s; }
            function panels() { return [{screen: 0, location: "bottom", widgets: () => [{
                readConfig: () => value, writeConfig: (k,v) => { value = v; writes++; }
            }]}]; }
        """)
        for _ in range(2):
            reply = js.evaluate(dock_script(name))
            self.assertFalse(reply.isError(), reply.toString())
        self.assertEqual(js.evaluate("result").toString(), "pinned")
        self.assertEqual(js.evaluate("writes").toInt(), 1)
        self.assertTrue(js.evaluate("Array.isArray(value)").toBool())
        self.assertEqual(js.evaluate("value").toVariant(),
                         ["applications:old.desktop", f"applications:{name}"])
        js.evaluate("value = null; result = '';")
        js.evaluate(dock_script(name))
        self.assertEqual(js.evaluate("writes").toInt(), 1)
        self.assertEqual(js.evaluate("result").toString(), "")

    def test_clean_copy_first_run_requires_review_before_deploy(self):
        with patch("vmquick.os.access", side_effect=lambda path, mode: path != CleanCopy.converter):
            dialog = CleanCopy()
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.go.text(), "Install cloud tools…")
        with patch.object(QProcess, "startDetached", return_value=(True, 1)) as launch, \
                patch.object(dialog.process, "start") as deploy:
            dialog.start()
            launch.assert_called_once_with("/usr/local/bin/konsole", [
                "--hold", "-e", "/usr/local/bin/sudo", "/usr/sbin/pkg", "install", "qemu-tools"])
            with patch("vmquick.os.access", return_value=True):
                dialog.event(QEvent(QEvent.Type.WindowActivate))
            self.assertEqual(dialog.go.text(), "Create and start")
            deploy.assert_not_called()

    @patch("vmquick.os.access", return_value=True)
    def test_clean_copy_uses_manager_and_public_key(self, access):
        key = self.root / "my key.pub"
        key.write_text("placeholder")
        expected = clean_command("debian-cloud", "fresh", str(key))
        self.assertEqual(expected[3:], ["control", "os", "deploy", "-L", "-k", str(key),
                                        "debian-cloud", "fresh"])
        for bad in ["--destroy", "a;b", "a b", "../test", "a-"]:
            with self.assertRaises(ValueError):
                clean_command("debian-cloud", bad, str(key))
        with self.assertRaises(ValueError):
            clean_command("ubuntu-cloud", "ok", str(key.with_suffix("")))
        with self.assertRaises(ValueError):
            clean_command("local-snapshot", "ok", str(key))
        dialog = CleanCopy()
        self.addCleanup(dialog.close)
        dialog.key.setText(str(key))
        dialog.name.setText("fresh")
        with patch.object(dialog.process, "start") as start:
            dialog.start()
            start.assert_called_once_with(expected[0], expected[1:])
        dialog.finished_deploy(1, QProcess.ExitStatus.NormalExit)
        self.assertEqual(dialog.go.text(), "Try again")
        self.assertTrue(dialog.go.isEnabled())

    def test_layout_reuse_hidden_stopped_and_changed_identity(self):
        guests = [self.a, self.b]
        ws = DisplayWorkspace(lambda: guests, self.store)
        self.addCleanup(lambda: [v.close() for v in list(ws.windows.values())])
        for guest in guests:
            self.assertTrue(ws.display(guest.vm))
        a, b = ws.windows.values()
        a.resize(444, 315)
        a.toggle_fit()
        b.showMinimized()
        self.assertEqual(ws.save(), 1)
        self.assertIn(guest_id(self.a), self.store.read()["layout"])
        b.showNormal()
        self.assertEqual(ws.save(), 2)
        a.close()
        b.close()
        guests[:] = [replace(self.a, profile="new"), replace(self.b, present=False)]
        self.assertFalse(ws.restore())
        self.assertFalse(ws.windows)
        guests[:] = [self.a, replace(self.b, phase="recovering")]
        self.assertTrue(ws.restore())
        self.assertEqual(list(ws.windows), ["Atlas"])
        view = ws.windows["Atlas"]
        self.assertFalse(view.canvas.fit)
        ws.place(view, ["disconnected", 9999, 9999, 8000, 7500, True])
        self.assertTrue(view.screen().availableGeometry().contains(view.geometry()))
        self.assertTrue(ws.restore())
        self.assertIs(ws.windows["Atlas"], view)
        self.store.restore_at_login(True)
        self.assertIn("--restore-login", self.store.autostart.read_text())
        self.store.restore_at_login(False)
        self.assertFalse(self.store.autostart.exists())

    def test_adaptive_work_and_conservative_recovery(self):
        guests = [self.a, self.b]
        ws = DisplayWorkspace(lambda: guests, self.store)
        self.addCleanup(lambda: [v.close() for v in list(ws.windows.values())])
        ws.display("Atlas")
        ws.display("Boreal")
        a, b = ws.windows.values()
        with patch.object(b, "isActiveWindow", return_value=False):
            a.canvas.mark_input()
            self.assertFalse(a.background)
            self.assertTrue(b.background)
            a.set_adaptive(False)
            self.assertFalse(b.background)
            self.assertFalse(self.store.read()["adaptive"])
            a.set_adaptive(True)
            a.canvas.last_input -= 3
            ws.refresh()
            self.assertFalse(b.background)
        self.assertEqual(a.stage.text(), "CONNECTING")
        guests[0] = replace(self.a, phase="recovering")
        ws.refresh()
        self.assertEqual(a.stage.text(), "RECOVERING")
        self.assertTrue(a.retry_button.isHidden())
        self.assertIsNone(a.session)

    def test_metrics_not_starved(self):
        with patch.object(QProcess, "start") as start:
            window = VMCenter(discovery=lambda: [], store=self.store)
            self.addCleanup(window.close)
            start.reset_mock()
            window.canvas.mark_input()
            window.refresh_metrics()
            start.assert_not_called()
            window.last_metrics -= 13
            window.refresh_metrics()
            self.assertEqual(start.call_count, 2)

    def test_health_only_samples_while_visible(self):
        with patch.object(QProcess, "start") as start:
            health = SystemHealth(lambda: [self.a])
            self.addCleanup(health.close)
            health.refresh()
            start.assert_not_called()
            health.show()
            self.assertTrue(health.timer.isActive())
            self.assertEqual(start.call_count, 1)
            health.hide()
            self.assertFalse(health.timer.isActive())
            health.refresh()
            self.assertEqual(start.call_count, 1)
            health.show()
            self.assertEqual(start.call_count, 2)
            health.close()
            self.assertFalse(health.timer.isActive())
            health.metrics.setText("Closed")
            health.host.errorOccurred.emit(QProcess.ProcessError.Crashed)
            self.assertEqual(health.metrics.text(), "Closed")

    def test_delta_frame_then_coalesced_full_frame(self):
        session = rfbclient.ConsoleSession("unused")
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        session.patches = True
        session._resize(8, 4)
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)

        def publish(x, y, pixel):
            data = struct.pack(">BHHHHHi", 0, 1, x, y, 1, 1, rfbclient.RAW) + pixel
            with patch.object(session, "_receive", side_effect=BytesIO(data).read), \
                    patch.object(session, "_request"):
                session._update()

        publish(0, 1, b"\x00\x10\x00\xff")
        first = session.snapshot().frame
        self.assertIsNone(first.rect)
        canvas.show_frame(first)
        publish(3, 2, b"\x00\x00\xff\xff")
        patch_frame = session.snapshot().frame
        self.assertEqual(patch_frame.rect, (3, 2, 1, 1))
        self.assertEqual(len(patch_frame.pixels), 4)
        canvas.show_frame(patch_frame)
        self.assertEqual(canvas.image.pixelColor(3, 2).red(), 255)
        self.assertEqual(canvas.image.pixelColor(0, 1).green(), 16)
        self.assertEqual(first.pixels[(2 * 8 + 3) * 4:][:4], bytes(4))
        publish(0, 3, b"\x00\x00\x11\xff")
        publish(7, 3, b"\x00\x00\x22\xff")
        full = session.snapshot().frame
        self.assertIsNone(full.rect)
        canvas.show_frame(full)
        self.assertEqual(canvas.image.pixelColor(0, 3).red(), 17)
        self.assertEqual(canvas.image.pixelColor(7, 3).red(), 34)
        session.input_only()
        session.resume_display()
        publish(1, 1, bytes(4))
        self.assertIsNone(session.snapshot().frame.rect)
