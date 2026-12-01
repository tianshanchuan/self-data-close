#!/usr/bin/env python3
"""2 层 decoder-only Transformer 在模运算表上训练，逐 step 记下 train/val loss 与 accuracy。

顿悟点：val_acc 首次 ≥ 0.95，且从该点到结束都 ≥ 0.90。
过拟合点：train_acc 首次 ≥ 0.99。
"""
import argparse
import json
import os
import random
import time

import torch
import torch.nn as nn
import torch.nn.functional as F

from _common import write_json_atomic, write_jsonl_atomic

SEQ_LEN = 4  # 输入 token：a, op, b, =
D_MODEL = 128
N_LAYERS = 2
N_HEADS = 4
BATCH = 512
OVERFIT_AT = 0.99  # train_acc 到顶
GROK_HI = 0.95  # val_acc 跃升线
GROK_LO = 0.90  # 跃升之后不许跌破


def set_seed(seed):
    random.seed(seed)
    torch.manual_seed(seed)


def device_of():
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")  # 本机没有 MPS 时退回 CPU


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
        path = os.path.dirname(path)  # 平台有时把输入钉成单个文件
    train_p = os.path.join(path, "train.jsonl")
    val_p = os.path.join(path, "val.jsonl")
    if not os.path.isfile(train_p) or not os.path.isfile(val_p):
        raise SystemExit(f"数据集里没有 train.jsonl / val.jsonl：{path}（先跑 grok.gen-algo）")
    report_p = os.path.join(path, "gen_report.json")
    report = {}
    if os.path.isfile(report_p):
        report = json.load(open(report_p, encoding="utf-8"))
    return load_jsonl(train_p), load_jsonl(val_p), report


def resolve_train_dir(path):
    if os.path.isfile(path):
        path = os.path.dirname(path)
    return path


def load_curve(path):
    return load_jsonl(path) if os.path.isfile(path) else []


def to_tensors(rows, p):
    op_id, eq_id = p, p + 1  # 数字 token 是 0..p-1，运算和等号另占两个 id
    xs = torch.tensor([[r["a"], op_id, r["b"], eq_id] for r in rows], dtype=torch.long)
    ys = torch.tensor([int(r["c"]) for r in rows], dtype=torch.long)
    return xs, ys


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


def grok_step(curve):
    """val_acc 首次 ≥ 0.95，且其后每个记录点都 ≥ 0.90。"""
    for i, r in enumerate(curve):
        if r["val_acc"] < GROK_HI:
            continue
        if all(x["val_acc"] >= GROK_LO for x in curve[i:]):
            return r["step"]
    return None


def verdict_of(curve):
    if grok_step(curve) is not None:
        return "已顿悟"
    if overfit_step(curve) is not None:
        return "尚未顿悟"
    return "训练不足"


class Block(nn.Module):
    def __init__(self, d_model, n_heads):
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
        y = F.scaled_dot_product_attention(q, k, v, is_causal=True)  # 只让每个位置看见自己和左边
        y = self.proj(y.transpose(1, 2).contiguous().view(b, t, c))
        x = x + y
        return x + self.fc2(F.relu(self.fc1(self.ln2(x))))


class GrokkTransformer(nn.Module):
    def __init__(self, vocab, d_model=D_MODEL, n_layers=N_LAYERS, n_heads=N_HEADS):
        super().__init__()
        self.tok = nn.Embedding(vocab, d_model)
        self.pos = nn.Embedding(SEQ_LEN, d_model)
        self.blocks = nn.ModuleList(Block(d_model, n_heads) for _ in range(n_layers))
        self.ln = nn.LayerNorm(d_model)
        self.head = nn.Linear(d_model, vocab, bias=False)
        nn.init.normal_(self.tok.weight, std=0.02)
        nn.init.normal_(self.pos.weight, std=0.02)

    def forward(self, x):
        pos = torch.arange(x.size(1), device=x.device)
        h = self.tok(x) + self.pos(pos)
        for block in self.blocks:
            h = block(h)
        return self.head(self.ln(h[:, -1]))  # 只在「=」的位置预测结果 token


def adamw(model, lr, weight_decay):
    decay, nodecay = [], []
    for name, param in model.named_parameters():
        if not param.requires_grad:
            continue
        (decay if param.ndim >= 2 else nodecay).append(param)  # 矩阵做衰减，偏置和 LayerNorm 不做
    return torch.optim.AdamW(
        [{"params": decay, "weight_decay": weight_decay}, {"params": nodecay, "weight_decay": 0.0}],
        lr=lr,
        betas=(0.9, 0.98),
    )


