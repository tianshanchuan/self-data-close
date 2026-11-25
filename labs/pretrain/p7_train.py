"""第 7 步：数据消融——同一个小 GPT、同样的 token 预算，只换训练数据，在固定验证集上比 loss。

模型：约 2000 万参数的 GPT（6 层、384 维、6 头、上下文 256，参考 nanoGPT 的写法），Mac MPS 上每个方案约 30–60 分钟。
公平性：模型结构、超参、步数、随机种子都相同；验证集是第 1 步留出的固定 2000 篇，所有方案都在它上面评估。
评估：每隔 --eval-every 步在验证集固定的 --eval-batches 个批次上算平均 loss；最终把逐批 loss 存下来，
     第 7 步对比脚本用它做配对 bootstrap 置信区间。

运行：python labs/pretrain/p7_train.py --recipe raw
      python labs/pretrain/p7_train.py --recipe edu3
      python labs/pretrain/p7_train.py --recipe edu3 --seed 1        （换种子复现，看差异是否稳定）
"""
import argparse
import json
import math
import os
import time

import numpy as np
import torch
import torch.nn as nn  # 神经网络的各种层
import torch.nn.functional as F  # 损失函数、注意力等函数式接口

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--recipe", required=True)  # required=True：必须提供，否则报错
ap.add_argument("--steps", type=int, default=3000)  # 训练步数
ap.add_argument("--batch", type=int, default=32)  # 每步多少个样本
ap.add_argument("--ctx", type=int, default=256)  # 上下文长度：每个样本多少个 token
ap.add_argument("--layers", type=int, default=6)  # Transformer 层数
ap.add_argument("--dim", type=int, default=384)  # 隐藏维度
ap.add_argument("--heads", type=int, default=6)  # 注意力头数，dim 必须能被它整除
ap.add_argument("--lr", type=float, default=6e-4)  # 最大学习率；6e-4 即 0.0006
ap.add_argument("--eval-every", type=int, default=250)
ap.add_argument("--eval-batches", type=int, default=100)
ap.add_argument("--seed", type=int, default=0)
args = ap.parse_args()
torch.manual_seed(args.seed)  # 固定 PyTorch 随机种子：模型初始化可复现
np.random.seed(args.seed)
dev = "mps" if torch.backends.mps.is_available() else "cpu"

train = np.memmap(os.path.join(E.STEP["05_mix"], args.recipe, "train.bin"), dtype=np.uint16, mode="r")  # memmap：把文件映射成数组，用到哪段才从磁盘读哪段，不一次性载入内存
val = np.memmap(os.path.join(E.STEP["05_mix"], "val.bin"), dtype=np.uint16, mode="r")
VOCAB = 50304  # 词表大小：GPT-2 的 50257 补齐到 64 的倍数，GPU 上算得更快


def batch(data, rng):
    """随机取 batch 个长度 ctx 的片段；y 是 x 右移一位（预测下一个 token）。"""
    ix = rng.integers(0, len(data) - args.ctx - 1, args.batch)  # 随机取 batch 个起点
    x = torch.stack([torch.from_numpy(data[i:i + args.ctx].astype(np.int64)) for i in ix])  # 每个起点取 ctx 个 token；stack 叠成 (batch, ctx) 的张量；int64 是 PyTorch 做索引要求的类型
    y = torch.stack([torch.from_numpy(data[i + 1:i + 1 + args.ctx].astype(np.int64)) for i in ix])  # 目标：同一段往后错一位，即每个位置的"下一个 token"
    return x.to(dev), y.to(dev)  # 搬到 GPU 上


