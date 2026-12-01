"""第 6 步：去污染——训练数据里有没有评测题。

后训练比预训练更容易被污染：开源指令集常常收录了公开评测的题目或改写版本。
检查两类目标：公开评测题（IFEval、MT-Bench）和第 1 步的固定评测集（dev、test）。
口径沿用预训练第 6 步的覆盖率口径，但只比较"指令"：指令短，所以用 8-gram，并且只看 cov_target
（评测题有多大比例出现在训练指令里），阈值默认 0.5。训练指令和评测题完全相同（指纹相同）直接判污染。

运行：python labs/posttrain/t6_decontam.py --fresh-exclude      （第一次）
      python labs/posttrain/t6_decontam.py                      （第 5 步重跑后复查）
流程：判出污染 → 重跑第 5 步（自动剔除）→ 再跑本脚本确认为 0
"""
import argparse
import json
import os
from collections import Counter, defaultdict

import pandas as pd

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--ngram", type=int, default=8)
ap.add_argument("--threshold", type=float, default=0.5)
ap.add_argument("--min-grams", type=int, default=3, help="评测题至少有这么多个 n-gram 才参与覆盖率判断")
ap.add_argument("--fresh-exclude", action="store_true")
args = ap.parse_args()

ev = E.read("01_raw", "evals.parquet")[["eval_name", "idx", "prompt"]]
ho = E.read("01_raw", "heldout.parquet")
ho = ho.assign(eval_name="heldout_" + ho.split, idx=ho.index)[["eval_name", "idx", "prompt"]]  # dev、test 也当作评测集
tg = pd.concat([ev, ho], ignore_index=True)
tg_sha = {E.sha1(E.norm(p)): k for k, p in enumerate(tg.prompt)}  # 指纹 → 目标序号
index, n_g = defaultdict(list), []
for k, p in enumerate(tg.prompt):
    g = E.grams(E.norm(p).split(), args.ngram)
    n_g.append(len(g))
    for x in g:
        index[x].append(k)
print(f"评测目标 {len(tg)} 条：{tg.eval_name.value_counts().to_dict()} · {args.ngram}-gram 索引 {len(index):,} 个")

root = E.STEP["05_select"]
recipes = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "conv_ids.parquet")))
ids_by = {r: set(pd.read_parquet(os.path.join(root, r, "conv_ids.parquet")).conv_id) for r in recipes}
union = set().union(*ids_by.values())
sc = E.read("04_scored")
sc = sc[sc.conv_id.isin(union)]
flag = {}
for cid, p, sh in zip(sc.conv_id, sc.prompt, sc.prompt_sha1):
    if sh in tg_sha:  # 指令和评测题完全相同
        k = tg_sha[sh]
        flag[cid] = {"eval_name": tg.eval_name[k], "target_idx": int(tg.idx[k]), "shared": n_g[k], "coverage": 1.0, "exact": True}
        continue
    cnt = Counter(k for x in E.grams(E.norm(p).split(), args.ngram) if x in index for k in index[x])  # 和每个目标共享的 n-gram 数
    best = max(((c / n_g[k], k, c) for k, c in cnt.items() if n_g[k] >= args.min_grams), default=None)  # 覆盖率最高的目标；没有候选时为 None
    if best and best[0] >= args.threshold:
        flag[cid] = {"eval_name": tg.eval_name[best[1]], "target_idx": int(tg.idx[best[1]]), "shared": best[2], "coverage": round(best[0], 3), "exact": False}

out, exclude = E.STEP["06_decontam"], set()
names = list(dict.fromkeys(tg.eval_name))
for r in recipes:
    h = pd.DataFrame([{"conv_id": c, **flag[c]} for c in sorted(ids_by[r]) if c in flag], columns=["conv_id", "eval_name", "target_idx", "shared", "coverage", "exact"])
    rep = {"recipe": r, "ngram": args.ngram, "criterion": "coverage", "threshold": args.threshold, "convs": len(ids_by[r]),
           "contaminated": len(h), "by_eval": {k: int((h.eval_name == k).sum()) for k in names}}
    h.to_csv(os.path.join(out, f"{r}_contaminated.csv"), index=False)
    json.dump(rep, open(os.path.join(out, f"{r}_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    exclude |= set(h.conv_id)
    print(f"{r:8s} {rep['convs']:6d} 条 · 污染 {rep['contaminated']:4d} · " + " ".join(f"{k}={v}" for k, v in rep["by_eval"].items()))
text = dict(zip(sc.conv_id, sc.prompt))
rv = [f"# 去污染抽检（{args.ngram}-gram 覆盖率 ≥ {args.threshold}）\n"]
for c, f in sorted(flag.items(), key=lambda x: -x[1]["coverage"])[:20]:
    t = tg[(tg.eval_name == f["eval_name"]) & (tg.idx == f["target_idx"])].prompt.iloc[0]
    rv.append(f"\n## {c} · {f['eval_name']}[{f['target_idx']}] · 覆盖率 {f['coverage']}{' · 完全相同' if f['exact'] else ''}\n\n训练指令：\n```\n{text[c][:300]}\n```\n评测题：\n```\n{t[:300]}\n```\n")
if not flag:
    rv.append("\n没有判为污染的对话。\n")
open(os.path.join(out, "review.md"), "w", encoding="utf-8").write("".join(rv))
p = os.path.join(out, "exclude_conv_ids.parquet")
old = set() if args.fresh_exclude or not os.path.isfile(p) else set(pd.read_parquet(p).conv_id)
pd.DataFrame({"conv_id": sorted(old | exclude)}).to_parquet(p, index=False)
print(f"\n剔除名单：本轮新增 {len(exclude - old)} 条，累计 {len(old | exclude)} 条 · 抽检：{out}/review.md")
if exclude:
    print("下一步：重跑第 5 步，再跑本脚本，确认所有方案污染为 0。")
