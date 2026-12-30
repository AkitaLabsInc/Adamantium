# SPDX-License-Identifier: BSD-2-Clause
"""Offline start page, application routing and Tor network policy tests."""

from pathlib import Path
import json
import os
import re
import runpy
import tempfile
import unittest
from unittest.mock import patch

import browserpages


HERE = Path(__file__).resolve().parent
ACTION = runpy.run_path(str(HERE / "browser-action.py"))
JAIL = runpy.run_path(str(HERE / "falkon-jail.py"))


class BrowserPages(unittest.TestCase):
    def test_offline_buttons_and_topics(self):
        page = (HERE / "appearance/start.html").read_text()
        for href in ("apps.html", "handbook.html", "adamantium-browser://tor/"):
            self.assertIn(f'href="{href}"', page)
        self.assertNotIn("apps.kde.org", page)
        self.assertNotIn("docs.freebsd.org", page)
        help_file = HERE / "HELP.md"
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder)
            brand = prefix / "share/adamantium"
            brand.mkdir(parents=True)
            browserpages.build(prefix, help_file)
            handbook = (brand / "handbook.html").read_text()
            self.assertIn("Adamantium Handbook", handbook)
            for topic in re.findall(r"^## (.*)", help_file.read_text(), re.M):
                self.assertIn(f"<h2>{browserpages.escape(topic)}</h2>", handbook)
            for anchor in re.findall(r'href="#(.*?)"', handbook):
                self.assertIn(f'id="{anchor}"', handbook)
            tor = (brand / "tor-session.html").read_text()
            self.assertIn("https://check.torproject.org/", tor)
            self.assertIn("required autofocus", tor)
            self.assertNotIn("adamantium-browser:", tor)
            for path in brand.glob("*.html"):
                self.assertIn("default-src 'none'", path.read_text())
                self.assertNotRegex(path.read_text(), r'<script|src="https?:')
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_local_catalog_uses_available_apps_and_escaped_help(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder)
            (prefix / "bin").mkdir()
            (prefix / "bin/krusader").touch()
            page = browserpages.apps(prefix)
            self.assertIn("Krusader", page)
            self.assertNotIn("Dolphin", page)
            for name in ("discover", "akita"):
                self.assertIn(f'adamantium-browser://{name}/', page)
        doc = browserpages.handbook("Help\n## Example\n**<img>** <script>")
        self.assertNotIn("<script>", doc)
        self.assertIn("<strong>&lt;img&gt;</strong>", doc)


