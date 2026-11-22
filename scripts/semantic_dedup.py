#!/usr/bin/env python3
"""语义近似去重：字符 bigram TF-IDF 向量 + 余弦相似度聚类（演示语义级去重；生产可用 embedding）。"""
import argparse
import json
import math
import os
import re
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402


def tokens(text):
    s = re.sub(r"\s+", "", text.lower())
    return [s[i:i + 2] for i in range(max(0, len(s) - 1))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=0.72)
    args = ap.parse_args()

    import numpy as np

    t0 = time.time()
    need_input(args.input, "生成演示语料（quality.inputs）")
    rows = [json.loads(l) for l in open(args.input, encoding="utf-8") if l.strip()]
    docs = [r.get("text", "") for r in rows]
    toks = [tokens(d) for d in docs]

    # 词表与 idf
    df = {}
    for t in toks:
        for w in set(t):
            df[w] = df.get(w, 0) + 1
    n = len(docs)
    vocab = {w: i for i, w in enumerate(df)}
    idf = np.array([math.log((n + 1) / (df[w] + 1)) + 1 for w in vocab], dtype=np.float32)
    mat = np.zeros((n, len(vocab)), dtype=np.float32)
    for i, t in enumerate(toks):
        for w in t:
            mat[i, vocab[w]] += 1
    mat *= idf
    norm = np.linalg.norm(mat, axis=1, keepdims=True)
    mat = mat / np.maximum(norm, 1e-9)
    sims = np.zeros((n, n), dtype=np.float32)
    for i in range(n):
        sims[i] = mat @ mat[i]

    groups, used = [], set()
    for i in range(n):
        if i in used:
            continue
        members = [i]
        for j in range(i + 1, n):
            if j in used:
                continue
            if sims[i, j] >= args.threshold:
                members.append(j)
        if len(members) > 1:
            used.update(members)
            groups.append([rows[k].get("id", f"#{k}") for k in members])

    report = {
        "task": "语义近似去重（字符 bigram TF-IDF 余弦）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "docs": n,
        "threshold": args.threshold,
        "groups": len(groups),
        "duplicates": sum(len(g) - 1 for g in groups),
        "sample": [{"members": g[:8], "size": len(g)} for g in groups[:5]],
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_json_atomic(args.out, report)
    print(f"语料 {n} 条，相似度阈值 {args.threshold}")
    print(f"语义近似重复组：{len(groups)} 组，可去掉 {report['duplicates']} 条")
    for g in groups[:3]:
        print(f"  {g[:6]}（{len(g)} 条）")
    print(f"已写入 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
