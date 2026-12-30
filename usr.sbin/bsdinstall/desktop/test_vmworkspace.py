# SPDX-License-Identifier: BSD-2-Clause
"""Exercise launcher, layout and display behavior without touching a real dock."""

from dataclasses import replace
import fcntl
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QProcess, QUrl
from PyQt6.QtGui import QColor, QIcon, QPalette, QWheelEvent
from PyQt6.QtQml import QJSEngine
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import rfbclient
from vmcenter import ConsoleCanvas, DisplayWorkspace, Guest, QuickLaunch, VMCenter, plasma_fallback
from vmquick import AddLinuxApp, CleanCopy, SystemHealth
from vmworkspace import (LinuxApp, WorkspaceStore, applications, clean_command, dock_entry,
                         dock_script, guest_id, valid_id)


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_quick_launch_first_run_and_empty_search(self):
        with patch("vmquick.applications", return_value=[]):
            picker = QuickLaunch([], self.store)
            self.addCleanup(picker.close)
            picker.show()
            self.assertTrue(picker.manager.isVisible())
            self.assertFalse(picker.dock.isVisible())
            self.assertFalse(picker.search.isVisible())
            self.assertIn("AppImage", picker.empty_note.text())
            picker.manager.click()
            self.assertEqual(picker.result(), picker.DialogCode.Accepted)
            self.assertIsNone(picker.choice)
            self.assertFalse(picker.restore)
            self.assertFalse(picker.health)
        picker = QuickLaunch([self.a])
        self.addCleanup(picker.close)
        picker.show()
        picker.search.setText("no-such-vm")
        self.assertTrue(picker.search.isVisible())
        self.assertTrue(picker.empty.isVisible())
        self.assertFalse(picker.manager.isVisible())
        self.assertFalse(picker.open_button.isEnabled())
        picker.search.clear()
        self.assertTrue(picker.results.isVisible())
        self.assertTrue(picker.open_button.isEnabled())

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

    def test_repeated_launch_skips_unchanged_history_only(self):
        self.store.remember(used="app/editor")
        with patch("vmworkspace.atomic") as atomic:
            self.store.remember(used="app/editor")
            atomic.assert_not_called()
            self.store.update(used="app/editor", adaptive=False)
            atomic.assert_called_once()

    def test_stalled_workspace_writer_does_not_block_another_launcher(self):
        self.store.remember(used="vm/Atlas")
        with self.store.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            child = subprocess.run([sys.executable, "-B", "-c", """
from vmworkspace import WorkspaceStore
store = WorkspaceStore()
store.remember(used="app/editor")
try:
    store.update(adaptive=False)
except BlockingIOError as error:
    print(error)
else:
    raise AssertionError("The lock owner must retain its workspace")
"""], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=5, check=True)
        self.assertIn("workspace is busy", child.stdout)
        self.assertEqual(self.store.read()["recent"], ["vm/Atlas"])
        self.assertTrue(self.store.read()["adaptive"])
        self.store.remember(used="app/editor")
        self.assertEqual(self.store.read()["recent"], ["app/editor", "vm/Atlas"])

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

    def test_filter_reuses_linux_and_guest_rows_and_skips_hidden_choices(self):
        app = LinuxApp("writer", "Linux Writer", "native", "AppImage")
        self.store.remember(used=guest_id(self.a))
        with patch("vmquick.applications", return_value=[app]):
            picker = QuickLaunch([self.a, self.b], self.store)
        self.addCleanup(picker.close)
        picker.show()
        first = picker.results.item(0)
        panel = picker.results.itemWidget(first)
        with patch("vmquick.QFrame", side_effect=AssertionError("recreated panel")):
            # 'at' matches Atlas and native but skips Boreal between them.
            picker.search.setText("at")
            self.assertEqual(picker.selected(), self.a)
            QTest.keyClick(picker.search, Qt.Key.Key_Down)
            self.assertEqual(picker.selected(), app)
            self.assertEqual(picker.open_button.text(), "Open app")
            QTest.keyClick(picker.search, Qt.Key.Key_Up)
            self.assertEqual(picker.selected(), self.a)
            picker.search.setText("no match")
            self.assertIsNone(picker.selected())
            self.assertFalse(picker.open_button.isEnabled())
            self.assertFalse(picker.dock.isEnabled())
            QTest.keyClick(picker.search, Qt.Key.Key_Down)
            picker.choose()
            self.assertIsNone(picker.choice)
            picker.search.setText("BOREAL")
            self.assertEqual(picker.selected(), self.b)
            picker.search.clear()
            self.assertEqual(picker.title.text(), "Continue Working")
            self.assertEqual(picker.selected(), self.a)
            self.assertIs(picker.results.itemWidget(first), panel)

    def test_import_refreshes_filtered_choices(self):
        picker = QuickLaunch([self.a], self.store)
        self.addCleanup(picker.close)
        picker.search.setText("Atlas")
        new = LinuxApp("writer", "Linux Writer", "native", "AppImage")
        with patch("vmquick.AddLinuxApp") as dialog, patch("vmquick.applications", return_value=[new]):
            dialog.return_value.launcher = new.name
            self.assertTrue(picker.add_app())
        self.assertEqual(picker.search.text(), "")
        self.assertEqual(picker.selected(), new)
        picker.search.setText("atlas")
        self.assertEqual(picker.selected(), self.a)

    def test_add_image_only_accepts_one_local_drop_and_allows_retry(self):
        path = self.root / "Local App.AppImage"
        mime = QMimeData()
        local = QUrl.fromLocalFile(str(path))
        for urls in ([], [local, local], [QUrl("https://test.invalid/app.AppImage")],
                     [QUrl.fromLocalFile("/tmp/example.txt")]):
            mime.setUrls(urls)
            self.assertIsNone(QuickLaunch.dropped_image(mime))
        mime.setUrls([local])
        self.assertEqual(QuickLaunch.dropped_image(mime), path)

        backend = self.root / "linuxbox"
        backend.write_text("""#!/bin/sh
test "$1" = appimage || exit 1
test -f "$2" || { echo 'Choose a file' >&2; exit 1; }
test "$3" = '--title=-My App' || exit 1
echo /tmp/linuxbox-myapp.desktop
""")
        backend.chmod(0o700)
        dialog = AddLinuxApp(None)
        self.addCleanup(dialog.close)
        dialog.set_path(path)
        self.assertEqual(dialog.name.text(), "Local App")
        with patch("vmquick.LINUXBOX", str(backend)):
            dialog.add.click()
            self.assertFalse(dialog.add.isEnabled())
            self.assertTrue(dialog.job.waitForFinished(3000))
            self.assertIn("Choose a file", dialog.note.text())
            self.assertTrue(dialog.add.isEnabled())
            self.assertIsNone(dialog.launcher)
            path.touch()
            dialog.name.setText("-My App")
            dialog.add.click()
            self.assertTrue(dialog.job.waitForFinished(3000))
            self.assertEqual(dialog.launcher, "myapp")

    def test_flatpak_listing_is_explicit_and_bound_to_profile(self):
        backend = self.root / "linuxbox"
        backend.write_text("""#!/bin/sh
test "$2" = Studio || exit 1
case "$1" in
    flatpaks) echo '{"org.demo.App": "Writer", "org.demo.Draw": "Draw"}' ;;
    flatpak-check) test "$3" = org.demo.App && echo "Sandbox opened for $3" ;;
    flatpak) test "$3" = org.demo.App && echo linuxbox-studio-writer.desktop ;;
esac
""")
        backend.chmod(0o700)
        with patch("vmquick.flatpak_profiles", return_value=["Studio"]), \
                patch("vmquick.LINUXBOX", str(backend)):
            dialog = AddLinuxApp(None)
            self.addCleanup(dialog.close)
            dialog.source.setCurrentIndex(1)
            self.assertFalse(dialog.add.isEnabled())
            self.assertFalse(dialog.check.isEnabled())
            self.assertFalse(dialog.busy)
            dialog.choose.click()
            self.assertTrue(dialog.job.waitForFinished(3000))
            self.assertEqual(dialog.name.text(), "Draw")
            dialog.packages.setCurrentIndex(1)
            self.assertEqual(dialog.name.text(), "Writer")
            self.assertTrue(dialog.check.isEnabled())
            dialog.check.click()
            self.assertFalse(dialog.add.isEnabled())
            self.assertTrue(dialog.job.waitForFinished(3000))
            self.assertEqual(dialog.note.text(), "Sandbox opened for org.demo.App")
            dialog.packages.setCurrentIndex(0)
            self.assertNotIn("Sandbox opened", dialog.note.text())
            dialog.packages.setCurrentIndex(1)
            dialog.add.click()
            self.assertTrue(dialog.job.waitForFinished(3000))
            self.assertEqual(dialog.launcher, "studio-writer")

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

    def test_clean_copy_first_run_requires_managed_install_before_deploy(self):
        with patch("vmquick.os.access", side_effect=lambda path, mode: path != CleanCopy.converter):
            dialog = CleanCopy()
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.go.text(), "Install cloud tools…")
        with patch.object(QProcess, "startDetached", return_value=(True, 1)) as launch, \
                patch.object(dialog.process, "start") as deploy:
            dialog.start()
            launch.assert_called_once_with("/usr/local/bin/konsole", [
                "--hold", "-e", "/usr/local/bin/sudo", "/usr/local/bin/adam",
                "apps", "install", "qemu-tools"])
            with patch("vmquick.os.access", return_value=True):
                dialog.event(QEvent(QEvent.Type.WindowActivate))
            self.assertEqual(dialog.go.text(), "Create and start")
            deploy.assert_not_called()

    def test_clean_copy_terminal_error_still_uses_managed_install(self):
        with patch("vmquick.os.access", side_effect=lambda path, mode: path != CleanCopy.converter):
            dialog = CleanCopy()
        self.addCleanup(dialog.close)
        with patch.object(QProcess, "startDetached", return_value=(False, 0)) as launch:
            dialog.start()
            launch.assert_called_once()
        self.assertIn("sudo adam apps install qemu-tools", dialog.status.text())
        self.assertTrue(dialog.setup_needed)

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

    def test_bulk_workspace_uses_one_layout_and_ignores_old_tile_adjustments(self):
        guests = [self.a, self.b]
        ws = DisplayWorkspace(lambda: guests, self.store)
        self.addCleanup(lambda: [v.close() for v in list(ws.windows.values())])
        self.store.update(layout={guest_id(g): ["", 0, 0, 8000, 7500, False] for g in guests})
        with patch.object(self.store, "read", wraps=self.store.read) as read:
            self.assertTrue(ws.restore())
            read.assert_called_once_with()
            for window in list(ws.windows.values()):
                self.assertFalse(window.canvas.fit)
                window.close()
            read.reset_mock()
            with patch("vmcenter.QTimer.singleShot") as later:
                self.assertTrue(ws.display(""))
                read.assert_not_called()
                adjust = later.call_args.args[1]
        a, b = ws.windows.values()
        a.close()
        self.assertTrue(ws.display(self.a.vm))
        reopened = ws.windows[self.a.vm]
        self.assertIsNot(reopened, a)
        with patch.object(reopened, "move") as move, patch.object(b, "move") as sibling:
            adjust()
            move.assert_not_called()
            sibling.assert_called_once()
        with patch("vmcenter.QTimer.singleShot") as later:
            self.assertTrue(ws.display(""))
            adjust = later.call_args.args[1]
        self.assertTrue(ws.restore())
        with patch.object(reopened, "move") as move, patch.object(b, "move") as sibling:
            adjust()
            move.assert_not_called()
            sibling.assert_not_called()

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

    def test_scaled_frame_repaints_bars_after_window_resize(self):
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)
        canvas.notice = ""
        canvas.show_frame(rfbclient.Frame(32, 18, b"\x00\x00\xff\xff" * (32 * 18)))
        for w, h, x, y in ((400, 301, 200, 0), (501, 201, 0, 100)):
            canvas.resize(w, h)
            image = canvas.grab().toImage()
            self.assertEqual(image.pixelColor(x, y).name(), "#0b0f15")
            self.assertEqual(image.pixelColor(w - 1 - x, h - 1 - y).name(), "#0b0f15")
            self.assertEqual(image.pixelColor(w // 2, h // 2).name(), "#ff0000")

    def wheel(self, canvas, y=0, x=0, phase=Qt.ScrollPhase.NoScrollPhase):
        point = QPointF(canvas.width() / 2, canvas.height() / 2)
        event = QWheelEvent(point, point, QPoint(), QPoint(x, y), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, phase, False)
        event.ignore()
        canvas.wheelEvent(event)
        self.assertTrue(event.isAccepted())

    def connected_canvas(self):
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)
        canvas.show_frame(rfbclient.Frame(32, 18, bytes(32 * 18 * 4)))
        session = rfbclient.ConsoleSession("fixture")
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        canvas.session = session
        session._connected = True
        return canvas, session

    def test_lost_gpu_scanout_releases_drag_while_dimensions_are_known(self):
        canvas, session = self.connected_canvas()
        session._width, session._height = 640, 480
        canvas.scaled_input = True
        canvas.last_point = (8, 9)
        canvas.button_mask = 1
        canvas.pressed = {42: 0xffe1}
        canvas.clear_frame()
        canvas.release_input()
        self.assertEqual([item[0] for item in session._input], ["release", "button"])
        self.assertEqual(struct.unpack(">BBHH", session._input[-1][2]), (5, 0, 160, 240))

    def test_high_resolution_wheel_does_not_overflow_rfb_input(self):
        canvas, session = self.connected_canvas()
        # 360 small deltas are three whole notches. Sending a button pair
        # per event would exhaust the 512-entry queue and disconnect input.
        for _ in range(360):
            self.wheel(canvas, y=1)
        self.assertFalse(session._stopping.is_set())
        self.assertEqual([item[1] for item in session._input], [8, 0] * 3)
        self.wheel(canvas, y=-240, x=120)
        self.assertEqual([item[1] for item in session._input][-6:], [16, 0, 16, 0, 32, 0])

    def test_wheel_fraction_does_not_leak_across_gestures_and_guests(self):
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)
        canvas.session = Mock()
        frame = rfbclient.Frame(32, 18, bytes(32 * 18 * 4))
        canvas.show_frame(frame)
        self.wheel(canvas, y=80, x=-90)
        self.wheel(canvas, phase=Qt.ScrollPhase.ScrollEnd)
        self.wheel(canvas, y=50, x=-60)
        canvas.release_input()
        self.wheel(canvas, y=80, x=-90)
        canvas.clear_frame()
        canvas.show_frame(frame)
        self.wheel(canvas, y=60, x=-60)
        self.wheel(canvas, y=-60, x=-30)
        canvas.session.pointer.assert_not_called()
        canvas.button_mask = 1
        self.wheel(canvas, x=-30)
        self.wheel(canvas, y=-60)
        canvas.release_input()
        self.assertEqual([call.args[2] for call in canvas.session.pointer.call_args_list], [65, 1, 17, 1, 0])
        self.assertEqual(canvas.session.pointer.call_args.args[:2], (16, 9))

    def test_delta_frame_then_disjoint_tiles(self):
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
        wakeups = []
        session.frame_ready = wakeups.append
        publish(0, 3, b"\x00\x00\x10\xff")
        publish(7, 3, b"\x00\x00\x22\xff")
        publish(0, 3, b"\x00\x00\x11\xff")
        tiles = session.snapshot().frame
        self.assertEqual(wakeups, [session])
        self.assertEqual(sum(len(data) for _, data in tiles.regions()), 8)
        canvas.show_frame(tiles)
        self.assertEqual(canvas.image.pixelColor(0, 3).red(), 17)
        self.assertEqual(canvas.image.pixelColor(7, 3).red(), 34)
        self.assertEqual(canvas.image.pixelColor(3, 2).red(), 255)
        session.input_only()
        session.resume_display()
        publish(1, 1, bytes(4))
        self.assertIsNone(session.snapshot().frame.rect)

    def test_raw_band_and_overlapping_zlib_rectangles(self):
        session = rfbclient.ConsoleSession("unused", compressed=True)
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        session.patches = True
        session._request = lambda incremental: None
        session._resize(16, 12)
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)
        compressor = zlib.compressobj()

        def send(rectangles):
            stream = BytesIO()
            stream.write(struct.pack(">BH", 0, len(rectangles)))
            for x, y, w, h, encoding, color in rectangles:
                stream.write(struct.pack(">HHHHi", x, y, w, h, encoding))
                pixels = bytes((0, 0, color, 255)) * (w * h)
                if encoding == rfbclient.ZLIB:
                    pixels = compressor.compress(pixels) + compressor.flush(zlib.Z_SYNC_FLUSH)
                    stream.write(struct.pack(">I", len(pixels)))
                stream.write(pixels)
            stream.seek(0)
            session._receive = stream.read
            session._receive_into = stream.readinto
            session._update()

        send([(0, 0, 16, 12, rfbclient.RAW, 0)])
        canvas.show_frame(session.snapshot().frame)
        send([(0, 2, 16, 1, rfbclient.RAW, 10), (3, 2, 3, 2, rfbclient.ZLIB, 20)])
        send([(4, 1, 2, 2, rfbclient.ZLIB, 30)])
        frame = session.snapshot().frame
        self.assertEqual(len(tuple(frame.regions())), 3)
        canvas.show_frame(frame)
        self.assertEqual([canvas.image.pixelColor(x, 2).red() for x in [2, 3, 4]], [10, 20, 30])
        self.assertEqual(bytes(canvas.image.constBits().asstring(16 * 12 * 4)), session._pixels)

    def test_pause_while_decoding_discards_stale_changes(self):
        session = rfbclient.ConsoleSession("unused")
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        session.patches = True
        session._resize(8, 4)
        data = struct.pack(">BHHHHHi", 0, 1, 3, 1, 1, 1, rfbclient.RAW) + bytes(4)
        session._request = lambda incremental: None

        def publish():
            session._receive = BytesIO(data).read
            session._update()

        publish()
        self.assertIsNone(session.snapshot().frame.rect)
        make_frame = session._frame

        def interrupt(*args):
            session.input_only()
            session.resume_display()
            return make_frame(*args)

        with patch.object(session, "_frame", side_effect=interrupt):
            publish()
        self.assertIsNone(session.snapshot().frame)
        publish()
        self.assertIsNone(session.snapshot().frame.rect)

    def test_bounded_damage_matches_full_frame(self):
        import random
        rng = random.Random(17)
        session = rfbclient.ConsoleSession("unused")
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        session.patches = True
        session._resize(64, 32)
        canvas = ConsoleCanvas()
        self.addCleanup(canvas.close)
        session._request = lambda incremental: None
        for updates in (1, 3, 5, 4, 1, 8):
            for count in (1, 2, 12, 25, 64):
                for _ in range(updates):
                    stream = BytesIO()
                    stream.write(struct.pack(">BH", 0, count))
                    for i in range(count):
                        x, y = rng.randrange(56), rng.randrange(24)
                        w, h = rng.randint(1, 8), rng.randint(1, 8)
                        stream.write(struct.pack(">HHHHi", x, y, w, h, rfbclient.RAW))
                        stream.write((rng.randbytes(3) + b"\xff") * w * h)
                    stream.seek(0)
                    session._receive = stream.read
                    session._update()
                frame = session.snapshot().frame
                self.assertLessEqual(len(tuple(frame.regions())), rfbclient.MAX_PATCHES)
                canvas.show_frame(frame)
                self.assertEqual(bytes(canvas.image.constBits().asstring(64 * 32 * 4)),
                                 session._pixels)
