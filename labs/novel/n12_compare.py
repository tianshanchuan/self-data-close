#!/usr/bin/env python3
"""n12 B0~B3 对比与报告。

- 读各组的 generations.parquet，只用 split=test 与 split=ood。
- 分层表 cells.csv：group, mode, cell_type, cell_dist, n, field_acc, ci_lo, ci_hi, narrative_ok,
  conflict_rate, over_edit_rate, thin。n 不足 trap-per-cell 的格子 thin=true（统计力不足）。
- 置信区间：按 sample_id 配对重抽样（同一道题在各组里同时被抽中），取 2.5% 与 97.5% 分位。
- 两组之差（B2-B1、B3-B2、B2-B0）同样用配对重抽样。
- report.json 逐条判定工作台方案页「通过门槛」表；report.md 给人看。

用法：
  python n12_compare.py --runs B0=10_sft/b0,B1=10_sft/b1,B2=10_sft/b2,B3=11_dpo/b3 \
      --bootstrap 1000 --seed 0 [--cpt-run 09_cpt/r1] [--trap-per-cell 30]

退出码：0 成功（结论好坏不影响退出码）；2 输入错误。
"""
import argparse
import csv
import json
import os
import time

import numpy as np
import pandas as pd

import n_env as E
import n_common as C

GROUPS = ["B0", "B1", "B2", "B3"]
DIFFS = [("B2", "B1"), ("B3", "B2"), ("B2", "B0")]


def parse_runs(spec):
    out = {}
    for part in spec.split(","):
        if not part.strip():
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def load_group(path):
    p = os.path.join(path, "generations.parquet")
    if not os.path.exists(p):
        return None
    df = pd.read_parquet(p)
    if "split" not in df.columns:
        return None
    return df[df.split.isin(["test", "ood"])].copy()


def acc_vec(df, key="field_correct"):
    """按 sample_id 对齐成 0/1 数组（同一道题的 with_state 与 no_state 各算一条，用 sample_id+mode 做键）。"""
    d = df.copy()
    d["key"] = d.sample_id.astype(str) + "|" + d["mode"].astype(str)
    return d.groupby("key")[key].mean()


def paired(hi, lo, n_boot, seed):
    """hi、lo 是同一批 key 的 0/1 Series。返回 (hi-lo, 下界, 上界)。

    n_common.paired_bootstrap(a, b) 返回 b-a，所以这里把 lo 传作 a、hi 传作 b，得到「高组减低组」。
    """
    keys = hi.index.intersection(lo.index)
    if len(keys) < 2:
        return None, None, None
    return C.paired_bootstrap(lo.loc[keys].tolist(), hi.loc[keys].tolist(), n_boot, seed)