class Block(nn.Module):  # 继承 nn.Module，PyTorch 会自动管理里面的参数
    """一个 Transformer 层：因果自注意力 + MLP，前置 LayerNorm。"""

    def __init__(self, d, h):
        super().__init__()  # 调用父类的初始化，必须写
        self.ln1, self.ln2 = nn.LayerNorm(d), nn.LayerNorm(d)  # 两个层归一化
        self.qkv, self.proj, self.h = nn.Linear(d, 3 * d), nn.Linear(d, d), h  # qkv 一次算出 Q、K、V 三份；proj 把注意力结果投影回原维度
        self.mlp = nn.Sequential(nn.Linear(d, 4 * d), nn.GELU(), nn.Linear(4 * d, d))  # Sequential 按顺序串起几层：升维 4 倍 → 激活 → 降回原维度

    def forward(self, x):  # 前向计算：写 block(x) 时自动调用
        B, T, C = x.shape  # 批大小、序列长度、维度
        q, k, v = self.qkv(self.ln1(x)).split(C, dim=2)  # 沿最后一维切成三等份
        q, k, v = (t.view(B, T, self.h, C // self.h).transpose(1, 2) for t in (q, k, v))  # 拆成多个头：view 改形状为 (B,T,头数,每头维度)，transpose 交换成 (B,头数,T,每头维度)
        a = F.scaled_dot_product_attention(q, k, v, is_causal=True).transpose(1, 2).reshape(B, T, C)  # PyTorch 内置注意力；is_causal=True 让每个位置只能看前面的 token；再把多个头合并回 (B,T,C)
        x = x + self.proj(a)  # 残差连接：输出 = 输入 + 变换结果
        return x + self.mlp(self.ln2(x))


class GPT(nn.Module):
    def __init__(self):
        super().__init__()
        self.tok, self.pos = nn.Embedding(VOCAB, args.dim), nn.Embedding(args.ctx, args.dim)  # 词向量表、位置向量表
        self.blocks = nn.ModuleList([Block(args.dim, args.heads) for _ in range(args.layers)])  # ModuleList：让 PyTorch 识别列表里的层并管理其参数
        self.ln, self.head = nn.LayerNorm(args.dim), nn.Linear(args.dim, VOCAB, bias=False)  # 输出层：隐藏向量 → 每个词的分数
        self.head.weight = self.tok.weight  # 输入、输出共用一套词向量，减少参数

    def forward(self, x, y=None):
        h = self.tok(x) + self.pos(torch.arange(x.shape[1], device=x.device))  # 词向量 + 位置向量；arange 生成 0..T-1 的位置编号
        for b in self.blocks:
            h = b(h)
        logits = self.head(self.ln(h))  # 每个位置对整个词表的打分
        return logits, (F.cross_entropy(logits.view(-1, VOCAB), y.view(-1)) if y is not None else None)  # 交叉熵 = 预测下一个 token 的平均负对数概率；view(-1, ...) 展平前两维，-1 表示自动推算


@torch.no_grad()  # 装饰器：整个函数里都不计算梯度
def evaluate(model):
    """在固定的验证批次上评估（种子固定，所有方案取到完全相同的批次），返回逐批 loss。"""
    model.eval()  # 推理模式
    rng = np.random.default_rng(12345)  # 固定种子 → 每次评估、每个方案取到完全相同的验证批次
    losses = [model(*batch(val, rng))[1].item() for _ in range(args.eval_batches)]  # *batch(...) 把 (x, y) 展开成两个参数；[1] 取 loss；item() 把张量转成 Python 数字
    model.train()  # 切回训练模式
    return losses


model = GPT().to(dev)
n_params = sum(p.numel() for p in model.parameters()) - model.pos.weight.numel()  # numel 是元素个数；按惯例参数量不计位置向量
opt = torch.optim.AdamW(model.parameters(), lr=args.lr, betas=(0.9, 0.95), weight_decay=0.1)  # AdamW 优化器，训练语言模型的常用选择
lr_at = lambda s: args.lr * min(1, (s + 1) / 200) * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1, s / args.steps))))  # 学习率计划：前 200 步线性预热，之后按余弦曲线从最大值降到 10%
rng = np.random.default_rng(args.seed)  # 训练取样用的随机数生成器
tokens_seen = args.steps * args.batch * args.ctx  # 本次训练一共看到的 token 数
print(f"方案 {args.recipe} · 参数 {n_params / 1e6:.1f}M · 训练集 {len(train):,} token · 本次训练 {tokens_seen:,} token（{tokens_seen / len(train):.2f} 个 epoch）· {dev}")
curve, t0 = [], time.time()
for step in range(args.steps + 1):
    if step % args.eval_every == 0 or step == args.steps:
        vl = evaluate(model)
        curve.append({"step": step, "val_loss": float(np.mean(vl))})
        print(f"  step {step:5d}  val_loss {curve[-1]['val_loss']:.4f}  {time.time() - t0:.0f}s")  # curve[-1] 取列表最后一个元素
    if step == args.steps:
        break  # 最后一次只评估、不再训练
    for g in opt.param_groups:
        g["lr"] = lr_at(step)  # 每一步手动设置学习率
    _, loss = model(*batch(train, rng))  # 前向：算出 loss
    opt.zero_grad(set_to_none=True)  # 清空上一步的梯度
    loss.backward()  # 反向传播，计算梯度
    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)  # 梯度裁剪：总范数超过 1 就按比例缩小，防止训练不稳定；函数名结尾的 _ 表示原地修改
    opt.step()  # 按梯度更新参数

d = os.path.join(E.STEP["07_ablation"], f"{args.recipe}_seed{args.seed}")
os.makedirs(d, exist_ok=True)
card = json.load(open(os.path.join(E.STEP["05_mix"], args.recipe, "card.json")))  # 把数据卡片一起存进结果，方便追溯用了哪份数据
json.dump({"recipe": args.recipe, "seed": args.seed, "params_M": round(n_params / 1e6, 1), "args": vars(args),
           "tokens_seen": tokens_seen, "curve": curve, "final_val_losses": vl, "data_card": card,
           "elapsed_s": int(time.time() - t0)}, open(os.path.join(d, "result.json"), "w"), indent=2)  # vars(args) 把参数对象转成字典；final_val_losses 是最后一次的逐批 loss，对比时做配对 bootstrap
print(f"结果：{d}/result.json · 最终验证 loss {np.mean(vl):.4f}")
