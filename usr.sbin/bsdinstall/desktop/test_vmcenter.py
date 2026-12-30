#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Protocol and desktop regression tests using local synthetic peers."""

from io import BytesIO
import json
import os
from pathlib import Path
import queue
import socket
import struct
import tempfile
import threading
import time
import unittest
import zlib

from rfbclient import ConsoleSession, Disconnected, INFLATE_STEP, INPUT_ONLY, ProtocolError, ZLIB
from vmagent import GuestAgent, AgentError


def exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError("test peer disconnected")
        data.extend(chunk)
    return bytes(data)


def fragmented(sock, data):
    for offset in range(0, len(data), 3):
        sock.sendall(data[offset:offset + 3])


class PeerTest(unittest.TestCase):
    def peer(self, target, sock):
        errors = queue.Queue()

        def run():
            try:
                with sock:
                    sock.settimeout(5)
                    target(sock)
            except BaseException as exc:
                errors.put(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, errors

    def finish_peer(self, peer):
        thread, errors = peer
        thread.join(6)
        self.assertFalse(thread.is_alive(), "test peer failed to finish")
        if not errors.empty():
            raise errors.get()

    def wait_frame(self, client, minimum):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = client.snapshot()
            if status.frame is not None and status.updates >= minimum:
                return status.frame
            if not client.is_alive():
                self.fail(status.message)
            time.sleep(.005)
        self.fail("console update did not arrive")


class ConsoleTests(PeerTest):
    def start_client(self, path, display=True):
        # The local socket is the actual worker transport, including wakeups.
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        listener.listen(1)
        self.addCleanup(listener.close)
        session = ConsoleSession(path, compressed=True, display=display)
        session.start()
        self.addCleanup(session.stop)
        conn, _ = listener.accept()
        return session, conn

    def handshake(self, sock, display=True):
        fragmented(sock, b"RFB 003.008\n")
        self.assertEqual(exact(sock, 12), b"RFB 003.008\n")
        fragmented(sock, b"\x01\x01")
        self.assertEqual(exact(sock, 1), b"\x01")
        sock.sendall(b"\0" * 4)
        self.assertEqual(exact(sock, 1), b"\x01")
        name = b"test-guest"
        fragmented(sock, struct.pack(">HH", 4, 3) + bytes(16) +
                   struct.pack(">I", len(name)) + name)
        pixel = exact(sock, 20)
        self.assertEqual(pixel[0], 0)
        self.assertEqual(pixel[4:8], bytes([32, 24, 0, 1]))
        kind, _, count = struct.unpack(">BBH", exact(sock, 4))
        self.assertEqual(kind, 2)
        self.assertEqual(struct.unpack(">" + "i" * count, exact(sock, count * 4)),
                         (6, 0, -223) if display else (6, 0, -223, INPUT_ONLY))
        self.assertEqual(struct.unpack(">BBHHHH", exact(sock, 10)), (3, 0, 0, 0, 4, 3))

    def test_batched_input_wake_and_release_time(self):
        session = ConsoleSession("fixture")
        self.addCleanup(session._wake_read.close)
        self.addCleanup(session._wake_write.close)
        session._connected = session._sent_display = True
        writes = []

        def send(data):
            writes.append(data)
            if len(writes) == 1:
                # New events arrive while the previous batch is being sent.
                session.key(98, False)
                session.pointer(8, 9, 0)
                session._drain_wake()

        session._send = send
        for x in range(1000):
            session.pointer(x, 1, 0, motion=True)
        session.pointer(4, 5, 1)
        session.key(98, True)
        self.assertEqual(session._wake_read.recv(4096), b"\0")
        session._send_input()
        self.assertEqual(session.last_key_release_ns, 0)
        self.assertEqual(session._wake_read.recv(4096), b"\0")
        start = time.monotonic_ns()
        session._send_input()
        sent = session.last_key_release_ns
        self.assertLessEqual(start, sent)
        self.assertEqual(writes, [
            struct.pack(">BBHHBBHHBB2xI", 5, 0, 999, 1, 5, 1, 4, 5, 4, 1, 98),
            struct.pack(">BB2xIBBHH", 4, 0, 98, 5, 0, 8, 9)])
        session.pointer(9, 10, 0)
        session._send_input()
        self.assertEqual(session.last_key_release_ns, sent)

        def disconnected(data):
            raise BrokenPipeError()

        session._send = disconnected
        session.key(99, False)
        with self.assertRaises(BrokenPipeError):
            session._send_input()
        self.assertEqual(session.last_key_release_ns, sent)

    def test_updates_and_input_while_idle(self):
        with tempfile.TemporaryDirectory() as temp:
            client, conn = self.start_client(Path(temp) / "console.sock")
            first_ready = threading.Event()
            second_ready = threading.Event()
            third_ready = threading.Event()

            def server(sock):
                self.handshake(sock)
                initial = bytes(range(48))
                fragmented(sock, struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 4, 3, 0) + initial)
                self.assertEqual(exact(sock, 10)[1], 1)
                self.assertTrue(first_ready.wait(5))
                self.assertEqual(struct.unpack(">BB2xI", exact(sock, 8)), (4, 1, 0x61))
                self.assertEqual(struct.unpack(">BB2xI", exact(sock, 8)), (4, 0, 0x61))
                self.assertEqual(struct.unpack(">BBHH", exact(sock, 6)), (5, 1, 2, 1))
                self.assertEqual(struct.unpack(">BBHH", exact(sock, 6)), (5, 0, 2, 1))

                compressor = zlib.compressobj(1)
                payload = compressor.compress(b"\x77" * 8) + compressor.flush(zlib.Z_SYNC_FLUSH)
                fragmented(sock, struct.pack(">BBHHHHHiI", 0, 0, 1, 1, 1, 2, 1, 6,
                                             len(payload)) + payload)
                self.assertEqual(exact(sock, 10)[1], 1)
                self.assertTrue(second_ready.wait(5))

                fragmented(sock, struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 2, 2, -223))
                self.assertEqual(struct.unpack(">BBHHHH", exact(sock, 10)), (3, 0, 0, 0, 2, 2))
                payload = compressor.compress(b"\x99" * 16) + compressor.flush(zlib.Z_SYNC_FLUSH)
                fragmented(sock, struct.pack(">BBHHHHHiI", 0, 0, 1, 0, 0, 2, 2, 6,
                                             len(payload)) + payload)
                self.assertEqual(exact(sock, 10)[1], 1)
                self.assertEqual(struct.unpack(">BBHHHH", exact(sock, 10)), (3, 0, 0, 0, 2, 2))
                fragmented(sock, struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 2, 2, 0)
                           + b"\x42" * 16)
                self.assertTrue(third_ready.wait(5))

            peer = self.peer(server, conn)
            first = self.wait_frame(client, 1)
            self.assertEqual(first.pixels, bytes(range(48)))
            client.key(0x61, True)
            client.key(0x61, False)
            client.pointer_scaled(4, 2, 8, 6, 1)
            client.pointer(2, 1, 0)
            first_ready.set()
            second = self.wait_frame(client, 2)
            self.assertEqual(second.pixels[20:28], b"\x77" * 8)
            self.assertEqual(second.pixels[:20], bytes(range(20)))
            second_ready.set()
            last = self.wait_frame(client, 4)
            self.assertEqual((last.width, last.height, last.pixels), (2, 2, b"\x99" * 16))
            client.resume_display()
            self.assertEqual(self.wait_frame(client, 5).pixels, b"\x42" * 16)
            third_ready.set()
            self.finish_peer(peer)
            client.stop()
            client.join(5)
            self.assertFalse(client.is_alive())

    def test_gpu_input_only_and_firmware_resize(self):
        with tempfile.TemporaryDirectory() as temp:
            client, conn = self.start_client(Path(temp) / "console.sock")
            resized = threading.Event()
            input_received = threading.Event()
            done = threading.Event()

            def options(sock):
                kind, _, count = struct.unpack(">BBH", exact(sock, 4))
                self.assertEqual(kind, 2)
                return struct.unpack(">" + "i" * count, exact(sock, count * 4))

            def server(sock):
                self.handshake(sock)
                sock.sendall(struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 4, 3, 0) + bytes(48))
                self.assertEqual(exact(sock, 10)[1], 1)
                self.assertEqual(options(sock), (6, 0, -223, INPUT_ONLY))
                # A resize is valid even with the firmware display hidden.
                sock.sendall(struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 8, 6, -223))
                self.assertEqual(exact(sock, 10)[1], 0)
                resized.set()
                self.assertEqual(struct.unpack(">BBHH", exact(sock, 6)), (5, 0, 4, 3))
                input_received.set()
                self.assertEqual(options(sock), (6, 0, -223))
                self.assertEqual(struct.unpack(">BBHHHH", exact(sock, 10)), (3, 0, 0, 0, 8, 6))
                sock.sendall(struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 8, 6, 0) + b"x" * 192)
                self.assertTrue(done.wait(5))

            peer = self.peer(server, conn)
            self.wait_frame(client, 1)
            client.input_only()
            self.assertTrue(resized.wait(5))
            self.assertIsNone(client.snapshot().frame)
            client.pointer_scaled(640, 360, 1280, 720, 0)
            self.assertTrue(input_received.wait(5))
            client.resume_display()
            self.assertEqual(self.wait_frame(client, 3).pixels, b"x" * 192)
            done.set()
            self.finish_peer(peer)
            client.stop()
            client.join(5)
            self.assertFalse(client.is_alive())

    def test_legacy_server_ignores_initial_input_only_hint(self):
        with tempfile.TemporaryDirectory() as temp:
            client, conn = self.start_client(Path(temp) / "console.sock", display=False)
            hidden_update = threading.Event()
            done = threading.Event()

            def server(sock):
                self.handshake(sock, display=False)
                compressor = zlib.compressobj()
                for i in range(2):
                    # Keep the same deflate dictionary across the handoff.
                    payload = compressor.compress(bytes(range(48))) + compressor.flush(zlib.Z_SYNC_FLUSH)
                    sock.sendall(struct.pack(">BBHHHHHiI", 0, 0, 1, 0, 0, 4, 3, 6,
                                             len(payload)) + payload)
                    self.assertEqual(exact(sock, 10)[1], 1)
                    if i == 0:
                        hidden_update.set()
                        self.assertEqual(struct.unpack(">BBHiii", exact(sock, 16)),
                                         (2, 0, 3, 6, 0, -223))
                        self.assertEqual(exact(sock, 10)[1], 0)
                self.assertTrue(done.wait(5))

            peer = self.peer(server, conn)
            self.assertTrue(hidden_update.wait(5))
            self.assertIsNone(client.snapshot().frame)
            client.resume_display()
            self.assertEqual(self.wait_frame(client, 2).pixels, bytes(range(48)))
            done.set()
            self.finish_peer(peer)
            client.stop()
            client.join(5)
            self.assertFalse(client.is_alive())

    def test_malformed_rectangle(self):
        with tempfile.TemporaryDirectory() as temp:
            client, conn = self.start_client(Path(temp) / "console.sock")

            def server(sock):
                self.handshake(sock)
                sock.sendall(struct.pack(">BBHHHHHi", 0, 0, 1, 3, 0, 2, 3, 0))
                self.assertEqual(sock.recv(1), b"")

            peer = self.peer(server, conn)
            client.join(6)
            self.assertFalse(client.is_alive())
            self.assertIn("outside the framebuffer", client.snapshot().message)
            self.finish_peer(peer)

    def test_compressed_size_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            client, conn = self.start_client(Path(temp) / "console.sock")

            def server(sock):
                self.handshake(sock)
                compressor = zlib.compressobj()
                payload = compressor.compress(bytes(10000)) + compressor.flush(zlib.Z_SYNC_FLUSH)
                sock.sendall(struct.pack(">BBHHHHHiI", 0, 0, 1, 0, 0, 1, 1, 6,
                                         len(payload)) + payload)
                self.assertEqual(sock.recv(1), b"")

            peer = self.peer(server, conn)
            client.join(6)
            self.assertFalse(client.is_alive())
            self.assertIn("compressed rectangle", client.snapshot().message)
            self.finish_peer(peer)

    def compressed_client(self):
        client = ConsoleSession("fixture", compressed=True)
        self.addCleanup(client._wake_read.close)
        self.addCleanup(client._wake_write.close)
        client._resize(1024, 384)
        client._connected = client._sent_display = True
        return client

    def test_input_and_stop_during_single_compressed_read(self):
        pixels = b"\x45" * (1024 * 384 * 4)
        encoder = zlib.compressobj(1)
        data = encoder.compress(pixels) + encoder.flush(zlib.Z_SYNC_FLUSH)
        self.assertLess(len(data), INFLATE_STEP)
        for stop in (False, True):
            with self.subTest(stop=stop):
                client = self.compressed_client()
                wire = BytesIO(struct.pack(">I", len(data)) + data)
                sent = []

                def read(size, timeout=None):
                    block = wire.read(size)
                    if size == len(data):
                        # The entire wire message is already available. The
                        # worker must service input during expansion itself.
                        if stop:
                            client.stop()
                        else:
                            client.key(97, True)
                            client.key(97, False)
                    return block

                def send(message):
                    self.assertEqual(client._pixels[-4:], bytes(4))
                    sent.append(message)

                client._receive, client._send = read, send
                if stop:
                    with self.assertRaises(Disconnected):
                        client._rectangle(0, 0, 1024, 384, ZLIB)
                    self.assertEqual(client._pixels[-4:], bytes(4))
                else:
                    client._rectangle(0, 0, 1024, 384, ZLIB)
                    self.assertEqual(sent, [struct.pack(">BB2xIBB2xI", 4, 1, 97, 4, 0, 97)])
                    self.assertEqual(client._pixels, pixels)

    def test_large_compressed_rectangles_keep_deadline_and_dictionary(self):
        import random
        from unittest.mock import patch

        client = self.compressed_client()
        encoder = zlib.compressobj(1)
        # Incompressible pixels force multiple wire reads. The second
        # rectangle uses the end of the first as its initial dictionary.
        background = random.Random(42).randbytes(1024 * 384 * 4)
        patch_pixels = background[-16384:] * 48
        deadlines = []

        def receive(size, timeout=None):
            if timeout is not None:
                self.assertLessEqual(size, INFLATE_STEP)
                deadlines.append(timeout)
            return wire.read(size)

        client._receive = receive
        for x, width, pixels in ((0, 1024, background), (256, 512, patch_pixels)):
            compressed = encoder.compress(pixels) + encoder.flush(zlib.Z_SYNC_FLUSH)
            wire = BytesIO(struct.pack(">I", len(compressed)) + compressed)
            deadlines.clear()
            with patch("rfbclient.time.monotonic", side_effect=range(10)):
                client._rectangle(x, 0, width, 384, ZLIB)
            if x == 0:
                self.assertGreater(len(deadlines), 1)
                self.assertGreater(deadlines[0], deadlines[-1])
                self.assertEqual(client._pixels, background)
            else:
                self.assertLess(len(compressed), INFLATE_STEP)
        for row in range(384):
            start = row * 4096
            self.assertEqual(client._pixels[start:start + 4096],
                             background[start:start + 1024] + patch_pixels[row * 2048:(row + 1) * 2048] +
                             background[start + 3072:start + 4096])

    def test_large_compressed_rectangle_rejects_short_long_and_finished_streams(self):
        size = 1024 * 384 * 4
        for length, flush in ((size - 1, zlib.Z_SYNC_FLUSH), (size + 1, zlib.Z_SYNC_FLUSH),
                              (size, zlib.Z_FINISH)):
            with self.subTest(length=length, flush=flush):
                client = self.compressed_client()
                encoder = zlib.compressobj(1)
                compressed = encoder.compress(bytes(length)) + encoder.flush(flush)
                wire = BytesIO(struct.pack(">BHHHHHiI", 0, 1, 0, 0, 1024, 384, ZLIB,
                                           len(compressed)) + compressed)
                client._receive = lambda n, timeout=None: wire.read(n)
                with self.assertRaisesRegex(ProtocolError, "compressed rectangle"):
                    client._update()
                self.assertIsNone(client.snapshot().frame)


