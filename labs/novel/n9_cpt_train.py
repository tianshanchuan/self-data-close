#!/usr/bin/env python3
"""n9 持续预训练（CPT）。

- 直接读 n6 产出的 train_e{k}.bin（uint32、每个窗口恰好 ctx 个 token），np.memmap 顺序读，不再打乱（n6 已打乱）。
- 输入 x = w[:-1]，目标 y = w[1:]；用 HF 内置的移位（labels=y 时模型内部右移一位）。
- 总步数由 token 预算算出，不用 steps：epochs 不超过 3；总步数少于 100 只给 warning。
- 每进度 eval-frac 评估一次（val_novel / val_replay / 探针 / CMMLU），按 val_novel_loss 最低点留 best/。
- 每批先做泄漏检查：x[t]==y[t] 的比例必须低于 0.2，否则立即退出。

用法：
  python n9_cpt_train.py --mix-dir 06_cpt_mix/series --model Qwen/Qwen3-8B-Base --mode full \
      --lr 1e-5 --lr-min 1e-6 --warmup 0.05 --wd 0.1 --clip 1.0 --global-batch-seqs 16 --micro-batch 1 \
      --grad-ckpt --eval-frac 0.1 --run-name r1 [--smoke] [--tiny] [--max-steps N]

退出码：0 成功；2 输入或参数错误。
"""
import argparse
import json
import math
import os
import time

import numpy as np

import n_env as E

LEAK_LIMIT = 0.2
MIN_STEPS = 100


def pick_device(runtime="auto"):
    """按 --runtime 选设备。工作台方案第九节把 runtime 作为卡片参数，取值 mlx / torch-cuda / torch-rocm。

    本脚本只实现 torch 路线：选 mlx 会明确报错而不是悄悄用 torch 跑（否则记录里写的和实际跑的不一致）。
    """
    import torch
    if runtime == "mlx":
        raise E.Exit2("--runtime mlx 尚未实现：本脚本是 torch 训练循环。本机冒烟请用 auto（会选 mps），云上用 torch-cuda / torch-rocm")
    if runtime == "torch-cuda" and not torch.cuda.is_available():
        raise E.Exit2("--runtime torch-cuda 但当前环境没有可用的 CUDA 设备")
    if runtime == "torch-rocm" and not (torch.cuda.is_available() and getattr(torch.version, "hip", None)):
        raise E.Exit2("--runtime torch-rocm 但当前 torch 不是 ROCm 版本")
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def build_tiny():
    """验收用随机初始化小模型（验收页第五节的 Qwen3Config，17,430,912 参数）。"""
    from transformers import Qwen3Config, Qwen3ForCausalLM
    cfg = Qwen3Config(vocab_size=135600, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
                      num_attention_heads=4, num_key_value_heads=2, head_dim=16, max_position_embeddings=256,
                      tie_word_embeddings=False, pad_token_id=0, eos_token_id=1)
    return Qwen3ForCausalLM(cfg)


def load_model(name, tiny, mode, lora_r, device):
    import torch
    if tiny:
        model = build_tiny()
    else:
        from transformers import AutoModelForCausalLM
        # bf16 不只在 CUDA 上开：8B 用 fp32 是 32.8GB，24GB 统一内存的机器直接装不下；
        # MPS 从 torch 2.x 起支持 bf16，用 bf16 是 16.4GB，LoRA + 梯度检查点才放得下。
        dtype = torch.bfloat16 if device in ("cuda", "mps") else torch.float32
        model = AutoModelForCausalLM.from_pretrained(name, dtype=dtype)
    model.to(device)
    if mode == "lora":
        from peft import LoraConfig, get_peft_model
        target = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
        model = get_peft_model(model, LoraConfig(r=lora_r, lora_alpha=lora_r * 2, lora_dropout=0.0,
                                                target_modules=target, task_type="CAUSAL_LM"))
        model.print_trainable_parameters()
    return model


def lr_at(step, total, base, floor, warmup_frac):
    """线性预热到 base，再余弦衰减到 floor。"""
    w = max(1, int(total * warmup_frac))
    if step < w:
        return base * (step + 1) / w
    p = (step - w) / max(1, total - w)
    return floor + 0.5 * (base - floor) * (1 + math.cos(math.pi * p))


