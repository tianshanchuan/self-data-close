"""第 8 步：数据闭环——从模型的坏例出发，定向补数据，再验证补得有没有用。

这一步是后训练数据工程和预训练最大的不同：数据不是一次性做好的，而是"模型哪里差就补哪里"。
  1) 用第 7 步最好的方案（默认 qd）的模型，在 dev 集上生成并打分（dev 专门用来找问题，test 只用来报告结论，二者不能混用）
  2) 坏例：评测奖励分最低的 --bad-pct 比例
  3) 归因：把 dev 指令归到第 4 步的主题簇（用句向量找最近的簇中心），算每个主题的"坏例率"，并和 qd 训练集里该主题的占比对照
     坏例率高、训练占比低的主题 = 数据缺口
  4) 定向补数：从候选池里（qd 没选中的）找和坏例指令最相似的对话，按质量分过滤，取 --add 条
  5) 输出 extra.parquet，交给第 5 步生成新方案 qd_loop（总条数不变，替换掉 qd 里分数最低的同等条数），再回到第 6、7 步验证

运行：python labs/posttrain/t8_loop.py                     （分析 + 补数）
      python labs/posttrain/t5_select.py --extra labs/posttrain/out/08_loop/extra.parquet
      python labs/posttrain/t6_decontam.py
      python labs/posttrain/t7_sft.py --recipe qd_loop
      python labs/posttrain/t7_compare.py --baseline qd
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np
import pandas as pd
from sentence_transformers import SentenceTransformer

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--model", default="qd", help="用哪个方案的模型找坏例")
ap.add_argument("--bad-pct", type=float, default=0.25)
ap.add_argument("--add", type=int, default=300, help="定向补多少条")
ap.add_argument("--min-rm-pct", type=float, default=0.5, help="补进来的对话奖励分分位数至少多少")
args = ap.parse_args()
out = E.STEP["08_loop"]

gp = os.path.join(E.STEP["07_sft"], f"{args.model}_dev", "gens.parquet")
if not os.path.isfile(gp):
    print("dev 集上还没有生成结果，先跑一次（只评测、不训练，复用已训练的 LoRA）…", flush=True)
    subprocess.run([sys.executable, os.path.join(E.HERE, "t7_sft.py"), "--recipe", args.model, "--eval-only", "--split", "dev"], check=True)  # sys.executable：用当前这个 Python 运行子脚本
g = pd.read_parquet(gp)
g = g[g.kind == "dev"].reset_index(drop=True)
cut = g.rm_eval.quantile(args.bad_pct)
g["bad"] = g.rm_eval <= cut

sc = E.read("04_scored")
emb = np.load(E.path("04_scored", "emb.npy")).astype(np.float32)
cent = np.stack([emb[sc.topic.to_numpy() == t].mean(0) for t in range(sc.topic.max() + 1)])  # 每个主题簇的中心
st = SentenceTransformer(E.EMB_MODEL, device=E.device())
de = st.encode(list(g.prompt), normalize_embeddings=True)
g["topic"] = (de @ cent.T).argmax(1)  # 点积最大的簇中心 = 最近的主题
names = sc.drop_duplicates("topic").set_index("topic").topic_name
sel = set(pd.read_parquet(os.path.join(E.STEP["05_select"], args.model, "conv_ids.parquet")).conv_id)
tr = sc[sc.conv_id.isin(sel)].topic.value_counts(normalize=True)
gap = g.groupby("topic").agg(dev_n=("bad", "size"), bad_rate=("bad", "mean")).reset_index()
gap["train_share"] = gap.topic.map(tr).fillna(0).round(4)
gap["topic_name"] = gap.topic.map(names)
gap["gap_score"] = (gap.bad_rate * (1 - gap.train_share / max(gap.train_share.max(), 1e-9))).round(4)  # 坏例率高、训练占比低，缺口分就高
gap = gap.sort_values("gap_score", ascending=False)
gap.to_csv(os.path.join(out, "gaps.csv"), index=False)
print(f"dev {len(g)} 题 · 坏例阈值 rm_eval ≤ {cut:.2f} · 坏例 {int(g.bad.sum())} 题")
print(gap.head(10).to_string(index=False))

held = set(E.read("01_raw", "heldout.parquet").prompt_sha1)
pool = sc[~sc.conv_id.isin(sel) & (sc.rm_pct >= args.min_rm_pct) & ~sc.prompt_sha1.isin(held)].reset_index(drop=True)  # 候选：qd 没选中、质量过线、不是评测集指令
pe = emb[(~sc.conv_id.isin(sel) & (sc.rm_pct >= args.min_rm_pct) & ~sc.prompt_sha1.isin(held)).to_numpy()]  # 用同一个条件取句向量，行顺序和 pool 一致
sim = (pe @ de[g.bad.to_numpy()].T).max(1)  # 每条候选和"最像的那个坏例"的相似度
pool["sim_to_bad"] = sim.round(4)
add = pool.nlargest(args.add, "sim_to_bad")
add.to_parquet(os.path.join(out, "extra.parquet"), index=False)
summary = {"model": args.model, "dev": len(g), "bad": int(g.bad.sum()), "bad_cut": round(float(cut), 4), "added": len(add),
           "added_topics": add.topic.value_counts().head(10).to_dict(), "sim_median": round(float(add.sim_to_bad.median()), 4)}
json.dump(summary, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2, default=int)
g.to_parquet(os.path.join(out, "dev_cases.parquet"), index=False)
rv = ["# 坏例抽检：dev 上分数最低的 10 题\n"]
for _, r in g.nsmallest(10, "rm_eval").iterrows():
    rv.append(f"\n## {r.rm_eval:+.2f} · 主题 {names.get(r.topic, r.topic)}\n\n```\n用户：{r.prompt[:300]}\n模型：{r.response[:400]}\n```\n")
open(os.path.join(out, "review.md"), "w", encoding="utf-8").write("".join(rv))
print(f"\n补数 {len(add)} 条（和坏例的相似度中位数 {summary['sim_median']}）→ {out}/extra.parquet · 缺口分析：{out}/gaps.csv · 坏例：{out}/review.md")
