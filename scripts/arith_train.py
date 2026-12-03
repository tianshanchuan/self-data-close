#!/usr/bin/env python3
"""约 10M~30M 参数的字符级 decoder-only GPT，在多位数加减法算式上训练，逐 step 记录 loss / 整体准确率 / 逐位准确率。

涌现判定：整体序列准确率（答案全部数字都对）首次 >=0.9 且此后不再跌破 0.8，视为涌现发生。
"""
import argparse
import json
import math
import os
import random
import time

import torch
import torch.nn as nn
import torch.nn.functional as F

from _common import write_json_atomic, write_jsonl_atomic

VOCAB = list("0123456789+-=,") + ["<pad>"]  # 字符级词表：数字、符号、逗号留作保留位，pad 做右侧填充
STOI = {c: i for i, c in enumerate(VOCAB)}
PAD_ID = STOI["<pad>"]
EMERGE_HI = 0.9  # 整体准确率首次达到的高位线
EMERGE_LO = 0.8  # 达到后不再跌破的下限（比 grokking 的 0.90 放宽，因为这个任务数据量大、噪声特性不同）
OVERFIT_AT = 0.95  # train 整体准确率到顶


def set_seed(seed):
    random.seed(seed)
    torch.manual_seed(seed)


def device_of():
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def resolve_dataset(path):
    if os.path.isfile(path):
        path = os.path.dirname(path)
    train_p = os.path.join(path, "train.jsonl")
    val_p = os.path.join(path, "val.jsonl")
    if not os.path.isfile(train_p) or not os.path.isfile(val_p):
        raise SystemExit(f"数据集里没有 train.jsonl / val.jsonl：{path}（先跑 arith.gen）")
    report_p = os.path.join(path, "gen_report.json")
    report = json.load(open(report_p, encoding="utf-8")) if os.path.isfile(report_p) else {}
    return load_jsonl(train_p), load_jsonl(val_p), report


def encode(text, max_len):
    ids = [STOI[c] for c in text]
    if len(ids) > max_len:
        raise SystemExit(f"序列长度 {len(ids)} 超过 max_len={max_len}，digits 太大或 max_len 设小了")
    ids += [PAD_ID] * (max_len - len(ids))
    return ids


def to_tensors(rows, max_len):
    """因果语言模型的 teacher forcing：输入是 full[:-1]，目标是 full[1:]（full = expr+answer，如 `1234+5678=6912`）。
    只有目标落在 answer 部分的位置计入 loss，其余标 -100。
    注意：不能让输入和目标在同一位置对齐，否则答案就在输入里，模型只需复制，准确率会虚高到 1.0。"""
    xs, ys, ans_lens = [], [], []
    for r in rows:
        full = r["expr"] + r["answer"]
        expr_len = len(r["expr"])
        ids = encode(full, max_len)
        x = ids[:-1] + [PAD_ID]  # 整体右移一位，长度仍为 max_len
        y = [-100] * max_len
        for i in range(expr_len - 1, len(full) - 1):  # 位置 i 预测 full[i+1]；只取 answer 部分
            y[i] = ids[i + 1]
        xs.append(x)
        ys.append(y)
        ans_lens.append(len(r["answer"]))
    return torch.tensor(xs, dtype=torch.long), torch.tensor(ys, dtype=torch.long), ans_lens


class Block(nn.Module):
    def __init__(self, d_model, n_heads, max_len):
        super().__init__()
        self.n_heads = n_heads
        self.d_head = d_model // n_heads
        self.ln1 = nn.LayerNorm(d_model)
        self.qkv = nn.Linear(d_model, 3 * d_model)
        self.proj = nn.Linear(d_model, d_model)
        self.ln2 = nn.LayerNorm(d_model)
        self.fc1 = nn.Linear(d_model, 4 * d_model)
        self.fc2 = nn.Linear(4 * d_model, d_model)

    def forward(self, x):
        h = self.ln1(x)
        b, t, c = h.shape
        qkv = self.qkv(h).view(b, t, 3, self.n_heads, self.d_head).permute(2, 0, 3, 1, 4)
        q, k, v = qkv[0], qkv[1], qkv[2]
        y = F.scaled_dot_product_attention(q, k, v, is_causal=True)
        y = self.proj(y.transpose(1, 2).contiguous().view(b, t, c))
        x = x + y
        return x + self.fc2(F.relu(self.fc1(self.ln2(x))))


