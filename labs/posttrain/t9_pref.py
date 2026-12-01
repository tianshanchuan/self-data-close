"""第 9 步：偏好数据质检——为 DPO / RLHF 准备"好回答 vs 差回答"的成对数据，并检查它们靠不靠谱。

数据：HuggingFaceH4/ultrafeedback_binarized（每条一个指令 + chosen 好回答 + rejected 差回答 + 两边的打分）。
偏好数据的质量问题和 SFT 不同，常见的四类：
  q_tie          两边原始打分差太小（< --min-margin），标签接近随机，训练信号弱
  q_identical    chosen 和 rejected 内容几乎一样
  q_rm_flip      独立的奖励模型认为 rejected 更好，和标签相反（可能是标注噪声）
  q_len_only     chosen 明显更长、但奖励模型分差很小：模型可能只学到"长的好"
另外统计整体的长度偏差：chosen 比 rejected 长的比例，越接近 100% 说明数据越可能教模型"写长"。
输出：pairs.parquet（逐对的标记与指标）、review.md（每类问题抽检）、summary.json。

运行：python labs/posttrain/t9_pref.py
      python labs/posttrain/t9_pref.py --n 3000 --min-margin 1.0
"""
import argparse
import json
import os

import numpy as np
import pandas as pd
import torch
from datasets import load_dataset
from transformers import AutoModelForSequenceClassification, AutoTokenizer

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=2000)
ap.add_argument("--min-margin", type=float, default=0.5, help="原始打分差的下限")
ap.add_argument("--batch", type=int, default=8)
args = ap.parse_args()
dev, out = E.device(), E.STEP["09_pref"]

ds = load_dataset("HuggingFaceH4/ultrafeedback_binarized", split="train_prefs", streaming=True)
rows = []
for i, r in enumerate(ds):
    if i >= args.n:
        break
    last = lambda m: next((x["content"] for x in reversed(m) if x["role"] == "assistant"), "")  # 最后一个助手轮次
    rows.append({"pair_id": f"uf-{i}", "prompt": r["prompt"], "chosen": last(r["chosen"]), "rejected": last(r["rejected"]),
                 "score_chosen": float(r["score_chosen"]), "score_rejected": float(r["score_rejected"])})
df = pd.DataFrame(rows)
df["margin"] = df.score_chosen - df.score_rejected
df["len_chosen"], df["len_rejected"] = df.chosen.str.len(), df.rejected.str.len()
df["len_ratio"] = (df.len_chosen / df.len_rejected.clip(lower=1)).round(3)  # clip(lower=1) 防止除以 0

tok = AutoTokenizer.from_pretrained(E.RM_EVAL)
rm = AutoModelForSequenceClassification.from_pretrained(E.RM_EVAL).to(dev).eval()


def score(resps):
    s = []
    with torch.no_grad():
        for k in range(0, len(df), args.batch):
            enc = tok(list(df.prompt[k:k + args.batch]), list(resps[k:k + args.batch]), truncation=True, max_length=768, padding=True, return_tensors="pt").to(dev)
            s += rm(**enc).logits[:, 0].float().cpu().tolist()
            if (k // args.batch) % 50 == 0:
                print(f"  奖励模型 {k}/{len(df)}", flush=True)
    return np.round(s, 4)


df["rm_chosen"], df["rm_rejected"] = score(df.chosen), score(df.rejected)
df["rm_margin"] = (df.rm_chosen - df.rm_rejected).round(4)
jac = lambda a, b: len(set(E.norm(a).split()) & set(E.norm(b).split())) / max(1, len(set(E.norm(a).split()) | set(E.norm(b).split())))  # 词集合的 Jaccard
df["sim"] = [round(jac(a, b), 4) for a, b in zip(df.chosen, df.rejected)]
df["q_tie"] = df.margin < args.min_margin
df["q_identical"] = df.sim > 0.9
df["q_rm_flip"] = df.rm_margin < 0
df["q_len_only"] = (df.len_ratio > 1.5) & (df.rm_margin.abs() < 0.5)
Q = ["q_tie", "q_identical", "q_rm_flip", "q_len_only"]
df["kept"] = ~df[Q].any(axis=1)  # 四类问题都没有才保留

summ = {"pairs": len(df), "kept": int(df.kept.sum()), **{q: int(df[q].sum()) for q in Q},
        "chosen_longer_share": round(float((df.len_chosen > df.len_rejected).mean()), 4),
        "rm_agree_share": round(float((df.rm_margin > 0).mean()), 4),
        "len_rm_corr": round(float(np.corrcoef(np.log(df.len_ratio.clip(lower=0.01)), df.rm_margin)[0, 1]), 4)}  # 长度比和奖励分差的相关系数：越高说明奖励模型越看长度
json.dump(summ, open(os.path.join(out, "summary.json"), "w"), indent=2)
print(json.dumps(summ, ensure_ascii=False, indent=2))
print(f"\n解读：chosen 更长的占 {summ['chosen_longer_share']:.0%}；独立奖励模型同意标签的占 {summ['rm_agree_share']:.0%}；质检后保留 {summ['kept']}/{summ['pairs']}")
rv = ["# 偏好数据抽检：每类问题看 3 对\n"]
for q in Q:
    s = df[df[q]]
    rv.append(f"\n## {q} · {len(s)} 对\n")
    for _, r in s.head(3).iterrows():
        rv.append(f"\n**{r.pair_id}** · 原始分 {r.score_chosen}/{r.score_rejected} · 奖励模型 {r.rm_chosen:+.2f}/{r.rm_rejected:+.2f} · 长度 {r.len_chosen}/{r.len_rejected}\n\n```\n指令：{r.prompt[:200]}\nchosen：{r.chosen[:300]}\nrejected：{r.rejected[:300]}\n```\n")
open(os.path.join(out, "review.md"), "w", encoding="utf-8").write("".join(rv))
df.drop(columns=["chosen", "rejected"]).to_parquet(os.path.join(out, "pairs.parquet"), index=False)  # 正文不存，只存指标
df[df.kept][["pair_id", "prompt", "chosen", "rejected"]].to_json(os.path.join(out, "dpo_clean.jsonl"), orient="records", lines=True, force_ascii=False)  # 质检后的 DPO 训练数据
print(f"逐对指标：{out}/pairs.parquet · 抽检：{out}/review.md · 质检后的 DPO 数据：{out}/dpo_clean.jsonl")
