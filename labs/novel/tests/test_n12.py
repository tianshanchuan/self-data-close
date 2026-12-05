"""n12 对比：确定性构造 4 组结果，核对锁定的配对 bootstrap 数值（验收页 n12 行）。"""
import json
import os

import pandas as pd

from conftest import run


def make_group(root, group, thresh, n=400, dist="近", ood_thresh=None, ood_n=50):
    d = os.path.join(root, group)
    os.makedirs(d, exist_ok=True)
    rows = [{"sample_id": f"q{i:03d}", "group": group, "split": "test", "mode": "with_state",
             "cell_type": "位置", "cell_dist": dist, "output": "x", "parsed_ok": True,
             "field_correct": i < thresh, "narrative": None, "table_json": None,
             "verdict": None, "over_edit": None} for i in range(n)]
    if ood_thresh is not None:
        rows += [{"sample_id": f"o{i:03d}", "group": group, "split": "ood", "mode": "with_state",
                  "cell_type": "位置", "cell_dist": dist, "output": "x", "parsed_ok": True,
                  "field_correct": i < ood_thresh, "narrative": None, "table_json": None,
                  "verdict": None, "over_edit": None} for i in range(ood_n)]
    pd.DataFrame(rows).to_parquet(os.path.join(d, "generations.parquet"), index=False)
    return d


def test_locked_bootstrap_values(pipe):
    """B0/B1/B2/B3 判对阈值 120/200/240/280，即准确率 0.3/0.5/0.6/0.7。"""
    root = os.path.join(pipe["root"], "cmp")
    dirs = {g: make_group(root, g, t) for g, t in (("B0", 120), ("B1", 200), ("B2", 240), ("B3", 280))}
    out = os.path.join(root, "eval")
    run(["n12_compare.py", "--runs", ",".join(f"{g}={p}" for g, p in dirs.items()),
         "--bootstrap", "1000", "--seed", "0", "--trap-per-cell", "30", "--out", out], env=pipe["env"])
    rep = json.load(open(os.path.join(out, "report.json"), encoding="utf-8"))
    d21, d32, d20 = rep["diffs"]["B2-B1"], rep["diffs"]["B3-B2"], rep["diffs"]["B2-B0"]
    assert abs(d21["diff"] - 0.1) < 1e-9 and abs(d32["diff"] - 0.1) < 1e-9 and abs(d20["diff"] - 0.3) < 1e-9
    # 参考实现锁定的区间（顺序按 sample_id 排序会带来千分位内的差异，容差放到 0.01）
    for got, want in ((d21, (0.0724, 0.1300)), (d32, (0.0700, 0.1300)), (d20, (0.2549, 0.3475))):
        assert abs(got["ci_lo"] - want[0]) < 0.01, (got, want)
        assert abs(got["ci_hi"] - want[1]) < 0.01, (got, want)
    assert rep["win_rate_vs_B2"] is not None
    cells = pd.read_csv(os.path.join(out, "cells.csv"))
    assert set(cells.group) == {"B0", "B1", "B2", "B3"}
    assert not cells.thin.any(), "400 题的格子不该标 thin"
    assert os.path.exists(os.path.join(out, "report.md"))
    # 两次运行结果相同（种子固定）
    rep2 = os.path.join(root, "eval2")
    run(["n12_compare.py", "--runs", ",".join(f"{g}={p}" for g, p in dirs.items()),
         "--bootstrap", "1000", "--seed", "0", "--trap-per-cell", "30", "--out", rep2], env=pipe["env"])
    r2 = json.load(open(os.path.join(rep2, "report.json"), encoding="utf-8"))
    assert r2["diffs"] == rep["diffs"]


def test_thin_cells_flagged(pipe):
    root = os.path.join(pipe["root"], "cmp_thin")
    dirs = {g: make_group(root, g, 5, n=10) for g in ("B0", "B1", "B2", "B3")}
    out = os.path.join(root, "eval")
    run(["n12_compare.py", "--runs", ",".join(f"{g}={p}" for g, p in dirs.items()),
         "--bootstrap", "200", "--seed", "0", "--trap-per-cell", "30", "--out", out], env=pipe["env"])
    cells = pd.read_csv(os.path.join(out, "cells.csv"))
    assert cells.thin.all(), "10 题 < 30，必须标 thin"
    rep = json.load(open(os.path.join(out, "report.json"), encoding="utf-8"))
    assert rep["thin_cells"] == len(cells)


def test_ood_reported_separately(pipe):
    """工作台方案第五节 n12：跨体裁（OOD）结果要单独报告，不能混进主分层表。"""
    root = os.path.join(pipe["root"], "cmp_ood")
    # 主测试集准确率 0.5；OOD 只有 0.2，两者必须分开
    dirs = {g: make_group(root, g, 200, ood_thresh=10, ood_n=50) for g in ("B0", "B1", "B2", "B3")}
    out = os.path.join(root, "eval")
    run(["n12_compare.py", "--runs", ",".join(f"{g}={p}" for g, p in dirs.items()),
         "--bootstrap", "200", "--seed", "0", "--trap-per-cell", "30", "--out", out], env=pipe["env"])
    rep = json.load(open(os.path.join(out, "report.json"), encoding="utf-8"))
    assert set(rep["ood"]) == {"B0", "B1", "B2", "B3"}
    for g in ("B0", "B1", "B2", "B3"):
        assert rep["ood"][g]["n"] == 50
        assert abs(rep["ood"][g]["field_acc"] - 0.2) < 1e-9, rep["ood"][g]
    # 主表（cells.csv）只统计 test，不含 ood 的 50 题
    cells = pd.read_csv(os.path.join(out, "cells.csv"))
    assert cells.n.sum() == 4 * 400, "主分层表不能混入 OOD 样本"
    ood_csv = pd.read_csv(os.path.join(out, "cells_ood.csv"))
    assert ood_csv.n.sum() == 4 * 50
    md = open(os.path.join(out, "report.md"), encoding="utf-8").read()
    assert "跨体裁（OOD）" in md and "通用能力回归" in md