class BrowserActions(unittest.TestCase):
    def test_only_a_click_on_the_local_start_page_uses_the_launcher(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        extension = (HERE / "appearance/FalkonStart.qml").read_text()
        self.assertIn('favorites: ["freebsd-falkon-tor.desktop"]', extension)
        callback = extension.split("acceptNavigationRequest:", 1)[1].rsplit("}", 1)[0]
        result = engine.evaluate("""
            var calls = 0;
            var tor = { count: 1, trigger(i, action, data) {
                if (i !== 0 || action !== "" || data !== null) throw new Error("Unexpected arguments");
                calls++;
            }};
            var navigate = """ + callback)
        self.assertFalse(result.isError(), result.toString())
        start = "file:///usr/local/share/adamantium/start.html"
        url = "adamantium-browser://tor/"
        for source, target, kind, frame, current, available in (
                ("https://example.org/start.html", url, 0, True, True, 1),
                ("file:///tmp/start.html", url, 0, True, True, 1),
                (start, url + "?url=example", 0, True, True, 1),
                (start, "adamantium-browser://akita/", 0, True, True, 1),
                (start, url, 1, True, True, 1), (start, url, 6, True, True, 1),
                (start, url, 0, False, True, 1), (start, url, 0, True, False, 1),
                (start, url, 0, True, True, 0), (start, url, 0, True, True, 1)):
            args = [{"url": source, "current": current}, target, kind, frame]
            launch = args == [{"url": start, "current": True}, url, 0, True] and available == 1
            with self.subTest(args=args, available=available):
                result = engine.evaluate(f"calls = 0; tor.count = {available}; navigate(...{json.dumps(args)})")
                self.assertFalse(result.isError(), result.toString())
                self.assertEqual(result.toBool(), not launch)
                self.assertEqual(engine.evaluate("calls").toInt(), int(launch))
        del engine

    def test_only_active_local_administrators_get_the_dedicated_jail_action(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        result = engine.evaluate("""
            var rule;
            var polkit = {Result: {YES: "yes"}, addRule(f) { rule = f; }};
            var subject = {local: true, active: true, isInGroup: g => g === "wheel"};
            var action = {id: "org.freebsd.desktop.falkon",
                lookup: k => k === "program" ? "/usr/local/libexec/freebsd-desktop/falkon-jail" : ""};
        """ + (HERE / "adamantium-falkon.rules").read_text())
        self.assertFalse(result.isError(), result.toString())
        self.assertEqual(engine.evaluate("rule(action, subject)").toString(), "yes")
        for request in ("action, Object.assign({}, subject, {local: false})",
                        "action, Object.assign({}, subject, {active: false})",
                        "action, Object.assign({}, subject, {isInGroup: () => false})",
                        "Object.assign({}, action, {id: 'org.freebsd.desktop.manage'}), subject",
                        "Object.assign({}, action, {lookup: () => '/bin/sh'}), subject"):
            with self.subTest(request=request):
                result = engine.evaluate(f"rule({request})")
                self.assertTrue(result.isUndefined(), result.toString())
        del engine

    def test_protocol_only_accepts_fixed_actions(self):
        parse = ACTION["action"]
        self.assertEqual(parse([]), "tor")
        for name in ("tor", "discover", "akita"):
            self.assertEqual(parse([f"adamantium-browser://{name}/"]), name)
        for name, title, _, _ in browserpages.PROGRAMS:
            key = parse([f"adamantium-browser://{name}/"])
            label, command = ACTION["ACTIONS"][key]
            self.assertEqual(label, title)
            self.assertEqual(command[0], "/usr/local/bin/" + name)
            self.assertEqual(command[1:], ("--manager",) if name == "vmcenter" else ())
        for args in (["--run"], ["adamantium-browser://tor/?url=https://example.org"],
                     ["adamantium-browser://tor/", "argument"], ["adamantium-browser://tor/foo"],
                     ["adamantium-browser://tor@localhost/"], ["https://example.org"]):
            with self.assertRaises(ValueError):
                parse(args)

    def test_tor_is_a_dedicated_client_with_a_private_socket(self):
        command = ACTION["tor_command"](Path("/tmp/window"), Path("/state"))
        for flag, value in (("--SocksPort", "unix:/tmp/window/socks"), ("--SafeSocks", "1"),
                            ("--ClientOnly", "1"), ("--DataDirectory", "/state"),
                            ("--defaults-torrc", "/tmp/window/torrc"), ("-f", "/tmp/window/torrc")):
            self.assertEqual(command[command.index(flag) + 1], value)
        self.assertNotIn("9050", " ".join(command))

    def test_privileged_request_is_bound_to_local_session(self):
        parse = JAIL["request"]
        valid = ["/tmp/adamantium-falkon-abcdef12", ":0", "/tmp/xauth_XX"]
        for args, uid in ((valid, "0"), (valid, ""), (valid + ["cmd"], "1001"),
                          ([valid[0], "another-host:1", valid[2]], "1001"),
                          (["/tmp/adamantium-falkon-../baduser"] + valid[1:], "1001"),
                          (valid[:2] + ["relative"], "1001")):
            with self.assertRaises(ValueError):
                parse(args, uid)
        with patch.dict(os.environ, {"PKEXEC_UID": "1001", "LD_PRELOAD": "junk"}), \
             patch("os.getuid", return_value=0), patch("os.chdir"), \
             patch("subprocess.check_output", return_value=b"0\n"), patch("os.execve") as call:
            JAIL["enter"](valid)
            path, argv, env = call.call_args.args
            self.assertEqual(path, "/usr/sbin/jail")
            self.assertEqual(argv, ["jail", "-c", "path=/", "vnet",
                                    "command=" + ACTION["HELPER"], "--inside"])
            self.assertEqual(env["ADAM_UID"], "1001")
            self.assertNotIn("LD_PRELOAD", env)
            self.assertFalse(set(valid) & set(argv))

    def test_browser_cannot_launch_on_host_or_with_extra_interfaces(self):
        with patch("os.getuid", return_value=1001), patch("subprocess.Popen") as popen, \
             patch("subprocess.check_output", side_effect=[b"0", b"1"]), \
             patch("socket.if_nameindex", return_value=[(1, "lo0"), (2, "em0")]):
            for case in ("host", "extra interface"):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    JAIL["run"]()
            popen.assert_not_called()
        self.assertIn("--proxy-server=socks5://127.0.0.1:9050", JAIL["FLAGS"])
        self.assertIn("disable_non_proxied_udp", JAIL["FLAGS"])
        self.assertNotIn("direct://", JAIL["FLAGS"])

    def test_missing_or_invalid_proxy_prevents_start(self):
        with patch("socket.create_connection", side_effect=ConnectionRefusedError):
            with self.assertRaises(ConnectionRefusedError):
                JAIL["check_proxy"]()
        with patch("socket.create_connection") as connect:
            stream = connect.return_value.__enter__.return_value
            stream.recv.return_value = b"\x05\xff"
            with self.assertRaises(ValueError):
                JAIL["check_proxy"]()
            stream.recv.return_value = b"\x05\x00"
            JAIL["check_proxy"]()
            stream.sendall.assert_called_with(b"\x05\x01\x00")
            connect.assert_called_with(("127.0.0.1", 9050), timeout=2)
