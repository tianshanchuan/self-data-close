"""第 7 步（续）：对比各方案——配对 bootstrap 置信区间 + 胜率 + 长度控制。

  delta_rm      同一道 test 题上，方案的评测奖励分 − 基线的评测奖励分，取平均；bootstrap 重抽题目得 95% 置信区间
  win_rate      同一道题上方案的分数比基线高的比例（平局算半个）
  len_ratio     回答中位长度 ÷ 基线的回答中位长度
  delta_rm_lc   长度控制后的分差：把奖励分对回答长度做线性回归，去掉长度能解释的部分再比（防止"变长"被当成"变好"）
  delta_ifeval  IFEval 准确率差（规则判分，不受奖励模型偏好影响）
结论：delta_rm 和 delta_rm_lc 的置信区间都在 0 以上才算"显著更好"；只有前者显著，记为"可能只是变长"。

运行：python labs/posttrain/t7_compare.py
      python labs/posttrain/t7_compare.py --baseline base
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--baseline", default="random")
ap.add_argument("--boot", type=int, default=2000)
args = ap.parse_args()
root = E.STEP["07_sft"]
runs = {os.path.basename(os.path.dirname(p)): p for p in glob.glob(os.path.join(root, "*", "result.json")) if not os.path.dirname(p).endswith("_dev")}  # dev 上的评测是第 8 步找坏例用的，不参与对比
if args.baseline not in runs:
    raise SystemExit(f"没有基线 {args.baseline} 的结果，先运行 t7_sft.py --recipe {args.baseline}")
G = {k: pd.read_parquet(os.path.join(root, k, "gens.parquet")) for k in runs}
allt = pd.concat([g[g.kind == "test"] for g in G.values()])
slope = np.polyfit(np.log1p(allt.resp_len), allt.rm_eval, 1)[0]  # 所有方案合起来，奖励分对 log(长度) 的回归斜率
print(f"长度偏差：回答长度每翻一倍，评测奖励分平均变化 {slope * np.log(2):+.3f}")
rng = np.random.default_rng(0)
b = G[args.baseline]
bt = b[b.kind == "test"].set_index("idx")
rows = []
for k, g in G.items():
    t = g[g.kind == "test"].set_index("idx").loc[bt.index]  # 按题号对齐，配对比较
    d = (t.rm_eval - bt.rm_eval).to_numpy()
    dlc = d - slope * (np.log1p(t.resp_len) - np.log1p(bt.resp_len)).to_numpy()  # 去掉长度差能解释的分差
    ci = lambda x: np.percentile([x[rng.integers(0, len(x), len(x))].mean() for _ in range(args.boot)], [2.5, 97.5])  # bootstrap 95% 置信区间
    lo, hi = ci(d)
    llo, lhi = ci(dlc)
    win = float(((d > 0) + 0.5 * (d == 0)).mean())
    ife = float(g[g.kind == "ifeval"].ifeval_ok.astype(float).mean()) - float(b[b.kind == "ifeval"].ifeval_ok.astype(float).mean())  # astype(float)：True/False 转成 1/0
    verdict = "基线" if k == args.baseline else ("显著更好" if lo > 0 and llo > 0 else "可能只是变长" if lo > 0 else "显著更差" if hi < 0 else "无显著差异")
    r = json.load(open(runs[k], encoding="utf-8"))
    rows.append({"recipe": k, "baseline": args.baseline, "convs": r["data_card"].get("convs"), "rm_eval": round(float(t.rm_eval.mean()), 4),
                 "delta_rm": round(float(d.mean()), 4), "ci_lo": round(float(lo), 4), "ci_hi": round(float(hi), 4),
                 "delta_rm_lc": round(float(dlc.mean()), 4), "lc_ci_lo": round(float(llo), 4), "lc_ci_hi": round(float(lhi), 4),
                 "win_rate": round(win, 4), "ifeval_acc": r["ifeval_acc"], "delta_ifeval": round(ife, 4),
                 "len_ratio": round(float(t.resp_len.median() / max(1, bt.resp_len.median())), 3), "verdict": verdict})
rows.sort(key=lambda x: -x["delta_rm_lc"])
json.dump(rows, open(os.path.join(root, "compare.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(pd.DataFrame(rows)[["recipe", "convs", "rm_eval", "delta_rm", "ci_lo", "ci_hi", "delta_rm_lc", "win_rate", "ifeval_acc", "len_ratio", "verdict"]].to_string(index=False))