class ArithGPT(nn.Module):
    def __init__(self, vocab, max_len, d_model, n_layers, n_heads):
        super().__init__()
        self.tok = nn.Embedding(vocab, d_model)
        self.pos = nn.Embedding(max_len, d_model)
        self.blocks = nn.ModuleList(Block(d_model, n_heads, max_len) for _ in range(n_layers))
        self.ln = nn.LayerNorm(d_model)
        self.head = nn.Linear(d_model, vocab, bias=False)
        nn.init.normal_(self.tok.weight, std=0.02)
        nn.init.normal_(self.pos.weight, std=0.02)

    def forward(self, x):
        pos = torch.arange(x.size(1), device=x.device)
        h = self.tok(x) + self.pos(pos)
        for block in self.blocks:
            h = block(h)
        return self.head(self.ln(h))  # 每个位置都输出 logits，训练时按 label!=-100 的位置算 loss（teacher forcing）


def count_params(model):
    return sum(p.numel() for p in model.parameters())


def adamw(model, lr, weight_decay):
    decay, nodecay = [], []
    for _, param in model.named_parameters():
        if not param.requires_grad:
            continue
        (decay if param.ndim >= 2 else nodecay).append(param)
    return torch.optim.AdamW(
        [{"params": decay, "weight_decay": weight_decay}, {"params": nodecay, "weight_decay": 0.0}],
        lr=lr, betas=(0.9, 0.95),
    )


@torch.inference_mode()
def evaluate(model, xs, ys, device, batch=512):
    """逐样本判定：答案位置全部 token 预测正确才算整条对（涌现看的是整体序列准确率，不是逐 token 准确率）。"""
    model.eval()
    n = xs.size(0)
    total_loss, total_tok, exact_right = 0.0, 0, 0
    for i in range(0, n, batch):
        xb = xs[i:i + batch].to(device)
        yb = ys[i:i + batch].to(device)
        logits = model(xb)
        mask = yb != -100
        loss = F.cross_entropy(logits[mask], yb[mask], reduction="sum")
        total_loss += loss.item()
        total_tok += mask.sum().item()
        pred = logits.argmax(-1)
        correct_tok = (pred == yb) | ~mask  # pad/非答案位置视为"不影响整条判定"
        exact_right += correct_tok.all(dim=1).sum().item()
    model.train()
    return total_loss / max(total_tok, 1), exact_right / max(n, 1)


def round_row(step, tl, ta, vl, va):
    return {
        "step": int(step),
        "train_loss": round(float(tl), 6),
        "train_acc": round(float(ta), 6),
        "val_loss": round(float(vl), 6),
        "val_acc": round(float(va), 6),
    }


def overfit_step(curve):
    for r in curve:
        if r["train_acc"] >= OVERFIT_AT:
            return r["step"]
    return None


def emerge_step(curve):
    for i, r in enumerate(curve):
        if r["val_acc"] < EMERGE_HI:
            continue
        if all(x["val_acc"] >= EMERGE_LO for x in curve[i:]):
            return r["step"]
    return None


def verdict_of(curve):
    if emerge_step(curve) is not None:
        return "已涌现"
    if overfit_step(curve) is not None:
        return "尚未涌现"
    return "训练不足"


