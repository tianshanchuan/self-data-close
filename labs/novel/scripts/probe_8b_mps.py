#!/usr/bin/env python3
"""本机 8B 可训练性探针：bf16 加载 + LoRA + 一次前反向，看峰值内存。

只回答一个问题：24GB 统一内存能不能跑 Qwen3-8B 的 LoRA。
不写任何产物，不改模型。
"""
import os
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM

NAME = os.environ.get("PROBE_MODEL", os.path.expanduser("~/models/Qwen3-8B-Base"))
CTX = int(os.environ.get("PROBE_CTX", "512"))

t0 = time.time()
print(f"loading {NAME} dtype=bf16 device=mps", flush=True)
model = AutoModelForCausalLM.from_pretrained(NAME, dtype=torch.bfloat16)
print(f"  权重就绪 {time.time()-t0:.0f}s  {sum(p.numel() for p in model.parameters())/1e9:.2f}B", flush=True)
model.to("mps")
print(f"  搬到 mps {time.time()-t0:.0f}s", flush=True)

model = get_peft_model(model, LoraConfig(
    r=16, lora_alpha=32, lora_dropout=0.0,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    task_type="CAUSAL_LM"))
model.gradient_checkpointing_enable()
model.train()
trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
print(f"  可训练参数 {trainable/1e6:.1f}M", flush=True)

ids = torch.randint(0, 151000, (1, CTX), device="mps")
t1 = time.time()
out = model(input_ids=ids, labels=ids)
loss = out.loss
loss.backward()
print(f"  首次前反向（含 MPS 图编译）：loss={loss.item():.4f}  {time.time()-t1:.1f}s", flush=True)

# 稳态：前一步是编译开销，真正决定能不能训练的是后续步
times = []
for i in range(3):
    model.zero_grad(set_to_none=True)
    t2 = time.time()
    out = model(input_ids=ids, labels=ids)
    out.loss.backward()
    torch.mps.synchronize()
    times.append(time.time() - t2)
    print(f"  稳态第 {i+1} 步：{times[-1]:.1f}s", flush=True)
print(f"  稳态均值 {sum(times)/len(times):.1f}s/步  ctx={CTX}", flush=True)
if torch.backends.mps.is_available():
    print(f"  MPS 已分配 {torch.mps.current_allocated_memory()/1e9:.2f} GB，"
          f"驱动占用 {torch.mps.driver_allocated_memory()/1e9:.2f} GB", flush=True)
print(f"总计 {time.time()-t0:.0f}s", flush=True)
