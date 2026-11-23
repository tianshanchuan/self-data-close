"""dbt 用例目录 / 停用规则 / 结果解析：python3 -m unittest tests/dbt_cases_test.py"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import _dbt_cases as c  # noqa: E402


class Catalog(unittest.TestCase):
    def test_builtin_singular_present_and_scoped(self):
        cs = c.singular_cases()
        ids = {x["id"] for x in cs}
        self.assertIn("assert_split_share_sums_100", ids)
        self.assertTrue(all(x["origin"] == "builtin" for x in cs if not x["path"].startswith(os.path.join("dbt", "tests", "custom"))))
        self.assertTrue(next(x for x in cs if x["id"] == "assert_split_share_sums_100")["scoped"])

    def test_versions_stable_and_suite_changes_with_content(self):
        cs = c.all_cases()
        v1 = c.suite_version(cs)
        self.assertEqual(v1, c.suite_version(c.all_cases()))
        cs[0] = dict(cs[0], version="deadbeef0000")
        self.assertNotEqual(v1, c.suite_version(cs))

    def test_builtin_in_disabled_list_is_illegal(self):
        cs = [{"id": "assert_a", "origin": "builtin", "enabled": False}, {"id": "custom_b", "origin": "custom", "enabled": False}, {"id": "custom_c", "origin": "custom", "enabled": True}]
        ex, illegal = c.exclude_args(cs)
        self.assertEqual(ex, ["custom_b"])
        self.assertEqual(illegal, ["assert_a"])

    def test_parse_results(self):
        rr = {"results": [{"unique_id": "test.selfdata.assert_x", "status": "fail", "failures": 3, "execution_time": 0.42, "compiled_code": "select 1"},
                          {"unique_id": "model.selfdata.m", "status": "success"}]}
        out = c.parse_results(rr, {"nodes": {"test.selfdata.assert_x": {"name": "assert_x"}}})
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["id"], out[0]["status"], out[0]["failures"]), ("assert_x", "fail", 3))

    def test_generic_scoped_flag_from_manifest(self):
        m = {"nodes": {"test.selfdata.nn": {"resource_type": "test", "name": "source_not_null_x", "test_metadata": {"name": "not_null", "kwargs": {"column_name": "image_id"}},
                                            "sources": [["iceberg_raw", "dataset_manifest"]], "column_name": "image_id", "config": {"where": "dataset_node = 'dataset.coco' and dataset_version = 9"}}}}
        g = c.generic_cases(m)[0]
        self.assertTrue(g["scoped"])
        self.assertEqual(g["targets"], ["iceberg_raw.dataset_manifest.image_id"])


if __name__ == "__main__":
    unittest.main()
