# SPDX-License-Identifier: BSD-2-Clause
from email.message import Message
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import hoststate as state


class PortalTests(unittest.TestCase):
    def test_discovery(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(state, "PORTAL_DIR", folder):
            v4 = Path(folder) / "captive-portal4.wlan1"
            v6 = Path(folder) / "captive-portal6.wlan1"
            url = "https://hotspot.example:443/api?private=abc"
            self.assertEqual(state.portal_label("wlan1"), "")
            v4.write_text(url)
            if os.getuid():
                with self.assertRaises(ValueError):
                    state.portal_advertisement("wlan1")
            def root_file(fd):
                info = list(original(fd))
                info[4] = 0
                return os.stat_result(info)

            original = os.fstat
            with patch.object(state.os, "fstat", side_effect=root_file):
                self.assertEqual(state.portal_label("wlan1"), "hotspot.example:443")
                v6.write_text(url + "\n")
                self.assertEqual(state.portal_advertisement("wlan1"), url)
                v6.write_text(state.UNRESTRICTED)
                with self.assertRaises(ValueError):
                    state.portal_advertisement("wlan1")
                v4.unlink()
                self.assertEqual(state.portal_label("wlan1"), "Unrestricted")
                v6.chmod(0o666)
                with self.assertRaises(ValueError):
                    state.portal_advertisement("wlan1")
                v4.symlink_to(v6)
                with self.assertRaises(OSError):
                    state.portal_advertisement("wlan1")

    def test_invalid_endpoints(self):
        for url in ("http://portal.test/", "https://u:p@example/", "https://host\\@else/",
                    "https://evil\n.example", "https://site/%20#private", "https://a:0/",
                    "https://a:/", "https://a:70000", "https://%61.test", "file:///var/run",
                    "https://" + "x" * 2048, None, []):
            with self.subTest(url=url), self.assertRaises(ValueError):
                state.portal_url(url)
        with self.assertRaises(ValueError):
            state.portal_advertisement("../wlan0")

    def test_response(self):
        response = Mock(status=200, headers=Message())
        response.headers["Content-Type"] = "application/captive+json; charset=UTF-8"
        response.read.return_value = b'{"captive":false}'
        self.assertEqual(state.portal_result(response), {"captive": False})
        response.read.assert_called_once_with(65537)
        for body in (b"[]", b"{}", b" " * 65537, b'{"captive":1}',
                     b'{"captive":true,"user-portal-url":"javascript:alert(0)"}',
                     b'{"captive":false,"captive":true}'):
            response.read.return_value = body
            with self.assertRaises(ValueError):
                state.portal_result(response)
        response.read.return_value = b'{"captive":true}'
        for status in (302, 401, 503):
            response.status = status
            with self.assertRaises(ValueError):
                state.portal_result(response)
        response.status = 200
        response.headers["Content-Encoding"] = "gzip"
        with self.assertRaises(ValueError):
            state.portal_result(response)
        del response.headers["Content-Encoding"]
        response.headers.replace_header("Content-Type", "text/html")
        with self.assertRaises(ValueError):
            state.portal_result(response)

    def test_settings_confirmations_and_stale_results(self):
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox
            import hostsettings as gui
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        app = QApplication.instance() or QApplication([])
        panel = gui.Workstation(initial_refresh=False)
        panel.timer.stop()
        row = {"state": "COMPLETED", "interface": "wlan1", "portal": "portal.example",
               "bssid": "02:00:00:00:00:01", "pmf": "2"}
        panel.inventory = {"wifi": [row]}
        panel.wifi.addItem("wlan1")
        self.assertTrue(panel.portal_button.isEnabled())
        self.assertIn("PMF required", panel.fields["bssid"].text())
        self.assertIn(row["bssid"], panel.fields["bssid"].text())
        result = '{"captive":true,"url":"https://login.example/session?t=secret"}'
        no, yes = QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, "question", side_effect=(no, yes, no, yes)) as ask, \
                patch.object(panel, "run") as run, patch.object(gui.QDesktopServices, "openUrl") as open_url:
            panel.check_portal()
            run.assert_not_called()
            panel.check_portal()
            run.assert_called_once_with("/usr/local/libexec/freebsd-desktop/hoststate",
                                        "--portal", "wlan1", "portal.example")
            panel.show_portal("wlan1", result)
            open_url.assert_not_called()
            panel.show_portal("wlan1", result)
            self.assertEqual(open_url.call_args.args[0].host(), "login.example")
            panel.show_portal("wlan1", result.replace("https", "http"))
            row["portal"] = "another.example"
            panel.show_portal("wlan1", result)
            self.assertEqual(ask.call_count, 4)
            self.assertEqual(open_url.call_count, 1)
            self.assertNotIn("secret", panel.details.toPlainText())
        row["state"] = "DISCONNECTED"
        panel.wifi_details()
        self.assertFalse(panel.portal_button.isEnabled())
        panel.deleteLater()
        app.processEvents()
