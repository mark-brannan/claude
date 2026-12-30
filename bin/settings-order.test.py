#!/usr/bin/env python3
"""Tests for settings-order, and the check that this repo's settings.json is in order."""
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = str(HERE / "settings-order")
SETTINGS = HERE.parent / "settings.json"


def shuffled(value, rng):
    """value with every object's keys in another order; arrays untouched."""
    if isinstance(value, list):
        return [shuffled(v, rng) for v in value]
    if not isinstance(value, dict):
        return value
    keys = list(value)
    rng.shuffle(keys)
    return {k: shuffled(value[k], rng) for k in keys}


def run(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True)


class SettingsOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.copy = Path(tmp.name) / "settings.json"

    def test_the_repo_settings_are_in_order(self):
        p = run("--check", str(SETTINGS))
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_shuffled_copy_comes_out_byte_identical(self):
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        for seed in range(5):
            self.copy.write_text(json.dumps(shuffled(data, random.Random(seed)), indent=4), encoding="utf-8")
            self.assertEqual(run(str(self.copy)).returncode, 0)
            self.assertEqual(self.copy.read_bytes(), SETTINGS.read_bytes(), f"seed {seed}")

    def test_unlisted_keys_follow_the_listed_ones_alphabetically(self):
        self.copy.write_text('{"zed": 1, "added": 2, "permissions": {"ask": [], "allow": ["b", "a"]}}')
        run(str(self.copy))
        out = json.loads(self.copy.read_text())
        self.assertEqual(list(out), ["permissions", "added", "zed"])
        self.assertEqual(list(out["permissions"]), ["allow", "ask"])
        self.assertEqual(out["permissions"]["allow"], ["b", "a"])

    def test_check_writes_nothing(self):
        self.copy.write_text('{"theme": "auto", "env": {}}')
        self.assertEqual(run("--check", str(self.copy)).returncode, 1)
        self.assertEqual(self.copy.read_text(), '{"theme": "auto", "env": {}}')

    def test_the_mode_is_kept(self):
        self.copy.write_text('{"theme": "auto", "env": {}}')
        os.chmod(self.copy, 0o600)
        run(str(self.copy))
        self.assertEqual(self.copy.stat().st_mode & 0o777, 0o600)

    def test_conflict_markers_and_a_repeated_key_are_left_alone(self):
        for text in ('{\n<<<<<<< ours\n}', '{"env": {"A": "1", "A": "2"}}'):
            self.copy.write_text(text)
            self.assertEqual(run(str(self.copy)).returncode, 2, text)
            self.assertEqual(self.copy.read_text(), text)


if __name__ == "__main__":
    unittest.main()