def batch_loss(model, batch, device, grad_ckpt, micro):
    """batch：(B, ctx) uint32。返回 (loss, leak)。用 HF 内部移位：x=batch[:, :-1]，labels=batch[:, 1:]。"""
    import torch
    B, ctx = batch.shape
    total, n = 0.0, 0
    leak_num, leak_den = 0, 0
    for i in range(0, B, max(1, micro)):
        mb = torch.as_tensor(np.asarray(batch[i:i + max(1, micro)]), dtype=torch.long, device=device)
        x, y = mb[:, :-1], mb[:, 1:]
        leak_num += int((x == y).sum().item())
        leak_den += x.numel()
        out = model(x, labels=y)
        loss = out.loss
        (loss * (mb.shape[0] / B)).backward()
        total += float(loss.item()) * mb.shape[0]
        n += mb.shape[0]
    return total / max(1, n), leak_num / max(1, leak_den)


def eval_bin(model, path, ctx, device, max_windows=64):
    """在 val_novel.bin / val_replay.bin 上算平均 loss。"""
    import torch
    if not os.path.exists(path):
        return None
    arr = np.memmap(path, dtype=np.uint32, mode="r")
    n = min(len(arr) // ctx, max_windows)
    if n == 0:
        return None
    model.eval()
    tot = 0.0
    with torch.no_grad():
        for i in range(n):
            w = torch.as_tensor(np.asarray(arr[i * ctx:(i + 1) * ctx]), dtype=torch.long, device=device)[None, :]
            tot += float(model(w[:, :-1], labels=w[:, 1:]).loss.item())
    model.train()
    return tot / n


def aux_eval(model, tok, probes_path, cmmlu_path, device, limit=20):
    """探针答对率与 CMMLU 抽样。没有文件或模型太小时返回 (None, None)。"""
    import re
    import torch
    from prompts import PROBE_ASK, render

    def gen(prompt, max_new=16):
        ids = tok.encode(prompt, add_special_tokens=False)
        with torch.no_grad():
            out = model.generate(torch.tensor([ids], device=device), max_new_tokens=max_new, do_sample=False,
                                 pad_token_id=tok.eos_token_id)
        return tok.decode(out[0][len(ids):])

    probe_acc = None
    if probes_path and os.path.exists(probes_path):
        rows = [json.loads(l) for l in open(probes_path, encoding="utf-8") if l.strip()][:limit]
        norm = lambda s: re.sub(r"[^\w]", "", s or "")
        if rows:
            hit = 0
            for r in rows:
                out = gen(render("probe_ask", {"title": r.get("book_id", ""), "question": r["question"]}))
                hit += int(norm(r["answer"]) in norm(out))
            probe_acc = round(hit / len(rows), 4)
    cmmlu_acc = None
    if cmmlu_path and os.path.exists(cmmlu_path):
        rows = [json.loads(l) for l in open(cmmlu_path, encoding="utf-8") if l.strip()][:limit]
        if rows:
            hit = 0
            for r in rows:
                prompt = f"{r['question']}\n答案："
                out = gen(prompt)
                hit += int(re.sub(r"[^\w]", "", str(r["answer"])) in re.sub(r"[^\w]", "", out))
            cmmlu_acc = round(hit / len(rows), 4)
    return probe_acc, cmmlu_acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mix-dir", required=True, help="n6 的产出目录，如 06_cpt_mix/series")
    ap.add_argument("--model", default=E.BASE_MODEL)
    ap.add_argument("--mode", choices=["full", "lora"], default="full")
    ap.add_argument("--lora-r", type=int, default=64)
    ap.add_argument("--lr", type=float, default=None, help="全参默认 1e-5，LoRA 默认 1e-4")
    ap.add_argument("--lr-min", type=float, default=1e-6)
    ap.add_argument("--warmup", type=float, default=0.05)
    ap.add_argument("--wd", type=float, default=0.1)
    ap.add_argument("--clip", type=float, default=1.0)
    ap.add_argument("--global-batch-seqs", type=int, default=16)
    ap.add_argument("--micro-batch", type=int, default=1)
    ap.add_argument("--grad-ckpt", action="store_true")
    ap.add_argument("--eval-frac", type=float, default=0.1)
    ap.add_argument("--run-name", default="r1")
    ap.add_argument("--seed", type=int, default=E.MODEL_SEED)
    ap.add_argument("--probes", default=os.path.join(E.STEP["00_baseline"], "probes.jsonl"))
    ap.add_argument("--cmmlu-file", default=None)
    ap.add_argument("--runtime", choices=["auto", "mlx", "torch-cuda", "torch-rocm"], default="auto",
                    help="运行后端；mlx 未实现，云上用 torch-cuda / torch-rocm")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--tiny", action="store_true", help="随机初始化小模型（验收用，不看效果）")
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--out", default=E.STEP["09_cpt"])
    a = ap.parse_args()
    # 规格页 n9：--smoke 最多跑 --max-steps（默认 50）
    if a.max_steps is None and (a.smoke or a.tiny):
        a.max_steps = 50
    print("n9 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()

    man_path = os.path.join(a.mix_dir, "manifest.json")
    if not os.path.exists(man_path):
        raise E.Exit2(f"找不到 {man_path}：先跑 n6")
    man = json.load(open(man_path, encoding="utf-8"))
    ctx = int(man["ctx"])
    files = sorted([f for f in man["files"] if f["name"].startswith("train_e")], key=lambda f: f["name"])
    if not files:
        raise E.Exit2("manifest 里没有 train_e*.bin")

    lr = a.lr if a.lr is not None else (1e-4 if a.mode == "lora" else 1e-5)
    model_name = "tiny-random-qwen3" if a.tiny else (E.SMOKE_MODEL if a.smoke else a.model)
    run_dir = os.path.join(a.out, a.run_name)
    os.makedirs(run_dir, exist_ok=True)

    import torch
    torch.manual_seed(a.seed)
    device = pick_device(a.runtime)
    model = load_model(model_name, a.tiny, a.mode, a.lora_r, device)
    if a.grad_ckpt and hasattr(model, "gradient_checkpointing_enable"):
        model.gradient_checkpointing_enable()
    model.train()
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=a.wd)

    counts = {}
    total_steps = 0
    for f in files:
        n_win = int(f["n_windows"])
        s = n_win // a.global_batch_seqs
        counts[f["name"]] = {"windows": n_win, "steps": s}
        total_steps += s
    if a.max_steps:
        total_steps = min(total_steps, a.max_steps)
    warnings = []
    if total_steps < MIN_STEPS:
        warnings.append(f"总步数只有 {total_steps}（<{MIN_STEPS}）：学习率调度没有意义，建议调小 --global-batch-seqs")

    cfg = {"runtime": a.runtime, "device": device, "model": model_name, "mode": a.mode, "lora_r": a.lora_r if a.mode == "lora" else None,
           "lr": lr, "lr_min": a.lr_min, "warmup": a.warmup, "wd": a.wd, "clip": a.clip,
           "global_batch_seqs": a.global_batch_seqs, "micro_batch": a.micro_batch, "grad_ckpt": bool(a.grad_ckpt),
           "eval_frac": a.eval_frac, "ctx": ctx, "total_steps": total_steps,
           "mix_manifest_sha256": E.sha256_file(man_path), "seed": a.seed,
           "git": os.popen("git rev-parse --short HEAD 2>/dev/null").read().strip() or None}
    with open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)

    curve_path = os.path.join(run_dir, "train_curve.jsonl")
    curve = open(curve_path, "w", encoding="utf-8")
    eval_every = max(1, int(total_steps * a.eval_frac))
    best = {"loss": None, "step": None}

    def do_eval(step, epoch, tokens_seen, train_loss):
        nonlocal model
        vn = eval_bin(model, os.path.join(a.mix_dir, "val_novel.bin"), ctx, device)
        vr = eval_bin(model, os.path.join(a.mix_dir, "val_replay.bin"), ctx, device)
        probe_acc, cmmlu_acc = (None, None)
        if not (a.tiny or a.smoke) or a.cmmlu_file:
            probe_acc, cmmlu_acc = aux_eval(model, E.get_tokenizer(), a.probes, a.cmmlu_file, device)
        rec = {"step": step, "epoch": epoch, "tokens_seen": tokens_seen, "lr": round(lr_at(step, total_steps, lr, a.lr_min, a.warmup), 9),
               "train_loss": train_loss, "val_novel_loss": vn, "val_replay_loss": vr,
               "probe_acc": probe_acc, "cmmlu_acc": cmmlu_acc}
        curve.write(json.dumps(rec, ensure_ascii=False) + "\n")
        curve.flush()
        # 每次评估后存 checkpoint；val_novel 最低点的另存 best/（LoRA 先存 adapter，结束时再合并）
        model.save_pretrained(os.path.join(run_dir, f"ckpt-{step}"))
        if vn is not None and (best["loss"] is None or vn < best["loss"]):
            best["loss"], best["step"] = vn, step
            model.save_pretrained(os.path.join(run_dir, "best_adapter" if a.mode == "lora" else "best"),
                                  safe_serialization=True)
        print(f"  step {step}: train {train_loss} val_novel {vn} val_replay {vr} best {best['loss']}", flush=True)
        return rec

    step, tokens_seen = 0, 0
    do_eval(0, 0, 0, None)  # 第 0 步先评估，记为基线点
    stop = False
    for epoch, f in enumerate(files):
        arr = np.memmap(os.path.join(a.mix_dir, f["name"]), dtype=np.uint32, mode="r")
        n_win = len(arr) // ctx
        for i in range(0, n_win - a.global_batch_seqs + 1, a.global_batch_seqs):
            if a.max_steps and step >= a.max_steps:
                stop = True
                break
            batch = np.asarray(arr[i * ctx:(i + a.global_batch_seqs) * ctx]).reshape(a.global_batch_seqs, ctx)
            cur_lr = lr_at(step, total_steps, lr, a.lr_min, a.warmup)
            for g in opt.param_groups:
                g["lr"] = cur_lr
            opt.zero_grad(set_to_none=True)
            loss, leak = batch_loss(model, batch, device, a.grad_ckpt, a.micro_batch)
            if leak >= LEAK_LIMIT:
                raise E.Gate(f"泄漏检查失败：x[t]==y[t] 的比例 {leak:.3f} ≥ {LEAK_LIMIT}，标签没有正确移位，立即停止")
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], a.clip)
            opt.step()
            step += 1
            tokens_seen += a.global_batch_seqs * ctx
            curve.write(json.dumps({"step": step, "epoch": epoch, "tokens_seen": tokens_seen, "lr": round(cur_lr, 9),
                                    "train_loss": round(loss, 6), "val_novel_loss": None, "val_replay_loss": None,
                                    "probe_acc": None, "cmmlu_acc": None}, ensure_ascii=False) + "\n")
            if step % 10 == 0:
                curve.flush()
            if step % eval_every == 0:
                do_eval(step, epoch, tokens_seen, round(loss, 6))
        if stop:
            break
    curve.close()

    # best/ 收尾：LoRA 必须先合并回 BF16 权重（不要堆叠两层 adapter），全参直接用最优 checkpoint
    if a.mode == "lora":
        from peft import PeftModel
        base = load_model(model_name, a.tiny, "full", a.lora_r, device)
        best_adapter = os.path.join(run_dir, "best_adapter")
        merged = PeftModel.from_pretrained(base, best_adapter).merge_and_unload() if os.path.exists(best_adapter) else base
        merged.save_pretrained(os.path.join(run_dir, "best"), safe_serialization=True)
    elif not os.path.exists(os.path.join(run_dir, "best")):
        model.save_pretrained(os.path.join(run_dir, "best"), safe_serialization=True)
    json.dump({"best_step": best["step"], "best_val_novel_loss": best["loss"]},
              open(os.path.join(run_dir, "probe.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"cmmlu_file": a.cmmlu_file, "cmmlu_acc": None},
              open(os.path.join(run_dir, "cmmlu.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    rows = sum(1 for _ in open(curve_path, encoding="utf-8"))
    E.write_review(run_dir, f"n9 持续预训练 {a.run_name}",
                   {"模型": model_name, "方式": a.mode, "总步数": total_steps, "已跑步数": step,
                    "设备": device, "best step": best["step"], "best val_novel": best["loss"],
                    "曲线行数": rows}, None, warnings)
    E.write_summary(run_dir, "n9_cpt_train", True, started, vars(a),
                    [{"path": man_path, "sha256": cfg["mix_manifest_sha256"]}],
                    [{"path": curve_path, "sha256": E.sha256_file(curve_path)}],
                    {"steps": step, "files": counts}, warnings)
    print(f"n9 完成：{step} 步，best step {best['step']}，best val_novel {best['loss']}，输出 {run_dir}")


if __name__ == "__main__":
    main()
