"""_common 原子写工具：python3 -m unittest tests/common_test.py"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
from _common import write_json_atomic  # noqa: E402


class AtomicWrite(unittest.TestCase):
    def test_creates_dirs_and_writes(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sub", "out.json")
            write_json_atomic(p, {"a": 1})
            with open(p, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 1})

    def test_overwrite_replaces_content(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "out.json")
            write_json_atomic(p, {"a": 1})
            write_json_atomic(p, {"a": 2})
            with open(p, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 2})

    def test_failure_leaves_no_partial_file_or_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "out.json")

            class Unserializable:
                pass

            with self.assertRaises(TypeError):
                write_json_atomic(p, {"x": Unserializable()})
            self.assertFalse(os.path.exists(p))
            self.assertEqual([f for f in os.listdir(d) if f.endswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
