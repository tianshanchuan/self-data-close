#!/usr/bin/env python3
"""构建 n6 需要的 replay.txt：每行一段中文通用语料。

为什么不让模型自己编：replay 的唯一作用是把基座「原本就会的通用中文」在 CPT 里复习一遍，
语料必须代表人类写的通用中文这个目标分布。用 LLM 生成等于拿模型自己的输出再训一遍自己，
分布会收窄、风格会自我强化，防遗忘的效果反而变差，还可能把幻觉写进权重。

用法：
  python scripts/build_replay.py --src tmp/replay_raw/wiki.json \
      --out ../../data/projects/p-0149a2/inputs/novel/replay.txt --target-chars 3300000

数据源：0xDing/wikipedia-cn-20230720-filtered（cc-by-sa-3.0，25.4 万条中文维基词条）
  HF_ENDPOINT=https://hf-mirror.com 时可直接下载：
  curl -L -o tmp/replay_raw/wiki.json \
    https://hf-mirror.com/datasets/0xDing/wikipedia-cn-20230720-filtered/resolve/main/wikipedia-cn-20230720-filtered.json
"""
import argparse
import hashlib
import json
import os
import random
import re

TEXT_KEYS = ("completion", "text", "content", "article", "body")
MIN_CHARS = 200
MAX_CHARS = 4000
WS = re.compile(r"[ \t\u3000]+")


def pick_text(row):
    for k in TEXT_KEYS:
        v = row.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def clean(text):
    """压平空白、丢掉目录/参考文献这类结构性残渣，保留自然段。"""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = WS.sub(" ", t)
    paras = []
    for p in t.split("\n"):
        p = p.strip()
        if len(p) < 40:          # 标题、空行、脚注碎片
            continue
        if p.startswith(("参考", "参见", "外部链接", "注释", "参考文献", "分类", "目录")):
            continue
        paras.append(p)
    t = "".join(paras)
    t = re.sub(r"\s+", "", t)     # 段内不留换行：replay.txt 一行就是一段
    return t.strip()


def load_rows(path):
    """支持三种落盘形态：json 数组 / jsonl / parquet。"""
    if path.endswith(".parquet"):
        import pandas as pd
        return pd.read_parquet(path).to_dict("records")
    if path.endswith(".jsonl"):
        return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="语料文件：json 数组 / jsonl / parquet")
    ap.add_argument("--out", required=True, help="replay.txt 输出路径")
    ap.add_argument("--target-chars", type=int, default=3_300_000,
                    help="目标字数（中文 1.36 字/token，330 万字 ≈ 240 万 token）")
    ap.add_argument("--min-chars", type=int, default=MIN_CHARS)
    ap.add_argument("--max-chars", type=int, default=MAX_CHARS)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--chars-per-token", type=float, default=1.3593)
    a = ap.parse_args()

    rows = load_rows(a.src)
    if not isinstance(rows, list):
        raise SystemExit("--src 解析后不是行列表")
    rng = random.Random(a.seed)
    rng.shuffle(rows)

    seen, kept, total, dropped = set(), [], 0, {"short": 0, "long": 0, "dup": 0, "empty": 0}
    for row in rows:
        t = clean(pick_text(row))
        if not t:
            dropped["empty"] += 1
            continue
        if len(t) < a.min_chars:
            dropped["short"] += 1
            continue
        if len(t) > a.max_chars:
            cut = t[:a.max_chars]
            t = cut[:cut.rfind("。") + 1] if "。" in cut else cut
            dropped["long"] += 1
        h = hashlib.sha256(t.encode("utf-8")).hexdigest()
        if h in seen:
            dropped["dup"] += 1
            continue
        seen.add(h)
        kept.append(t)
        total += len(t)
        if total >= a.target_chars:
            break

    if total < a.target_chars * 0.95:
        raise SystemExit(f"合格语料只有 {total} 字，不足目标 {a.target_chars} 的 95%；"
                         f"语料太少会让 n6 反复循环 replay（replay_cycles 会很高）")

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for t in kept:
            f.write(t + "\n")

    est_tokens = int(total / a.chars_per_token)
    print(f"写出 {a.out}")
    print(f"  行数 {len(kept)}  字数 {total}  估算 token {est_tokens}（{a.chars_per_token} 字/token）")
    print(f"  丢弃 {dropped}")


if __name__ == "__main__":
    main()