class AgentTests(PeerTest):
    def test_sync_and_shutdown(self):
        client, server = socket.socketpair()
        self.addCleanup(client.close)

        def reply(sock):
            file = sock.makefile("rb")
            sync = json.loads(file.readline()[1:])
            nonce = sync["arguments"]["id"]
            fragmented(sock, b"old\xfftruncated\xff" +
                       json.dumps({"return": nonce}).encode() + b"\n")
            self.assertEqual(json.loads(file.readline())["execute"], "guest-ping")
            fragmented(sock, b'{"return":{}}\r\n')
            request = json.loads(file.readline())
            self.assertEqual(request, {"execute":"guest-shutdown", "arguments":{"mode":"reboot"}})
            file.close()

        peer = self.peer(reply, server)
        agent = GuestAgent(client)
        agent.synchronize()
        self.assertEqual(agent.command("guest-ping"), {})
        self.assertEqual(agent.shutdown("reboot"), {"requested": "reboot"})
        self.finish_peer(peer)

    def test_shutdown_error(self):
        client, server = socket.socketpair()
        self.addCleanup(client.close)

        def reply(sock):
            file = sock.makefile("rb")
            self.assertEqual(json.loads(file.readline())["execute"], "guest-shutdown")
            sock.sendall(b'{"error":{"class":"GenericError","desc":"disabled"}}\n')
            file.close()

        peer = self.peer(reply, server)
        with self.assertRaisesRegex(AgentError, "disabled"):
            GuestAgent(client).shutdown("powerdown")
        self.finish_peer(peer)


