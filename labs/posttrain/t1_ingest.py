"""第 1 步：把三个公开指令数据集统一成同一种对话格式，并先隔离出固定评测集。

来源（都是公开数据）：
  ultrachat  HuggingFaceH4/ultrachat_200k  多轮对话，模型生成
  dolly      databricks/databricks-dolly-15k  单轮，人工撰写
  alpaca     yahma/alpaca-cleaned  单轮，模型生成后清洗
统一格式：一条对话一行，messages 是 [{"role": "user"/"assistant", "content": ...}] 的 JSON 字符串。
固定评测集：从池子里随机抽 --heldout 条，一半做 dev（第 8 步找坏例用），一半做 test（只用来报告最终结论），都不参与训练。
公开评测题：IFEval（可用规则判分的指令遵循题）和 MT-Bench（开放问题），第 6 步查污染、第 7 步评测用。

运行：python labs/posttrain/t1_ingest.py
      python labs/posttrain/t1_ingest.py --per-source 5000      （先小规模跑通）
"""
import argparse
import json
import time

import numpy as np
import pandas as pd
from datasets import load_dataset

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--per-source", type=int, default=15000, help="每个来源取多少条")
ap.add_argument("--heldout", type=int, default=400, help="固定评测集条数（dev、test 各一半）")
ap.add_argument("--seed", type=int, default=0)
args = ap.parse_args()
t0 = time.time()


def turn(role, content):
    return {"role": role, "content": (content or "").strip()}


rows = []
for i, r in enumerate(load_dataset("HuggingFaceH4/ultrachat_200k", split="train_sft", streaming=True)):  # streaming：边下载边读，不用先下完整个数据集
    if i >= args.per_source:
        break
    rows.append(("ultrachat", i, [turn(m["role"], m["content"]) for m in r["messages"]]))
for i, r in enumerate(load_dataset("databricks/databricks-dolly-15k", split="train")):
    if i >= args.per_source:
        break
    q = r["instruction"] + (f"\n\n{r['context']}" if r["context"] else "")  # 有参考材料时拼在指令后面
    rows.append(("dolly", i, [turn("user", q), turn("assistant", r["response"])]))
for i, r in enumerate(load_dataset("yahma/alpaca-cleaned", split="train")):
    if i >= args.per_source:
        break
    q = r["instruction"] + (f"\n\n{r['input']}" if r["input"] else "")
    rows.append(("alpaca", i, [turn("user", q), turn("assistant", r["output"])]))

df = pd.DataFrame([{
    "conv_id": f"{src}-{i}", "source": src, "messages": json.dumps(m, ensure_ascii=False),  # ensure_ascii=False：非英文字符原样保存
    "prompt": next((x["content"] for x in m if x["role"] == "user"), ""),  # 第一个用户轮次，next 取生成器的第一个值，找不到时给默认值 ""
    "response": next((x["content"] for x in m if x["role"] == "assistant"), ""),  # 第一个助手轮次
    "n_turns": len(m),
} for src, i, m in rows])
df["prompt_chars"] = df.prompt.str.len()
df["response_chars"] = df.response.str.len()
df["prompt_sha1"] = [E.sha1(E.norm(p)) for p in df.prompt]  # 归一化后的指令指纹：评测集隔离、去重、防泄漏都用它

rng = np.random.default_rng(args.seed)
idx = rng.permutation(len(df))[: args.heldout]  # 随机打乱后取前 heldout 个
hold = df.iloc[idx].copy()
hold["split"] = ["dev" if k % 2 == 0 else "test" for k in range(len(hold))]  # 交替分成 dev 和 test
held_sha = set(hold.prompt_sha1)
pool = df[~df.prompt_sha1.isin(held_sha)].reset_index(drop=True)  # 指令和评测集相同的全部移出训练池，不只是被抽中的那条
hold = hold[["conv_id", "source", "split", "prompt", "response", "prompt_sha1"]].reset_index(drop=True)

ev = []
for k, r in enumerate(load_dataset("google/IFEval", split="train")):
    ev.append({"eval_name": "ifeval", "idx": k, "prompt": r["prompt"], "meta": json.dumps({"ids": r["instruction_id_list"], "kwargs": r["kwargs"]})})  # meta 存判分需要的指令类型和参数
for k, r in enumerate(load_dataset("HuggingFaceH4/mt_bench_prompts", split="train")):
    ev.append({"eval_name": "mt_bench", "idx": k, "prompt": " ".join(r["prompt"]), "meta": json.dumps({"category": r.get("category")})})  # MT-Bench 每题两轮，拼成一段只用于查污染
ev = pd.DataFrame(ev)

E.write(pool, "01_raw")
E.write(hold, "01_raw", "heldout.parquet")
E.write(ev, "01_raw", "evals.parquet")
print(f"训练池 {len(pool)} 条（因与评测集指令相同移出 {len(df) - len(pool) - 0} 条，含被抽中的）· 评测集 dev {int((hold.split == 'dev').sum())} / test {int((hold.split == 'test').sum())} · 公开评测题 {ev.eval_name.value_counts().to_dict()}")
print("各来源：", pool.source.value_counts().to_dict(), "· 平均轮数：", pool.groupby("source").n_turns.mean().round(1).to_dict())
print("回答字符数分位数：", pool.response_chars.quantile([.1, .5, .9, .99]).astype(int).to_dict(), f"· 耗时 {time.time() - t0:.0f}s")
