#!/usr/bin/env python3
"""生成模运算表 a∘b mod p，按固定种子拆成 train/val。重跑同参数则划分不变。"""
import argparse
import hashlib
import os
import random
import time

from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic

OP_DEF = {
    "add": "(a + b) mod p",
    "mul": "(a * b) mod p",
    "permute": "π[(a + b) mod p]，π 由 seed+1 固定，与模加法同构",
}


def apply_op(op, a, b, p, perm):
    if op == "add":
        return (a + b) % p
    if op == "mul":
        return (a * b) % p
    return perm[(a + b) % p]  # permute：只打乱结果标签，运算结构仍是模加法


def build_table(p, op, seed, train_frac):
    """全表 + 固定种子划分。置换用 seed+1，不消耗划分用的随机数。"""
    if p < 2:
        raise SystemExit("p 至少为 2")
    if op not in OP_DEF:
        raise SystemExit(f"不认识的运算：{op}（只能是 add / mul / permute）")
    perm = list(range(p))
    random.Random(seed + 1).shuffle(perm)
    rows = []
    for a in range(p):
        for b in range(p):
            rows.append({"a": a, "b": b, "c": apply_op(op, a, b, p, perm), "op": op, "p": p})
    order = list(range(len(rows)))
    random.Random(seed).shuffle(order)
    n_train = int(round(len(rows) * float(train_frac)))
    n_train = min(max(n_train, 1), len(rows) - 1)  # 训练、验证都至少留 1 条
    train_ids = set(order[:n_train])
    train, val = [], []
    for i, row in enumerate(rows):
        row["split"] = "train" if i in train_ids else "val"  # 就地标记，all.jsonl 和哈希用的是同一批行
        (train if i in train_ids else val).append(row)
    return rows, train, val


def split_hash(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['a']},{r['b']},{r['c']},{r['split']}\n".encode())
    return h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--p", type=int, default=97)
    ap.add_argument("--op", choices=["add", "mul", "permute"], default="add")
    ap.add_argument("--train-frac", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if not 0 < args.train_frac < 1:
        raise SystemExit("train_frac 必须在 (0, 1) 内")

    rows, train, val = build_table(args.p, args.op, args.seed, args.train_frac)
    digest = split_hash(rows)
    report = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "p": args.p,
        "op": args.op,
        "op_def": OP_DEF[args.op],
        "train_frac": args.train_frac,
        "seed": args.seed,
        "total": len(rows),
        "train_rows": len(train),
        "val_rows": len(val),
        "split_hash": digest,
        "reproducible": "同 p + op + train_frac + seed → split_hash 不变",
    }
    card = "\n".join([
        "# 算法数据集卡片 · 模运算表",
        "",
        f"- 运算：`{args.op}` = {OP_DEF[args.op]}",
        f"- 模数 p：{args.p}（全表 {len(rows)} 条 = p×p）",
        f"- 训练集比例：{args.train_frac}（seed={args.seed}）",
        f"- train / val：{len(train)} / {len(val)}",
        f"- split_hash：`{digest}`（同参数重跑应一致）",
        "",
        "每行是一条 `a ∘ b = c`。train 与 val 不重叠，覆盖整张运算表。",
        "",
    ])
    os.makedirs(args.out, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out, "all.jsonl"), rows)
    write_jsonl_atomic(os.path.join(args.out, "train.jsonl"), train)
    write_jsonl_atomic(os.path.join(args.out, "val.jsonl"), val)
    write_json_atomic(os.path.join(args.out, "gen_report.json"), report)
    write_text_atomic(os.path.join(args.out, "DATASET_CARD.md"), card)
    print(f"模数 p={args.p} 运算={args.op} 全表 {len(rows)} 条 → train {len(train)} / val {len(val)}")
    print(f"划分哈希 {digest}（同 seed 重跑不变）")
    print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