class ViewerTests(unittest.TestCase):
    def test_quick_launch(self):
        from dataclasses import replace
        from unittest.mock import patch
        from PyQt6.QtTest import QTest
        from vmcenter import QApplication, Guest, Qt, QuickLaunch, VMCenter

        self.app = QApplication.instance() or QApplication([])
        dev = Guest("profile/dev", "Debian", "dev", {}, (), (), False)
        live = Guest("profile/desk", "Zeta", "desk", {"console": "managed"},
                     (), (), True, "running", True)
        for item in (replace(dev, devices=("pci0:0:1:0",)), replace(dev, jails=("build",)),
                     replace(dev, managed=True), replace(live, phase="recovering")):
            self.assertEqual(item.quick_action, "Review")
        dialog = QuickLaunch([dev, live])
        dialog.show()
        self.assertEqual(dialog.open_button.text(), "Open display")
        QTest.keyClick(dialog.search, Qt.Key.Key_Down)
        self.assertEqual(dialog.open_button.text(), "Start")
        dialog.search.setText("missing")
        self.assertFalse(dialog.open_button.isEnabled())
        dialog.search.setText("DEV")
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        self.assertEqual(dialog.choice, dev)
        self.assertFalse(dialog.isVisible())
        with patch.object(VMCenter, "refresh_metrics"), patch.object(VMCenter, "action") as launch:
            for current in (replace(dev, devices=("pci0:0:1:0",)), dev):
                window = VMCenter("dev", lambda: [current], start=True, expected_guest=dev)
                self.app.processEvents()
                window.close()
                self.assertEqual(launch.call_count, int(current == dev))
            launch.assert_called_once_with("vm-start")

    def test_linuxbox_exchange(self):
        from unittest.mock import patch
        from vmcenter import (QApplication, QComboBox, QDialog, Guest, VMCenter,
                              LINUXBOX, exchange_profiles)

        class Window(VMCenter):
            def refresh_metrics(self):
                pass

        self.app = QApplication.instance() or QApplication([])
        guest = Guest("profile/gaming", "cachyos", "gaming", {}, (), (), True)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
            directory = Path(tmp) / "linuxbox/profiles"
            directory.mkdir(parents=True)
            data = dict(backend="vm", target="games", user="gamer", start_profile="gaming")
            account = directory / "games.json"
            account.write_text(json.dumps(data))
            (directory / "work.json").write_text(json.dumps(dict(data, start_profile="work")))
            (directory / "jail.json").write_text(json.dumps(dict(data, backend="jail")))
            self.assertEqual(exchange_profiles(guest), {"games": "gamer@games"})
            window = Window("gaming", discovery=lambda: [guest])

            def accept(dialog):
                profiles, actions, display = dialog.findChildren(QComboBox)
                self.assertEqual(profiles.count(), 1)
                self.assertFalse(display.isEnabled())
                actions.setCurrentIndex(2)
                self.assertTrue(display.isEnabled())
                return QDialog.DialogCode.Accepted

            def changed(dialog):
                account.unlink()
                return accept(dialog)

            try:
                with patch.object(window, "start_operation") as start:
                    with patch.object(QDialog, "exec", accept):
                        window.exchange()
                    start.assert_called_once_with("LinuxBox transfer", guest, LINUXBOX,
                                                  ["clipboard", "games", "to-guest",
                                                   "--guest-display", "wayland-0"])
                    start.reset_mock()
                    with patch.object(QDialog, "exec", changed):
                        window.exchange()
                    start.assert_not_called()
            finally:
                window.close()

    def test_automatic_shared_display(self):
        from unittest.mock import patch
        from rfbclient import Frame, Status
        from sharedframe import SharedStatus
        from vmcenter import QApplication, Guest, VMCenter

        class Console:
            def __init__(self, *args, **kwargs):
                self.stopped = False
                self.input_mode = False
                self.points = []

            def start(self):
                pass

            def stop(self):
                self.stopped = True

            def input_only(self):
                self.input_mode = True

            def resume_display(self):
                self.input_mode = False

            def pointer_scaled(self, *args, **kwargs):
                self.points.append(args)

            def snapshot(self):
                return Status(True, "", 0, 0, None)

            def is_alive(self):
                return not self.stopped

        class Shared(Console):
            def __init__(self, *args):
                super().__init__()
                self.frame = Frame(2, 2, b"\x00\x00\xff\xff" * 4)
                self.connected = True

            def snapshot(self):
                frame, self.frame = self.frame, None
                return SharedStatus(self.connected, "", 1, 16, frame, 0, 0)

        class Window(VMCenter):
            def refresh_metrics(self):
                pass

        self.app = QApplication.instance() or QApplication([])
        for source in ("ivshmem", "gpu"):
            with self.subTest(source=source):
                guest = Guest("profile/gaming", "cachyos", "gaming",
                              {"console": "managed", "shared_view": "managed",
                               "shared_device": source, "shared_size": str(64 * 1024 ** 2)},
                              (), (), True, "running", True, Path("/tmp/console.sock"))
                with patch("vmcenter.ConsoleSession", Console), patch("vmcenter.SharedFrameSession", Shared), \
                        patch("vmcenter.shared_endpoint", return_value=Path("/tmp/shared")) as endpoint:
                    window = Window("gaming", discovery=lambda: [guest])
                    firmware = window.session
                    self.assertIsInstance(firmware, Console)
                    self.assertFalse(window.shared_mode)
                    window.display_update()
                    endpoint.assert_called_with("cachyos", source)
                    self.assertEqual(firmware.stopped, source == "ivshmem")
                    self.assertTrue(window.shared_mode)
                    self.assertEqual(window.canvas.image.width(), 2)
                    self.assertEqual(window.cad_button.isEnabled(), source == "gpu")
                    if source == "gpu":
                        self.assertTrue(firmware.input_mode)
                        window.canvas.send_pointer(1, 0, 1)
                        self.assertEqual(firmware.points, [(1, 0, 2, 2, 1)])
                        scanout = window.session
                        scanout.connected = False
                        window.display_update()
                        self.assertIs(window.session, firmware)
                        self.assertFalse(firmware.input_mode)
                        self.assertIs(window.shared_probe, scanout)
                        scanout.connected = True
                        scanout.frame = Frame(2, 2, b"\x33" * 16)
                        window.display_update()
                        self.assertIs(window.session, scanout)
                        self.assertTrue(firmware.input_mode)
                    window.close()
                    self.assertTrue(firmware.stopped)

                    if source == "gpu":
                        manager_guest = Guest("vm/cachyos", "cachyos", None,
                                              {**guest.settings, "manager": "vm-bhyve"},
                                              (), (), True, "running", True,
                                              Path("/tmp/console.sock"))
                        viewer = Window(discovery=lambda: [manager_guest, guest], view_vm="cachyos")
                        self.assertTrue(viewer.sidebar.isHidden())
                        self.assertTrue(viewer.lifecycle.isHidden())
                        self.assertIsNotNone(viewer.session)
                        viewer.close()

    def test_grid_fits_work_area(self):
        from vmcenter import QRect, tile_rects
        for width, height in ((1920, 1080), (2560, 1440), (3840, 2160),
                              (7680, 4320), (1080, 1920)):
            area = QRect(-width, 40, width, height - 120)
            self.assertEqual(tile_rects(area, 0), [])
            for n in range(1, 7):
                with self.subTest(size=(width, height), count=n):
                    rects = tile_rects(area, n)
                    self.assertEqual(len(rects), n)
                    for i, rect in enumerate(rects):
                        self.assertTrue(area.contains(rect))
                        self.assertGreaterEqual(rect.width(), 400)
                        self.assertGreaterEqual(rect.height(), 280)
                        self.assertFalse(any(other.intersects(rect) for other in rects[:i]))
                    if n == 2:
                        self.assertEqual(rects[0].y() == rects[1].y(), width > height)

    def test_workspace_reuse_release_and_recovery(self):
        from dataclasses import replace
        from unittest.mock import Mock, patch
        from rfbclient import Status
        from vmcenter import QApplication, DisplayWorkspace, Guest, apply_theme

        self.app = QApplication.instance() or QApplication([])
        apply_theme(self.app)
        first = Guest("vm/one", "one", None, {"console": "managed"}, (), (), True,
                      "running", True, Path("/one"))
        other = replace(first, key="vm/two", vm="two", endpoint=Path("/two"))
        guests = [first, other, replace(first, key="vm/three", vm="three", managed=False),
                  replace(first, key="vm/four", vm="four", phase="recovering"),
                  replace(first, key="vm/five", vm="five", settings={}),
                  replace(first, key="vm/six", vm="six", present=False)]
        inventory = Mock(return_value=guests)
        workspace = DisplayWorkspace(inventory)
        def reader(*args):
            session = Mock()
            session.snapshot.return_value = Status(True, "", 0, 0, None)
            return session

        with patch("vmcenter.ConsoleSession", side_effect=reader) as consoles:
            try:
                self.assertFalse(workspace.display("../invalid"))
                self.assertTrue(workspace.display(""))
                self.assertEqual(list(workspace.windows), ["one", "two"])
                a, b = workspace.windows.values()
                for view in (a, b):
                    self.assertFalse(view.refresh_timer.isActive())
                    self.assertFalse(view.metrics_timer.isActive())
                    self.assertTrue(view.display_timer.isActive())
                    self.assertTrue(view.header.isHidden())
                    self.assertTrue(view.tabs.tabBar().isHidden())
                    view.display_menu()
                    self.assertTrue(view.options.menu().actions())
                inventory.reset_mock()
                workspace.refresh()
                inventory.assert_called_once_with()
                session, sibling = a.session, b.session
                # Delivery must work before the heartbeat and on the Qt thread.
                a.display_timer.stop()
                session.snapshot.reset_mock()
                worker = threading.Thread(target=session.frame_ready, args=(session,))
                worker.start()
                worker.join(2)
                session.snapshot.assert_not_called()
                self.app.processEvents()
                session.snapshot.assert_called_once_with()
                a.display_timer.start()
                workspace.display("one")
                workspace.display("")
                self.assertIs(workspace.windows["one"], a)
                self.assertEqual(consoles.call_count, 2)
                a.canvas.pressed[1] = 97
                a.canvas.button_mask = 1
                a.tabs.setCurrentIndex(1)
                session.input_only.assert_called_once()
                session.key.assert_called_once_with(97, False)
                session.pointer.assert_called_once_with(0, 0, 0, motion=False)
                self.assertFalse(a.display_timer.isActive())
                self.assertTrue(b.display_timer.isActive())
                a.tabs.setCurrentIndex(0)
                session.resume_display.assert_called_once()
                a.fullscreen()
                a.fullscreen()
                self.assertTrue(a.lifecycle.isHidden())
                self.assertTrue(a.header.isHidden())
                guests[0] = replace(first, phase="recovering")
                workspace.refresh()
                session.stop.assert_called_once()
                self.assertIsNone(a.session)
                self.assertFalse(a.display_timer.isActive())
                self.assertIs(b.session, sibling)
                guests[0] = first
                workspace.refresh()
                self.assertIsNot(a.session, session)
                with patch.object(a, "display_update") as update:
                    a.frame_available(session)
                    update.assert_not_called()
                    a.frame_available(a.session)
                    update.assert_called_once_with()
                self.assertEqual(consoles.call_count, 3)
                a.close()
                self.assertEqual(list(workspace.windows), ["two"])
                sibling.stop.assert_not_called()
                self.assertIs(b.canvas.session, sibling)
            finally:
                workspace.timer.stop()
                for window in list(workspace.windows.values()):
                    window.close()

    def test_stream_arguments(self):
        from vmcenter import stream_args
        args = stream_args("192.168.50.10", "Desktop", "3840x2160", 120, 100,
                           "HEVC", "hardware", True, True, "fullscreen")
        self.assertEqual(args[:3], ["stream", "192.168.50.10", "Desktop"])
        self.assertEqual(args[args.index("--bitrate") + 1], "100000")
        self.assertIn("--hdr", args)
        self.assertIn("--capture-system-keys", args)
        with self.assertRaises(ValueError):
            stream_args("--help", "Desktop", "1920x1080", 60, 50,
                        "auto", "auto", False, True, "fullscreen")

    def test_shutdown_and_device_recovery(self):
        from dataclasses import replace
        from unittest.mock import patch
        from vmcenter import (QApplication, QProcess, VMCenter, Guest)

        self.app = QApplication.instance() or QApplication([])
        running = Guest("profile/dev", "debian", "dev",
                        {"console": "managed", "agent": "managed"},
                        ("0:1:0:0 nvidia",), (), True, "running", True)
        sibling = replace(running, key="profile/work", vm="fedora", profile="work")
        current = [running, sibling]
        with patch.object(VMCenter, "refresh_metrics"):
            window = VMCenter("dev", discovery=lambda: list(current))
        self.addCleanup(window.close)
        for action in ("shutdown", "vm-stop"):
            with self.subTest(action=action):
                current[0] = running
                window.refresh()
                self.assertTrue(window.shutdown_button.isEnabled())
                window.admin_action = action
                window.admin_guest = running
                window.admin_finished(0, QProcess.ExitStatus.NormalExit)
                self.assertEqual(window.guest_status.text(), "Stopping")
                self.assertFalse(window.shutdown_button.isEnabled())
                self.assertFalse(window.reboot_button.isEnabled())
                self.assertTrue(window.force_stop_button.isEnabled())
                window.guest_list.setCurrentRow(1)
                self.assertTrue(window.shutdown_button.isEnabled())
                self.assertEqual(window.guest_status.text(), "Running")
                window.guest_list.setCurrentRow(0)
                current[0] = replace(running, present=False, phase="recovering")
                window.refresh()
                self.assertEqual(window.guest_status.text(), "Recovering")
                self.assertEqual(window.stage.text(), "RECOVERING")
                self.assertTrue(window.recover_button.isEnabled())
                self.assertFalse(window.start_button.isEnabled())
                self.assertFalse(window.force_stop_button.isEnabled())
                self.assertFalse(window.stopping)
                current[0] = replace(running, present=False, managed=False, phase="")
                window.refresh()
                self.assertEqual(window.guest_status.text(), "Stopped")
                self.assertTrue(window.start_button.isEnabled())

    def test_force_stop_rechecks_guest_after_confirmation(self):
        from dataclasses import replace
        from unittest.mock import patch
        from vmcenter import QApplication, Guest, QMessageBox, VMCenter

        self.app = QApplication.instance() or QApplication([])
        running = Guest("profile/dev", "debian", "dev", {}, (), (), True, "running", True)
        current = [running]
        with patch.object(VMCenter, "refresh_metrics"):
            window = VMCenter("dev", discovery=lambda: list(current))
        self.addCleanup(window.close)

        def confirm(*args, **kwargs):
            # The runner released the VM while the modal question was open.
            current[0] = replace(running, present=False, phase="recovering")
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "question", side_effect=confirm), \
                patch.object(window, "start_operation") as start:
            window.force_stop_button.click()
            start.assert_not_called()
            self.assertEqual(window.guest_status.text(), "Recovering")
            self.assertFalse(window.force_stop_button.isEnabled())

    def test_profile_selection_beats_colliding_vm_name(self):
        from unittest.mock import patch
        from vmcenter import QApplication, Guest, VMCenter

        self.app = QApplication.instance() or QApplication([])
        target = Guest("profile/dev", "debian", "dev", {}, (), (), False)
        unrelated = Guest("vm/dev", "dev", None, {}, (), (), True)
        for expected in (None, target, unrelated):
            with self.subTest(expected=expected), patch.object(VMCenter, "refresh_metrics"):
                window = VMCenter("dev", discovery=lambda: [target, unrelated],
                                  expected_guest=expected)
                self.addCleanup(window.close)
                self.assertEqual(window.current_guest(), expected or target)

    def test_pending_requests_do_not_follow_a_replaced_profile(self):
        from dataclasses import replace
        from unittest.mock import patch
        from vmcenter import QApplication, Guest, QProcess, VMCenter

        self.app = QApplication.instance() or QApplication([])
        first = Guest("profile/dev", "debian", "dev", {"agent": "managed"}, (), (), True,
                      "running", True)
        replacement = replace(first, vm="fedora")
        current = [first]
        with patch.object(VMCenter, "refresh_metrics"):
            window = VMCenter("dev", discovery=lambda: list(current))
        self.addCleanup(window.close)
        for changed_during_auth in (True, False):
            current[0] = first
            window.refresh()
            window.admin_action = "shutdown"
            window.admin_guest = first
            if changed_during_auth:
                current[0] = replacement
                window.refresh()
            window.admin_finished(0, QProcess.ExitStatus.NormalExit)
            current[0] = replacement
            window.refresh()
            self.assertFalse(window.stopping)
            self.assertEqual(window.guest_title.text(), "fedora")
            self.assertEqual(window.guest_status.text(), "Running")
            self.assertTrue(window.shutdown_button.isEnabled())
        current[0] = replace(first, phase="recovering")
        window.refresh()
        self.assertFalse(window.shutdown_button.isEnabled())
        self.assertFalse(window.reboot_button.isEnabled())
        self.assertFalse(window.stop_button.isEnabled())
        self.assertFalse(window.force_stop_button.isEnabled())
        self.assertFalse(window.recover_button.isEnabled())

    def test_failed_quick_launch_does_not_open_a_future_guest(self):
        from dataclasses import replace
        from unittest.mock import Mock, patch
        from vmcenter import QApplication, Guest, VMCenter

        self.app = QApplication.instance() or QApplication([])
        guest = Guest("profile/dev", "debian", "dev", {"console": "managed"}, (), (), False)
        current = [guest]
        with patch.object(VMCenter, "refresh_metrics"):
            window = VMCenter("dev", discovery=lambda: list(current))
        self.addCleanup(window.close)
        window.store = Mock()
        window.open_after_start = guest
        window.launches[guest.key] = time.monotonic() - 1
        window.refresh()
        self.assertFalse(window.launches)
        self.assertIsNone(window.open_after_start)
        self.assertIn("Open Log", window.activity.text())
        with patch("vmcenter.QProcess.startDetached") as detached:
            current[0] = replace(guest, present=True, managed=True, phase="running")
            window.refresh()
            detached.assert_not_called()

    def test_stop_and_force_stop(self):
        from dataclasses import replace
        from unittest.mock import patch
        from vmcenter import (ADMIN, PKEXEC, QApplication, QMessageBox, QProcess,
                              VMCenter, Guest, apply_theme)

        class Window(VMCenter):
            def refresh_metrics(self):
                pass

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        running = Guest("profile/dev", "dev", "dev",
                        {"console": "managed", "agent": "managed"},
                        (), (), True, "running", True)
        current = [running]
        window = Window("dev", discovery=lambda: list(current))
        try:
            self.assertTrue(window.stop_button.isEnabled())
            self.assertTrue(window.force_stop_button.isEnabled())
            with patch.object(window, "start_operation") as start:
                window.stop_button.click()
                start.assert_called_once_with(
                    "vm-stop", running, PKEXEC,
                    ["--disable-internal-agent", ADMIN, "vm-stop", "dev", "graceful"])
                start.reset_mock()
                with patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.No) as ask:
                    window.force_stop_button.click()
                    self.assertEqual(ask.call_args.kwargs["defaultButton"],
                                     QMessageBox.StandardButton.No)
                    start.assert_not_called()
                with patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.Yes):
                    window.force_stop_button.click()
                    start.assert_called_once_with(
                        "vm-force-stop", running, PKEXEC,
                        ["--disable-internal-agent", ADMIN, "vm-stop", "dev", "force"])

            self.want_console = True
            launched = time.monotonic() + 999
            window.launches[running.key] = launched
            class Session:
                stopped = False

                def stop(self):
                    self.stopped = True

            session = Session()
            window.session = session
            window.admin_action = "vm-stop"
            window.admin_guest = running
            window.admin_finished(0, QProcess.ExitStatus.NormalExit)
            self.assertTrue(session.stopped)
            self.assertFalse(window.want_console)
            self.assertNotIn(running.key, window.launches)
            self.assertIn("Stop requested for dev", window.activity.text())
            self.assertEqual(window.guest_status.text(), "Stopping")
            self.assertFalse(window.stop_button.isEnabled())
            self.assertTrue(window.force_stop_button.isEnabled())
            self.assertFalse(window.start_button.isEnabled())
            self.assertFalse(window.shutdown_button.isEnabled())
            self.assertFalse(window.reboot_button.isEnabled())
            self.assertFalse(window.info_button.isEnabled())
            self.assertFalse(window.recover_button.isEnabled())

            current[:] = [replace(running, present=False, managed=False, phase="")]
            window.refresh()
            self.assertEqual(window.guest_status.text(), "Stopped")
            self.assertNotIn(running.key, window.stopping)
            self.assertTrue(window.start_button.isEnabled())
            self.assertFalse(window.stop_button.isEnabled())
            self.assertFalse(window.force_stop_button.isEnabled())
            self.assertIn("dev · Stopped", window.activity.text())

            current[:] = [running]
            window.refresh()
            window.launches[running.key] = time.monotonic() + 999
            window.open_after_start = running
            window.admin_action = "vm-force-stop"
            window.admin_guest = running
            window.admin_finished(0, QProcess.ExitStatus.NormalExit)
            self.assertIn("Force stop requested for dev", window.activity.text())
            self.assertIsNone(window.open_after_start)
            self.assertNotIn(running.key, window.launches)
            self.assertFalse(window.stop_button.isEnabled())
            self.assertTrue(window.force_stop_button.isEnabled())

            window.admin_action = "vm-stop"
            window.admin_guest = running
            window.admin_output = bytearray(b"busy")
            window.admin_finished(1, QProcess.ExitStatus.NormalExit)
            self.assertNotIn(running.key, window.stopping)
            self.assertEqual(window.guest_status.text(), "Running")
            self.assertIn("operation failed", window.activity.text())
            self.assertEqual(window.output.toPlainText(), "busy")
            self.assertTrue(window.stop_button.isEnabled())

            window.admin_action = "vm-stop"
            window.admin_guest = running
            window.admin_finished(0, QProcess.ExitStatus.NormalExit)
            self.assertIn(running.key, window.stopping)
            window.admin_action = "vm-force-stop"
            window.admin_guest = running
            window.admin_failed(QProcess.ProcessError.FailedToStart)
            self.assertNotIn(running.key, window.stopping)
            self.assertTrue(window.stop_button.isEnabled())

            window.admin_action = "vm-stop"
            window.admin_guest = running
            window.admin_finished(0, QProcess.ExitStatus.NormalExit)
            window.stopping[running.key] = time.monotonic() - 1
            window.refresh()
            self.assertNotIn(running.key, window.stopping)
            self.assertIn("stop timeout", window.activity.text())
            self.assertTrue(window.stop_button.isEnabled())

            plain = Guest("vm/cachyos", "cachyos", None, {}, (), (), True,
                          "running", True)
            window.discovery = lambda: [plain]
            window.refresh()
            self.assertTrue(window.stop_button.isEnabled())
            with patch.object(window, "start_operation") as start:
                window.stop_button.click()
                start.assert_called_once_with(
                    "vm-stop", plain, PKEXEC,
                    ["--disable-internal-agent", ADMIN, "vm-stop", "cachyos", "graceful"])
        finally:
            window.close()

    def test_inventory_and_selection(self):
        from unittest.mock import patch
        from vmcenter import QApplication, VMCenter, discover_guests, apply_theme
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profiles, vmm, views = (root / part for part in ("profiles", "vmm", "view"))
            for directory in (profiles, vmm, views):
                directory.mkdir()
            (profiles / "gaming.profile").write_text("vm=cachyos\nagent=managed\n")
            (profiles / "dev.profile").write_text("vm=fedora\nconsole=managed\n")
            (profiles / "empty.profile").touch()
            (profiles / "broken.profile").write_bytes(b"vm=bad\xff")
            (vmm / "cachyos").touch()
            guests = discover_guests(profiles, views, vmm)
            self.assertEqual({g.vm for g in guests}, {"cachyos", "fedora"})
            self.assertTrue(next(g for g in guests if g.vm == "cachyos").present)

            class Window(VMCenter):
                def refresh_metrics(self):
                    pass

            app = QApplication.instance() or QApplication([])
            apply_theme(app)
            window = Window("gaming", discovery=lambda: guests)
            self.assertEqual(window.selected, "profile/gaming")
            window.refresh()
            self.assertEqual(window.selected, "profile/gaming")
            self.assertFalse(window.start_button.isEnabled())
            (profiles / "monitors").mkdir()
            (profiles / "monitors/cachyos.json").touch()
            (root / "deb.conf").touch()
            with patch("vmcenter.JAIL_ROOT", root), patch("vmcenter.PROFILE_ROOT", profiles), \
                    patch.object(window, "jail_stats") as stats, \
                    patch.object(window, "start_operation") as start:
                window.refresh()
                self.assertTrue(window.guest_input.isEnabled())
                window.guest_input.click()
                self.assertEqual(start.call_args.args[-1][-3:], ["monitor", "cachyos", "guest"])
                stats.readAllStandardOutput.return_value = b'jid=3 name="external"\n'
                window.jails_finished(0, None)
                window.jail_list.setCurrentRow(1)
                self.assertFalse(window.toggle_jail.isEnabled())
                window.jail_list.setCurrentRow(0)
                window.toggle_jail.click()
                self.assertEqual(start.call_args.args[-1][-3:], ["jail", "start", "deb"])
                stats.readAllStandardOutput.return_value = b'jid=7 name="deb"\n'
                window.jails_finished(0, None)
                self.assertEqual(window.jail_selection(), ("deb", "7", True))
                self.assertEqual(window.toggle_jail.text(), "Stop")
                # Preserve selection and item identity between identical samples.
                before = window.jail_list.currentItem()
                window.jails_finished(0, None)
                self.assertIs(window.jail_list.currentItem(), before)
                from PyQt6.QtCore import QProcess
                window.jails_error(QProcess.ProcessError.FailedToStart)
                self.assertFalse(window.toggle_jail.isEnabled())
                self.assertIsNone(window.jail_selection())
                window.jails_finished(0, None)
                window.jail_list.setCurrentRow(0)
                from vmcenter import QMessageBox

                def reassign(*args, **kwargs):
                    stats.readAllStandardOutput.return_value = b'jid=8 name="deb"\n'
                    window.jails_finished(0, None)
                    return QMessageBox.StandardButton.Yes

                start.reset_mock()
                with patch.object(QMessageBox, "question", side_effect=reassign):
                    window.toggle_jail.click()
                    start.assert_not_called()
                    self.assertEqual(window.jail_selection(), ("deb", "8", True))
                window.jails_finished(1, None)
                self.assertFalse(window.toggle_jail.isEnabled())
            window.close()


if __name__ == "__main__":
    unittest.main()
