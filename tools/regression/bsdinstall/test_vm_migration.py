# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the guest migration probe over a single loopback TCP connection."""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch


EXAMPLE = Path(__file__).resolve().parents[3] / "share/examples/bhyve/vmmigrate_test.py"
spec = importlib.util.spec_from_file_location("vmmigrate_test", EXAMPLE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class MigrationProbe(unittest.TestCase):
    def setUp(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.settimeout(3)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.address = self.listener.getsockname()

    def connect(self):
        conn = socket.create_connection(self.address, timeout=3)
        self.addCleanup(conn.close)
        return conn

    def test_guest_and_observer(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(output):
            with patch.object(probe.os, "fsync", wraps=os.fsync) as sync:
                result = self.pool.submit(probe.observe, self.listener, 0.1, 3, 3)
                status = probe.main(["guest", "--observer", self.address[0],
                                     "--port", str(self.address[1]),
                                     "--directory", folder, "--timeout", "3"])
                self.assertEqual(status, 0)
                report = result.result(timeout=4)
            self.assertEqual(sync.call_count, 2)
            self.assertIn("heartbeats=2", report)
            self.assertIn("max_gap=", report)
            self.assertIn("guest file verified and removed", output.getvalue())
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_lost_connection(self):
        result = self.pool.submit(probe.observe, self.listener, 1, 1, 2)
        conn = self.connect()
        conn.sendall(probe.FRAME.pack(b"H", 1))
        self.assertEqual(probe.receive(conn, 2), (b"A", 1))
        conn.close()
        with self.assertRaisesRegex(ConnectionError, "closed"):
            result.result(timeout=3)
        self.assertEqual(self.listener.fileno(), -1)

    def test_skipped_sequence(self):
        result = self.pool.submit(probe.observe, self.listener, 1, 1, 2)
        conn = self.connect()
        conn.sendall(probe.FRAME.pack(b"H", 2))
        with self.assertRaisesRegex(ValueError, "expected heartbeat 1"):
            result.result(timeout=3)

    def test_excessive_observer_gap(self):
        result = self.pool.submit(probe.observe, self.listener, 0.01, 0.02, 2)
        conn = self.connect()
        conn.sendall(probe.FRAME.pack(b"H", 1))
        self.assertEqual(probe.receive(conn, 2), (b"A", 1))
        time.sleep(0.05)
        conn.sendall(probe.FRAME.pack(b"H", 2))
        with self.assertRaisesRegex(ValueError, "max_gap"):
            result.result(timeout=3)

    def test_guest_file_changed(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.pool.submit(probe.guest, self.connect(), folder, 2)
            conn, _ = self.listener.accept()
            with conn:
                self.assertEqual(probe.receive(conn, 2), (b"H", 1))
                path, = Path(folder).iterdir()
                path.write_bytes(b"changed")
                conn.sendall(probe.FRAME.pack(b"A", 1))
                with self.assertRaisesRegex(ValueError, "file contents changed"):
                    result.result(timeout=3)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_partial_heartbeat_timeout(self):
        conn = self.connect()
        conn.sendall(b"H")
        with self.assertRaises(socket.timeout):
            probe.observe(self.listener, 1, 1, 0.1)

    def test_wrong_final_record(self):
        result = self.pool.submit(probe.observe, self.listener, 0.01, 2, 2)
        conn = self.connect()
        conn.sendall(probe.FRAME.pack(b"H", 1))
        self.assertEqual(probe.receive(conn, 2), (b"A", 1))
        time.sleep(0.02)
        conn.sendall(probe.FRAME.pack(b"H", 2))
        self.assertEqual(probe.receive(conn, 2), (b"D", 2))
        conn.sendall(probe.FRAME.pack(b"F", 1))
        with self.assertRaisesRegex(ValueError, "final file verification"):
            result.result(timeout=3)

    def test_refuse_wildcard_and_bad_limits(self):
        for address, port, timeout in (("0.0.0.0", "12345", "1"),
                                       ("127.0.0.1", "0", "1"),
                                       ("127.0.0.1", "12345", "nan")):
            with self.subTest(address=address, port=port, timeout=timeout):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    probe.main(["observer", "--bind", address,
                                "--port", port, "--timeout", timeout])


if __name__ == "__main__":
    unittest.main()
