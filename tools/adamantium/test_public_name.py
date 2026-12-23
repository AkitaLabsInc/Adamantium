# SPDX-License-Identifier: BSD-2-Clause
"""The public-name processor restores banners and leaves compatibility code."""

import json
from pathlib import Path
import tempfile
import unittest

import public_name


MIN_POLICY = {
    "version": 1,
    "product": "Adamantium",
    "upstream": "FreeBSD",
    "replacements": [{
        "path": "stand/lua/drawer.lua",
        "find": "\"Welcome to FreeBSD\"",
        "replace": "\"Welcome to Adamantium\"",
    }],
    "require": [],
    "protect": [{
        "path": "sys/conf/newvers.sh",
        "text": "TYPE=\"FreeBSD\"",
    }],
    "watch": [{"text": "Welcome to FreeBSD", "allow": []}],
    "scan": ["stand"],
}


class Policy(unittest.TestCase):
    def test_real_tree_matches(self):
        policy = public_name.load_policy()
        self.assertEqual(public_name.check(public_name.ROOT, policy), [])
        self.assertEqual(public_name.rewrite(public_name.ROOT, policy), [])

    def test_boot2_banner_does_not_grow(self):
        policy = public_name.load_policy()
        for rule in policy["replacements"]:
            if rule["path"].endswith("boot2.c"):
                self.assertLessEqual(len(rule["replace"]), len(rule["find"]))
                break
        else:
            self.fail("boot2 banner is not in the policy")

    def test_rejects_kernel_rewrite_and_growing_banner(self):
        policy = json.loads(json.dumps(MIN_POLICY))
        policy["replacements"].append({
            "path": "sys/conf/newvers.sh",
            "find": "TYPE=\"FreeBSD\"",
            "replace": "TYPE=\"Adamantium\"",
        })
        with self.assertRaises(public_name.PolicyError):
            public_name.load_policy(self._write(policy))
        policy["replacements"].pop()
        policy["replacements"][0]["max_growth"] = 0
        policy["replacements"][0]["replace"] = "\"Welcome to Adamantium please\""
        with self.assertRaises(public_name.PolicyError):
            public_name.load_policy(self._write(policy))

    def test_apply_restores_banner_only(self):
        root = self._tree({
            "stand/lua/drawer.lua": 'menu = "Welcome to FreeBSD"\n',
            "stand/other.c": 'printf("Welcome to FreeBSD\\n");\n',
            "sys/conf/newvers.sh": 'TYPE="FreeBSD"\n',
        })
        policy = json.loads(json.dumps(MIN_POLICY))
        self.assertEqual(public_name.rewrite(root, policy), ["stand/lua/drawer.lua"])
        self.assertIn("Welcome to Adamantium",
                      (root / "stand/lua/drawer.lua").read_text())
        self.assertIn("Welcome to FreeBSD", (root / "stand/other.c").read_text())
        findings = public_name.check(root, policy)
        self.assertEqual([item["path"] for item in findings], ["stand/other.c"])
        self.assertEqual(public_name.rewrite(root, policy), [])

    def test_protects_kernel_ostype(self):
        root = self._tree({
            "stand/lua/drawer.lua": 'menu = "Welcome to Adamantium"\n',
            "sys/conf/newvers.sh": 'TYPE="Adamantium"\n',
        })
        findings = public_name.check(root, MIN_POLICY)
        self.assertEqual(findings, [{
            "kind": "protected",
            "path": "sys/conf/newvers.sh",
            "text": "TYPE=\"FreeBSD\"",
        }])
        self.assertEqual(public_name.rewrite(root, MIN_POLICY), [])
        self.assertEqual((root / "sys/conf/newvers.sh").read_text(), 'TYPE="Adamantium"\n')

    def _write(self, policy):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "policy.json"
        path.write_text(json.dumps(policy))
        return path

    def _tree(self, files):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        for relative, text in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return root


if __name__ == "__main__":
    unittest.main()