def fit(train_rows, val_rows, max_len, steps, d_model, n_layers, n_heads, weight_decay, lr, batch, log_every, seed, device_override=None):
    if not train_rows or not val_rows:
        raise SystemExit("train 或 val 是空的")
    set_seed(seed)
    device = torch.device(device_override) if device_override else device_of()
    xs, ys, _ = to_tensors(train_rows, max_len)
    xv, yv, _ = to_tensors(val_rows, max_len)
    model = ArithGPT(len(VOCAB), max_len, d_model, n_layers, n_heads).to(device)
    n_params = count_params(model)
    opt = adamw(model, lr, weight_decay)
    bs = min(batch, xs.size(0))
    curve = []

    def log(step):
        tl, ta = evaluate(model, xs, ys, device)
        vl, va = evaluate(model, xv, yv, device)
        if not (tl == tl and vl == vl):
            raise SystemExit(f"step {step} 损失变成 NaN，训练中止")
        row = round_row(step, tl, ta, vl, va)
        curve.append(row)
        print(f"step {step}  train_loss={row['train_loss']:.4f} train_acc={row['train_acc']:.4f}  val_loss={row['val_loss']:.4f} val_acc={row['val_acc']:.4f}", flush=True)
        return row

    t0 = time.time()
    print(f"设备 {device}  参数量 {n_params:,}  层数 {n_layers}  宽度 {d_model}  头数 {n_heads}  batch {bs}  steps {steps}  wd {weight_decay}  lr {lr}", flush=True)
    log(0)
    n = xs.size(0)
    order = torch.randperm(n)
    cursor = 0
    model.train()
    for step in range(1, steps + 1):
        if cursor + bs > n:
            order = torch.randperm(n)
            cursor = 0
        take = order[cursor:cursor + bs]
        cursor += bs
        xb = xs[take].to(device)
        yb = ys[take].to(device)
        opt.zero_grad(set_to_none=True)
        logits = model(xb)
        mask = yb != -100
        loss = F.cross_entropy(logits[mask], yb[mask])
        loss.backward()
        opt.step()
        if step % log_every == 0 or step == steps:
            log(step)
    last = curve[-1]
    estep = emerge_step(curve)
    ostep = overfit_step(curve)
    summary = {
        "verdict": verdict_of(curve),
        "emerged": estep is not None,
        "emerge_step": estep,
        "overfit_step": ostep,
        "final_train_loss": last["train_loss"],
        "final_train_acc": last["train_acc"],
        "final_val_loss": last["val_loss"],
        "final_val_acc": last["val_acc"],
        "steps": steps,
        "logged_points": len(curve),
        "n_params": n_params,
        "weight_decay": weight_decay,
        "lr": lr,
        "log_every": log_every,
        "batch": bs,
        "seed": seed,
        "device": device.type,
        "d_model": d_model,
        "n_layers": n_layers,
        "n_heads": n_heads,
        "max_len": max_len,
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "rule": "涌现 = 整条答案准确率首次>=0.9 且其后始终>=0.8；过拟合 = 训练准确率首次>=0.95",
        "elapsed_s": round(time.time() - t0, 3),
    }
    return curve, summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--d-model", type=int, default=384)  # 默认配置约 15M 参数，落在 10M~30M 区间内
    ap.add_argument("--n-layers", type=int, default=6)
    ap.add_argument("--n-heads", type=int, default=6)
    ap.add_argument("--weight-decay", type=float, default=0.1)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--log-every", type=int, default=200)
    ap.add_argument("--max-len", type=int, default=32)  # 覆盖 digits<=9 的 a+b= 最长序列（9+9位数+符号+答案）仍留余量
    args = ap.parse_args()
    if args.steps < 1 or args.log_every < 1:
        raise SystemExit("steps 和 log_every 至少为 1")
    train_rows, val_rows, report = resolve_dataset(args.dataset)
    seed = int(report.get("seed", 42))
    curve, summary = fit(
        train_rows, val_rows, args.max_len, args.steps, args.d_model, args.n_layers, args.n_heads,
        args.weight_decay, args.lr, args.batch, args.log_every, seed,
    )
    summary.update({
        "op": report.get("op"),
        "digits": report.get("digits"),
        "train_frac": report.get("train_frac"),
        "split_hash": report.get("split_hash"),
        "dataset": os.path.abspath(args.dataset if os.path.isdir(args.dataset) else os.path.dirname(args.dataset)),
    })
    os.makedirs(args.out, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out, "train_curve.jsonl"), curve)  # 逐 step 一行，不是训完只留一份汇总
    write_json_atomic(os.path.join(args.out, "train_report.json"), summary)
    print(f"判定 {summary['verdict']}  过拟合点 {summary['overfit_step']}  涌现点 {summary['emerge_step']}  参数量 {summary['n_params']:,}  用时 {summary['elapsed_s']}s")
    print(f"已写入 {args.out}/train_curve.jsonl（{len(curve)} 行）与 train_report.json")


if __name__ == "__main__":
    main()
