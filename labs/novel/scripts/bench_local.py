#!/usr/bin/env python3
"""本机可训练性基准：在 24GB 统一内存的 Mac 上，0.6B / 8B 分别能跑多快、在哪一步爆。

为什么单独有这个脚本：n9/n10/n11 的默认参数（CPT ctx=4096、SFT max_len=6144）是按
A100 40G 定的，直接搬到本机会掉进内存墙。这个脚本用随机初始化的同架构模型量出本机
的真实上限，不下载权重、不写任何产物。

用法：
  python bench_local.py --size 0.6b --mode lora  --ctx 1024,2048,4096
  python bench_local.py --size 0.6b --mode full  --ctx 1024,2048
  python bench_local.py --size 8b   --mode probe            # 只测加载/前向/一步反向

实测参考（M5 10 核 GPU / 24GB / wired_limit 默认，2026-12-05）：
  0.6B LoRA  ctx=512 499 tok/s 3.7GB | 1024 385 5.6GB | 2048 387 8.9GB | 4096 96 17.3GB | 6144 37 29.7GB
  0.6B 全参  ctx=1024 454 tok/s 8.4GB | 2048 360 11.6GB | 4096 OOM
  8B   bf16  加载 16.5GB，前向 62~65s/次，训练一步 ctx=256 即 OOM
"""
import argparse
import json
import os
import time

import torch
from transformers import AutoConfig, AutoModelForCausalLM

ARCH = {
    "0.6b": dict(hidden_size=1024, intermediate_size=3072, num_hidden_layers=28,
                 num_attention_heads=16, num_key_value_heads=8, head_dim=128),
    "8b": dict(hidden_size=4096, intermediate_size=12288, num_hidden_layers=36,
               num_attention_heads=32, num_key_value_heads=8, head_dim=128),
}
VOCAB = 151936


def build(size, cfg_path):
    cfg = AutoConfig.from_pretrained(cfg_path)
    for k, v in ARCH[size].items():
        setattr(cfg, k, v)
    cfg.vocab_size, cfg.tie_word_embeddings = VOCAB, True
    torch.manual_seed(0)
    return AutoModelForCausalLM.from_config(cfg).to(torch.bfloat16)


def mem():
    return round(torch.mps.driver_allocated_memory() / 1e9, 2)


def run_steps(model, ctx, steps, full):
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-4)
    ids = torch.randint(0, VOCAB, (1, ctx), device="mps")
    out = model(input_ids=ids, labels=ids)
    out.loss.backward()
    torch.mps.synchronize()
    opt.zero_grad(set_to_none=True)
    ts = []
    for _ in range(steps):
        t = time.time()
        out = model(input_ids=ids, labels=ids)
        out.loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        torch.mps.synchronize()
        ts.append(time.time() - t)
    avg = sum(ts) / len(ts)
    return {"mode": "full" if full else "lora", "ctx": ctx, "s_per_step": round(avg, 2),
            "tok_per_s": round(ctx / avg), "mem_gb": mem()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", choices=["0.6b", "8b"], default="0.6b")
    ap.add_argument("--mode", choices=["lora", "full", "probe"], default="lora")
    ap.add_argument("--ctx", default="512,1024,2048,4096")
    ap.add_argument("--steps", type=int, default=2)
    ap.add_argument("--config", default=os.path.expanduser("~/models/Qwen3-8B-Base"),
                    help="只借它的 config.json，不加载权重")
    a = ap.parse_args()

    t0 = time.time()
    model = build(a.size, a.config)
    print(f"{a.size} 随机初始化完成 {time.time()-t0:.0f}s", flush=True)

    if a.mode == "lora":
        from peft import LoraConfig, get_peft_model
        model = get_peft_model(model, LoraConfig(
            r=32, lora_alpha=64, lora_dropout=0.0,
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                            "gate_proj", "up_proj", "down_proj"], task_type="CAUSAL_LM"))
        print(f"可训练 {sum(p.numel() for p in model.parameters() if p.requires_grad)/1e6:.1f}M", flush=True)

    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model.to("mps")
    model.train()
    print(f"搬到 mps，driver {mem()}GB", flush=True)

    ctxs = [int(x) for x in a.ctx.split(",")]
    if a.mode == "probe":            # 8B：只测前向 + 一步反向，看在哪爆
        for ctx in ctxs:
            ids = torch.randint(0, VOCAB, (1, ctx), device="mps")
            try:
                t = time.time()
                with torch.no_grad():
                    model(input_ids=ids)
                torch.mps.synchronize()
                print(json.dumps({"phase": "fwd", "ctx": ctx, "s": round(time.time()-t, 1),
                                  "mem_gb": mem()}), flush=True)
            except Exception as e:
                print(json.dumps({"phase": "fwd", "ctx": ctx, "error": str(e)[:80]}), flush=True)
            del ids
            torch.mps.empty_cache()
        try:
            print(json.dumps(run_steps(model, ctxs[0], 1, a.mode == "full")), flush=True)
        except Exception as e:
            print(json.dumps({"phase": "train_step", "ctx": ctxs[0], "error": str(e)[:80]}), flush=True)
        return

    for ctx in ctxs:
        try:
            print(json.dumps(run_steps(model, ctx, a.steps, a.mode == "full")), flush=True)
            torch.mps.empty_cache()
        except Exception as e:
            print(json.dumps({"mode": a.mode, "ctx": ctx, "error": str(e)[:80]}), flush=True)
            torch.mps.empty_cache()


if __name__ == "__main__":
    main()
