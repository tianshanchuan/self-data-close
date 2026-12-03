#!/usr/bin/env python3
"""生成多位数加减法算式语料（纯算式，不含自然语言），按固定种子拆成 train/val。"""
import argparse
import hashlib
import os
import random
import time

from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic

OP_SYMBOL = {"add": "+", "sub": "-"}  # 生成式任务：数字范围远大于穷举表，不能像 grok 的模运算一样枚举全量


def gen_example(op, digits, rng):
    lo, hi = 10 ** (digits - 1), 10 ** digits - 1  # 固定位数，不含前导0，和真实的"4位数加法"对齐
    a = rng.randint(lo, hi)
    b = rng.randint(lo, hi)
    if op == "sub" and b > a:
        a, b = b, a  # 减法约束为非负结果，避免负数token，和多数公开"加减法涌现"复现一致
    c = a + b if op == "add" else a - b
    expr = f"{a}{OP_SYMBOL[op]}{b}="
    return {"a": a, "b": b, "c": c, "op": op, "digits": digits, "expr": expr, "answer": str(c)}


def build_corpus(op, digits, n_total, seed, train_frac):
    rng = random.Random(seed)
    seen = set()  # 按 (a,b) 去重，避免 train/val 出现同一道题（train_frac 切分在"去重后的题目"上做，保证没有泄漏）
    rows = []
    attempts = 0
    while len(rows) < n_total and attempts < n_total * 20:
        attempts += 1
        r = gen_example(op, digits, rng)
        key = (r["a"], r["b"])
        if key in seen:
            continue
        seen.add(key)
        rows.append(r)
    if len(rows) < n_total:
        raise SystemExit(f"去重后只生成了 {len(rows)} 条，达不到 n_total={n_total}（digits 太小、题目空间不够大）")
    order = list(range(len(rows)))
    random.Random(seed + 1).shuffle(order)  # 切分用独立种子，不消耗生成用的随机数
    n_train = int(round(len(rows) * float(train_frac)))
    n_train = min(max(n_train, 1), len(rows) - 1)
    train_ids = set(order[:n_train])
    train, val = [], []
    for i, row in enumerate(rows):
        row["split"] = "train" if i in train_ids else "val"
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
    ap.add_argument("--op", choices=["add", "sub"], default="add")
    ap.add_argument("--digits", type=int, default=4)
    ap.add_argument("--n-total", type=int, default=200000)
    ap.add_argument("--train-frac", type=float, default=0.9)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if args.digits < 1 or args.digits > 9:
        raise SystemExit("digits 必须在 1~9 之间（9 位数加法已接近 int 精度边界，不再放大）")
    if not 0 < args.train_frac < 1:
        raise SystemExit("train_frac 必须在 (0, 1) 内")

    rows, train, val = build_corpus(args.op, args.digits, args.n_total, args.seed, args.train_frac)
    digest = split_hash(rows)
    report = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "op": args.op,
        "digits": args.digits,
        "n_total": len(rows),
        "train_frac": args.train_frac,
        "seed": args.seed,
        "train_rows": len(train),
        "val_rows": len(val),
        "split_hash": digest,
        "reproducible": "同 op + digits + n_total + train_frac + seed → split_hash 不变",
    }
    card = "\n".join([
        "# 算式语料卡片 · 多位数加减法",
        "",
        f"- 运算：{args.op}（{args.digits} 位数，不含前导0；sub 约束结果非负）",
        f"- 总量：{len(rows)} 条（按 (a,b) 去重，train/val 不重叠）",
        f"- train / val：{len(train)} / {len(val)}（train_frac={args.train_frac}，seed={args.seed}）",
        f"- split_hash：`{digest}`（同参数重跑应一致）",
        "",
        "每行是一条 `{a, b, c, op, digits, expr, answer, split}`；expr 是输入给模型的算式文本（如 `1234+5678=`），answer 是期望续写的答案文本。",
        "",
    ])
    os.makedirs(args.out, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out, "all.jsonl"), rows)
    write_jsonl_atomic(os.path.join(args.out, "train.jsonl"), train)
    write_jsonl_atomic(os.path.join(args.out, "val.jsonl"), val)
    write_json_atomic(os.path.join(args.out, "gen_report.json"), report)
    write_text_atomic(os.path.join(args.out, "DATASET_CARD.md"), card)
    print(f"{args.op} {args.digits}位数 共 {len(rows)} 条 → train {len(train)} / val {len(val)}")
    print(f"划分哈希 {digest}（同 seed 重跑不变）")
    print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
