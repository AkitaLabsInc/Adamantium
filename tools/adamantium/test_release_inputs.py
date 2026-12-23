# SPDX-License-Identifier: BSD-2-Clause
"""Input-lock checks, including trust, drift and a genuine merge conflict."""

import hashlib
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

import backport_plan
import release_inputs as lock


class Artifacts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_modified_input_and_link_rejected(self):
        (self.root / "snapshot").write_bytes(b"verified")
        records = lock.file_records(self.root, ["snapshot"])
        lock.verify_files(self.root, records)
        (self.root / "snapshot").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            lock.verify_files(self.root, records)
        (self.root / "linked").symlink_to(self.root / "snapshot")
        with self.assertRaisesRegex(ValueError, "linked input"):
            lock.file_records(self.root, ["linked"])
        with self.assertRaisesRegex(ValueError, "invalid input"):
            lock.file_records(self.root, ["../snapshot"])

    def test_catalogue_signature_tied_to_release_key(self):
        key = self.root / "private.pem"
        public = self.root / "pub.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", str(key)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public)],
                       check=True, stdout=subprocess.DEVNULL)
        data = b'{"name":"fixture","version":"1"}\n'
        signature = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", str(key)],
            input=hashlib.sha256(data).hexdigest().encode())
        path = self.root / "catalogue.pkg"

        def write_archive(content):
            with tarfile.open(path, "w") as archive:
                for name, payload in (("packagesite.yaml", content),
                                      ("packagesite.yaml.pub", public.read_bytes()),
                                      ("packagesite.yaml.sig", signature)):
                    member = tarfile.TarInfo(name)
                    member.size = len(payload)
                    archive.addfile(member, io.BytesIO(payload))

        write_archive(data)
        fingerprint = hashlib.sha256(public.read_bytes()).hexdigest()
        self.assertEqual(lock.authenticated_member(path, "packagesite.yaml", {fingerprint}),
                         (data, fingerprint))
        with self.assertRaisesRegex(ValueError, "untrusted"):
            lock.authenticated_member(path, "packagesite.yaml", {"0" * 64})
        write_archive(data.replace(b"1", b"2"))
        with self.assertRaisesRegex(ValueError, "signature failed"):
            lock.authenticated_member(path, "packagesite.yaml", {fingerprint})

    def test_catalogue_ambiguity_reported(self):
        first = {"name": "openssl", "version": "1"}
        second = {"name": "openssl", "version": "2"}
        packages, ambiguous = lock.indexed_packages([first, second, {"name": "fixture"}])
        self.assertEqual(ambiguous, {"openssl"})
        self.assertIn("fixture", packages)


class GitFixtures(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.command("init", "-q")
        self.command("config", "user.name", "Fixture")
        self.command("config", "user.email", "fixture@example.invalid")
        (self.root / "device.c").write_text("upstream\n")
        self.command("add", ".")
        self.command("commit", "-qm", "upstream test")
        self.upstream = self.command("rev-parse", "HEAD").strip()

    def command(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root,
                                       stderr=subprocess.DEVNULL, text=True)

    def test_worker_rejects_wrong_revision_and_dirty_source(self):
        expected = lock.pin(self.root, self.upstream)
        lock.check_checkout(self.root, expected, False)
        (self.root / "device.c").write_text("local edit\n")
        with self.assertRaisesRegex(ValueError, "local modifications"):
            lock.check_checkout(self.root, expected, False)
        self.command("add", ".")
        self.command("commit", "-qm", "different revision")
        with self.assertRaisesRegex(ValueError, "different Git revision"):
            lock.check_checkout(self.root, expected, False)

    def test_three_way_diagnosis_preserves_working_tree(self):
        (self.root / "device.c").write_text("development device changes\n")
        (self.root / "new-file").write_bytes(b"\x00\xff\x01")
        self.command("add", ".")
        self.command("commit", "-qm", "development changes")
        development = self.command("rev-parse", "HEAD").strip()
        self.command("checkout", "--quiet", "--detach", self.upstream)
        (self.root / "device.c").write_text("supported release changes\n")
        self.command("add", ".")
        self.command("commit", "-qm", "release changes")
        release = self.command("rev-parse", "HEAD").strip()
        index = (self.root / ".git/index").read_bytes()
        report = backport_plan.report(self.root, release, self.upstream, development)
        self.assertEqual(report["merge"]["exit_code"], 1)
        self.assertEqual(report["merge"]["conflicts"], ["device.c"])
        self.assertEqual(report["fork_paths"], 2)
        self.assertEqual(len(report["patches"]), 1)
        self.assertEqual((self.root / "device.c").read_text(), "supported release changes\n")
        self.assertEqual((self.root / ".git/index").read_bytes(), index)
        self.assertEqual(self.command("rev-parse", "HEAD").strip(), release)
        self.assertEqual(self.command("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