def ci_of(series, n_boot, seed):
    """单组准确率的 bootstrap 区间。"""
    if len(series) < 2:
        return None, None
    rng = np.random.default_rng(seed)
    arr = np.asarray(series, float)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = arr[idx].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True, help="B0=dir,B1=dir,B2=dir,B3=dir")
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--trap-per-cell", type=int, default=30)
    ap.add_argument("--cpt-run", default=None, help="n9 的 run 目录，用于判定 CPT 三项门槛")
    ap.add_argument("--round", type=int, default=1, help="回流轮次（工作台方案第七节：最多 3 轮）")
    ap.add_argument("--max-rounds", type=int, default=3, help="允许的最大回流轮次")
    ap.add_argument("--min-gain", type=float, default=0.01, help="字段准确率提升低于此值即建议停止回流")
    ap.add_argument("--prev-dir", default=None, help="上一轮的产物目录；默认 12_eval（第 1 轮）或 12_eval_loop/round_{n-1}")
    ap.add_argument("--out", default=E.STEP["12_eval"])
    a = ap.parse_args()
    print("n12 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()
    os.makedirs(a.out, exist_ok=True)
    if a.round < 1:
        raise E.Exit2(f"--round 必须 >= 1，收到 {a.round}")
    if a.round > a.max_rounds:
        raise E.Exit2(f"回流轮次 {a.round} 超过上限 {a.max_rounds}（工作台方案：最多 3 轮）")
    runs = parse_runs(a.runs)

    data, ood_data, missing, only_ood = {}, {}, [], []
    for g in GROUPS:
        if g not in runs:
            continue
        df = load_group(runs[g])
        if df is None or df.empty:
            missing.append(g)
            continue
        # 主分层表只放 C 组测试书（split=test）；跨体裁（split=ood）单独一张表，避免两种书混在一格里。
        t = df[df.split == "test"]
        o = df[df.split == "ood"]
        if not t.empty:
            data[g] = t
        if not o.empty:
            ood_data[g] = o
        if t.empty and not o.empty:
            only_ood.append(g)
    if not data:
        raise E.Exit2(f"没有 split=test 的样本（C 组测试书），无法做 B0~B3 主对比：{runs}"
                      + (f"；只有 OOD 样本的组：{only_ood}" if only_ood else ""))

    # ---- 分层表 ----
    rows = []
    for g, df in data.items():
        for (mode, typ, dist), sub in df.groupby(["mode", "cell_type", "cell_dist"], dropna=False):
            fc = sub.field_correct.astype(float)
            lo, hi = ci_of(fc, a.bootstrap, a.seed)
            ver = sub.verdict.dropna()
            narrative_ok = None if len(ver) == 0 else float((ver != "contradict").mean())
            conflict = float(((~sub.field_correct.astype(bool)) |
                              (sub.verdict == "contradict")).mean())
            oe = sub.over_edit.dropna()
            rows.append({"group": g, "mode": mode, "cell_type": typ, "cell_dist": dist, "n": len(sub),
                         "field_acc": round(float(fc.mean()), 4),
                         "ci_lo": None if lo is None else round(lo, 4),
                         "ci_hi": None if hi is None else round(hi, 4),
                         "narrative_ok": None if narrative_ok is None else round(narrative_ok, 4),
                         "conflict_rate": round(conflict, 4),
                         "over_edit_rate": None if len(oe) == 0 else round(float(oe.astype(bool).mean()), 4),
                         "thin": len(sub) < a.trap_per_cell})
    cells = pd.DataFrame(rows)
    cells.to_csv(os.path.join(a.out, "cells.csv"), index=False, quoting=csv.QUOTE_MINIMAL)

    # ---- 配对差值 ----
    vecs = {g: acc_vec(df) for g, df in data.items()}
    diffs = {}
    for hi, lo in DIFFS:
        if hi in vecs and lo in vecs:
            d, l, h = paired(vecs[hi], vecs[lo], a.bootstrap, a.seed)
            diffs[f"{hi}-{lo}"] = {"diff": None if d is None else round(d, 4),
                                   "ci_lo": None if l is None else round(l, 4),
                                   "ci_hi": None if h is None else round(h, 4),
                                   "n_paired": int(len(vecs[hi].index.intersection(vecs[lo].index)))}

    # ---- 远距离档：B2 对 B1 ----
    far = {}
    for g in ("B1", "B2"):
        if g in data:
            sub = data[g][(data[g].cell_dist == "远")]
            far[g] = None if sub.empty else round(float(sub.field_correct.astype(float).mean()), 4)

    # ---- DPO 胜率（B3 对 B2，逐题配对）----
    win = None
    if "B3" in vecs and "B2" in vecs:
        k = vecs["B3"].index.intersection(vecs["B2"].index)
        if len(k):
            b3, b2 = vecs["B3"].loc[k], vecs["B2"].loc[k]
            win = round(float(((b3 > b2).sum() + 0.5 * (b3 == b2).sum()) / len(k)), 4)

    # ---- CPT 门槛（读 n9 的曲线）----
    cpt = {"val_loss_down": None, "no_rebound": None, "probe_gain": None, "cmmlu_drop": None}
    if a.cpt_run and os.path.exists(os.path.join(a.cpt_run, "train_curve.jsonl")):
        cur = [json.loads(l) for l in open(os.path.join(a.cpt_run, "train_curve.jsonl"), encoding="utf-8") if l.strip()]
        ev = [r for r in cur if r.get("val_novel_loss") is not None]
        if len(ev) >= 2:
            first, last = ev[0]["val_novel_loss"], ev[-1]["val_novel_loss"]
            cpt["val_loss_down"] = bool(last < first)
            tail = [r["val_novel_loss"] for r in ev[-3:]]
            cpt["no_rebound"] = bool(all(tail[i] <= tail[i - 1] for i in range(1, len(tail))))
        probes = [r["probe_acc"] for r in ev if r.get("probe_acc") is not None]
        if len(probes) >= 2:
            cpt["probe_gain"] = round(probes[-1] - probes[0], 4)
        cm = [r["cmmlu_acc"] for r in ev if r.get("cmmlu_acc") is not None]
        if len(cm) >= 2:
            cpt["cmmlu_drop"] = round(cm[0] - cm[-1], 4)

    # ---- 通过门槛逐条判定 ----
    checks = []

    def add(name, passed, detail):
        checks.append({"name": name, "passed": passed, "detail": detail})

    d21 = diffs.get("B2-B1", {})
    d20 = diffs.get("B2-B0", {})
    d32 = diffs.get("B3-B2", {})
    add("CPT：A 组留出块 val loss 低于训练前基线，且最后 3 次评估不回升",
        None if cpt["val_loss_down"] is None else bool(cpt["val_loss_down"] and cpt["no_rebound"]), cpt)
    add("CPT：通用能力（CMMLU 抽样）相对训练前下降不超过 2 个点",
        None if cpt["cmmlu_drop"] is None else bool(cpt["cmmlu_drop"] <= 0.02), {"cmmlu_drop": cpt["cmmlu_drop"]})
    add("CPT：知识探针答对率提升至少 10 个点",
        None if cpt["probe_gain"] is None else bool(cpt["probe_gain"] >= 0.10), {"probe_gain": cpt["probe_gain"]})
    add("SFT：B2 的字段准确率高于 B0，且两者之差的 95% 区间不含 0",
        None if d20.get("diff") is None else bool(d20["diff"] > 0 and (d20["ci_lo"] or 0) > 0), d20)
    add("SFT：远距离格子 B2 不低于 B1",
        None if far.get("B1") is None or far.get("B2") is None else bool(far["B2"] >= far["B1"]),
        {"B1_far": far.get("B1"), "B2_far": far.get("B2")})
    conflict = {g: round(float(((~df.field_correct.astype(bool)) | (df.verdict == "contradict")).mean()), 4)
                for g, df in data.items()}
    acc = {g: round(float(df.field_correct.astype(float).mean()), 4) for g, df in data.items()}
    add("DPO：冲突率低于 B2，且字段准确率不低于 B2",
        None if "B3" not in data else bool(conflict["B3"] < conflict["B2"] and acc["B3"] >= acc["B2"]),
        {"conflict": conflict, "field_acc": acc})
    add("DPO：对 B2 的胜率不低于 60%", None if win is None else bool(win >= 0.6), {"win_rate": win})
    judged = pd.concat([df for df in data.values()]) if data else pd.DataFrame()
    has_verdict = bool(len(judged)) and bool(judged.verdict.notna().any())
    add("裁判：与人工标注的一致率不低于 85%", None,
        {"note": "需要人工标注集（至少 100 条，目标 200 条）才能算；没有 verdict 时叙事一致率不进结论",
         "verdict_available": has_verdict})

    # ---- 回流判定（工作台方案第七节：连续两轮提升不足 min-gain 就停）----
    prev_dir = a.prev_dir or (E.STEP["12_eval"] if a.round <= 1 else
                              os.path.join(os.path.dirname(a.out.rstrip("/")), f"round_{a.round - 1}"))
    loop = {"round": a.round, "max_rounds": a.max_rounds, "min_gain": a.min_gain,
            "prev_dir": prev_dir, "prev_field_acc": None, "gain": None, "stop": None}
    prev_json = os.path.join(prev_dir, "report.json")
    if a.round > 1 and os.path.exists(prev_json):
        try:
            prev = json.load(open(prev_json, encoding="utf-8"))
            pv = [v for v in (prev.get("field_acc") or {}).values() if v is not None]
            cv = [v for v in acc.values() if v is not None]
            if pv and cv:
                loop["prev_field_acc"] = round(sum(pv) / len(pv), 4)
                loop["gain"] = round(sum(cv) / len(cv) - loop["prev_field_acc"], 4)
                loop["stop"] = bool(loop["gain"] < a.min_gain)
        except Exception as e:  # 上一轮报告坏了不能挡住本轮出报告
            loop["error"] = f"读 {prev_json} 失败：{e}"
    elif a.round > 1:
        loop["error"] = f"找不到上一轮报告 {prev_json}，无法判定是否继续回流"

    # ---- 跨体裁（OOD）单列：工作台方案第五节 n12 要求「同时报告跨体裁书的结果」----
    # cells.csv 的列按接口规格固定，没有 split 列，所以 OOD 单独出一张表 + 报告里一节，不混进主表。
    ood_rows, ood = [], {}
    for g, df in sorted(ood_data.items()):
        sub = df
        if sub.empty:
            continue
        fc = sub.field_correct.astype(float)
        lo, hi = ci_of(fc, a.bootstrap, a.seed)
        ver = sub.verdict.dropna()
        ood_rows.append({"group": g, "n": len(sub), "field_acc": round(float(fc.mean()), 4),
                         "ci_lo": None if lo is None else round(lo, 4),
                         "ci_hi": None if hi is None else round(hi, 4),
                         "narrative_ok": None if len(ver) == 0 else round(float((ver != "contradict").mean()), 4),
                         "conflict_rate": round(float(((~sub.field_correct.astype(bool)) |
                                                      (sub.verdict == "contradict")).mean()), 4)})
        ood[g] = ood_rows[-1]
    if ood_rows:
        pd.DataFrame(ood_rows).to_csv(os.path.join(a.out, "cells_ood.csv"), index=False, quoting=csv.QUOTE_MINIMAL)

    # ---- 通用能力回归：各 run 目录下的 cmmlu.json（n9 会写；n10/n11 没有就留空）----
    general = {"base": None, "by_group": {}, "drop": {}, "source": "run 目录下的 cmmlu.json"}
    for g, d in sorted(runs.items()):
        p = os.path.join(d, "cmmlu.json")
        if os.path.exists(p):
            try:
                v = json.load(open(p, encoding="utf-8"))
                acc_g = v.get("cmmlu_acc", v.get("acc"))
                if acc_g is not None:
                    general["by_group"][g] = round(float(acc_g), 4)
            except Exception as e:
                general.setdefault("errors", []).append(f"{g}: {e}")
    if cpt.get("cmmlu_drop") is not None:
        general["cpt_drop"] = cpt["cmmlu_drop"]
    if general["by_group"]:
        base = general["by_group"].get("B0")
        general["base"] = base
        if base is not None:
            general["drop"] = {g: round(base - v, 4) for g, v in general["by_group"].items() if g != "B0"}

    report = {"runs": runs, "missing_groups": missing, "bootstrap": a.bootstrap, "seed": a.seed,
              "trap_per_cell": a.trap_per_cell, "diffs": diffs, "far": far, "win_rate_vs_B2": win,
              "cpt": cpt, "conflict_rate": conflict, "field_acc": acc, "checks": checks, "loop": loop,
              "ood": ood, "general": general,
              "thin_cells": int(cells.thin.sum()) if len(cells) else 0}
    json.dump(report, open(os.path.join(a.out, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # ---- 人看的 report.md ----
    L = [f"# B0~B3 对比报告", "",
         f"- 组：{', '.join(sorted(data))}{'（缺 ' + ', '.join(missing) + '）' if missing else ''}",
         f"- bootstrap {a.bootstrap} 次，种子 {a.seed}；题量不足 {a.trap_per_cell} 的格子标 thin",
         f"- 整体字段准确率：" + "、".join(f"{g} {v:.3f}" for g, v in acc.items()), ""]
    if diffs:
        L += ["## 配对差值（95% 区间）", "", "| 对比 | 差值 | 区间 | 配对题数 |", "| --- | --- | --- | --- |"]
        for k, v in diffs.items():
            L.append(f"| {k} | {v['diff']} | [{v['ci_lo']}, {v['ci_hi']}] | {v['n_paired']} |")
        L.append("")
    L += ["## 通过门槛", "", "| 门槛 | 结果 | 细节 |", "| --- | --- | --- |"]
    for c in checks:
        L.append(f"| {c['name']} | {'通过' if c['passed'] else ('未判定' if c['passed'] is None else '未通过')} | "
                 f"{json.dumps(c['detail'], ensure_ascii=False)[:160]} |")
    L += ["", "## 分层（field_acc 最低的 10 格）", "", "| 组 | 模式 | 类型 | 距离 | n | field_acc | thin |",
          "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in cells.sort_values("field_acc").head(10).itertuples():
        L.append(f"| {r.group} | {r.mode} | {r.cell_type} | {r.cell_dist} | {r.n} | {r.field_acc} | {r.thin} |")
    L += ["", "## 跨体裁（OOD）", ""]
    if ood_rows:
        L += ["| 组 | n | field_acc | 95% 区间 | 叙事一致率 | 冲突率 |", "| --- | --- | --- | --- | --- | --- |"]
        for r in ood_rows:
            L.append(f"| {r['group']} | {r['n']} | {r['field_acc']} | [{r['ci_lo']}, {r['ci_hi']}] | "
                     f"{r['narrative_ok']} | {r['conflict_rate']} |")
    else:
        L.append("没有 split=ood 的样本（缺 C_ood 书），本次不报跨体裁结果。")
    L += ["", "## 通用能力回归（CMMLU 抽样）", ""]
    if general["by_group"]:
        L.append("| 组 | CMMLU 准确率 | 相对 B0 |")
        L.append("| --- | --- | --- |")
        for g, v in general["by_group"].items():
            L.append(f"| {g} | {v} | {'—' if g == 'B0' else general['drop'].get(g)} |")
        if general.get("cpt_drop") is not None:
            L.append(f"\nCPT 训练内部：相对训练前下降 {general['cpt_drop']}（门槛：不超过 2 个点）。")
    else:
        L.append("各 run 目录里没有 cmmlu.json（n9 才会写），本次不报通用能力回归；"
                 f"CPT 内部的下降值：{general.get('cpt_drop')}。")
    L += ["", "## 回流", "",
          f"- 轮次 {loop['round']} / 上限 {loop['max_rounds']}，停止阈值 min_gain={loop['min_gain']}",
          f"- 上一轮：{loop['prev_dir']}（整体字段准确率 {loop['prev_field_acc']}）",
          f"- 本轮提升：{loop['gain']}" + ("" if loop["stop"] is None else
                                       ("　→ 建议停止回流" if loop["stop"] else "　→ 可以再补数一轮"))]
    if loop.get("error"):
        L.append(f"- 注意：{loop['error']}")
    if report["thin_cells"]:
        L += ["", f"注意：{report['thin_cells']} 个格子题量不足 {a.trap_per_cell}，统计力不足，不能据此下结论。"]
    open(os.path.join(a.out, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

    warnings = ([f"缺少组：{missing}"] if missing else []) + \
               ([f"这些组只有 OOD 样本、没有 C 组测试书样本，不参与主分层表：{only_ood}"] if only_ood else []) + \
               ([f"{report['thin_cells']} 个格子题量不足 {a.trap_per_cell}，统计力不足"] if report["thin_cells"] else [])
    rs = E.rng_for(12)
    samples = [json.dumps(r, ensure_ascii=False, default=str) for r in
               (cells.sample(n=min(5, len(cells)), random_state=rs.randint(0, 10 ** 6)).to_dict("records") if len(cells) else [])]
    E.write_review(a.out, "n12 B0~B3 对比", {
        "组": ", ".join(sorted(data)) or "无", "缺组": ", ".join(missing) or "无",
        "格子数": len(cells), "thin 格子": report["thin_cells"],
        "门槛通过/未通过/未判定": f"{sum(1 for c in checks if c['passed'] is True)} / "
                                 f"{sum(1 for c in checks if c['passed'] is False)} / "
                                 f"{sum(1 for c in checks if c['passed'] is None)}",
        "字段准确率": "、".join(f"{g} {v:.3f}" for g, v in acc.items()),
        "B2-B1": d21.get("diff"), "B3-B2": d32.get("diff"), "B2-B0": d20.get("diff"),
        "DPO 胜率": win, "bootstrap": a.bootstrap, "seed": a.seed,
    }, samples, warnings)
    E.write_summary(a.out, "n12_compare", True, started, vars(a), [],
                    [{"path": os.path.join(a.out, "report.json"), "sha256": E.sha256_file(os.path.join(a.out, "report.json"))}],
                    {"cells": len(cells), "checks": len(checks), "thin_cells": report["thin_cells"]},
                    warnings)
    print(f"n12 完成：{len(cells)} 个格子，thin {report['thin_cells']}；"
          f"字段准确率 " + "、".join(f"{g} {v:.3f}" for g, v in acc.items()))


if __name__ == "__main__":
    main()