@torch.inference_mode()
def evaluate(model, xs, ys, device):
    model.eval()
    total_loss, correct, n = 0.0, 0, xs.size(0)
    for i in range(0, n, 4096):
        xb = xs[i:i + 4096].to(device)
        yb = ys[i:i + 4096].to(device)
        logits = model(xb)
        total_loss += F.cross_entropy(logits, yb, reduction="sum").item()
        correct += (logits.argmax(-1) == yb).sum().item()
    model.train()
    return total_loss / max(n, 1), correct / max(n, 1)


def fit(train_rows, val_rows, p, steps, weight_decay, lr, log_every, seed, batch=BATCH):
    if not train_rows or not val_rows:
        raise SystemExit("train 或 val 是空的")
    set_seed(seed)
    device = device_of()
    vocab = p + 2
    xs, ys = to_tensors(train_rows, p)
    xv, yv = to_tensors(val_rows, p)
    model = GrokkTransformer(vocab).to(device)
    opt = adamw(model, lr, weight_decay)
    bs = min(batch, xs.size(0))
    curve = []

    def log(step):
        tl, ta = evaluate(model, xs, ys, device)
        vl, va = evaluate(model, xv, yv, device)
        if not (tl == tl and vl == vl):  # NaN
            raise SystemExit(f"step {step} 损失变成 NaN，训练中止")
        row = round_row(step, tl, ta, vl, va)
        curve.append(row)
        print(f"step {step}  train_loss={row['train_loss']:.4f} train_acc={row['train_acc']:.4f}  val_loss={row['val_loss']:.4f} val_acc={row['val_acc']:.4f}", flush=True)
        return row

    t0 = time.time()
    print(f"设备 {device}  词表 {vocab}  层数 {N_LAYERS}  宽度 {D_MODEL}  头数 {N_HEADS}  batch {bs}  steps {steps}  wd {weight_decay}  lr {lr}", flush=True)
    log(0)  # 训练前的随机初始化，曲线从这里起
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
        loss = F.cross_entropy(model(xb), yb)
        loss.backward()
        opt.step()
        if step % log_every == 0 or step == steps:
            log(step)
    last = curve[-1]
    gstep = grok_step(curve)
    ostep = overfit_step(curve)
    summary = {
        "verdict": verdict_of(curve),
        "grokked": gstep is not None,
        "grok_step": gstep,
        "overfit_step": ostep,
        "final_train_loss": last["train_loss"],
        "final_train_acc": last["train_acc"],
        "final_val_loss": last["val_loss"],
        "final_val_acc": last["val_acc"],
        "steps": steps,
        "logged_points": len(curve),
        "weight_decay": weight_decay,
        "lr": lr,
        "log_every": log_every,
        "batch": bs,
        "seed": seed,
        "p": p,
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "device": device.type,
        "d_model": D_MODEL,
        "n_layers": N_LAYERS,
        "n_heads": N_HEADS,
        "rule": "顿悟 = val_acc 首次 ≥0.95 且其后始终 ≥0.90；过拟合 = train_acc 首次 ≥0.99",
        "elapsed_s": round(time.time() - t0, 3),
    }
    return curve, summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--weight-decay", type=float, default=1.0)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--log-every", type=int, default=100)
    args = ap.parse_args()
    if args.steps < 1 or args.log_every < 1:
        raise SystemExit("steps 和 log_every 至少为 1")
    train_rows, val_rows, report = resolve_dataset(args.dataset)
    p = int(report.get("p") or train_rows[0]["p"])
    seed = int(report.get("seed", 42))
    curve, summary = fit(train_rows, val_rows, p, args.steps, args.weight_decay, args.lr, args.log_every, seed)
    summary.update({
        "op": report.get("op"),
        "train_frac": report.get("train_frac"),
        "split_hash": report.get("split_hash"),
        "dataset": os.path.abspath(args.dataset if os.path.isdir(args.dataset) else os.path.dirname(args.dataset)),
    })
    os.makedirs(args.out, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out, "train_curve.jsonl"), curve)  # 每个 step 一行，不是训完只留一份汇总
    write_json_atomic(os.path.join(args.out, "train_report.json"), summary)
    print(f"判定 {summary['verdict']}  过拟合点 {summary['overfit_step']}  顿悟点 {summary['grok_step']}  用时 {summary['elapsed_s']}s")
    print(f"已写入 {args.out}/train_curve.jsonl （{len(curve)} 行）与 train_report.json")


if __name__ == "__main__":
    main()
