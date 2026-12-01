"""第 7 步：数据消融——同一个基座、同样的训练配置，只换训练数据，看哪种选数策略让模型回答得更好。

训练：Qwen2.5-0.5B 基座 + LoRA（只训练少量低秩参数，Mac 上能跑），每个方案训练同样的步数。
      损失只算在助手的回答上（用户的话不算 loss），这是 SFT 的标准做法。
评测：在固定评测集 test（200 条）和 IFEval 中可用规则判分的题上生成回答，然后：
  rm_eval     用"评测用"的奖励模型给回答打分（和第 4 步选数用的不是同一个，避免用同一把尺子既选又考）
  ifeval_acc  IFEval 规则判分：字数、全小写、不含逗号、JSON 格式、要点个数、包含关键词、固定结尾等
  resp_len    回答长度：奖励模型偏爱长回答，必须单独看
输出：每个方案一个目录，adapter/（LoRA 权重）、gens.parquet（逐题生成与打分）、result.json。

运行：python labs/posttrain/t7_sft.py --recipe random
      python labs/posttrain/t7_sft.py --recipe qd --steps 300
      python labs/posttrain/t7_sft.py --recipe base --eval-only     （不训练，直接评测基座，看 SFT 本身带来多少提升）
"""
import argparse
import json
import os
import re
import time

import numpy as np
import pandas as pd
import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import AutoModelForCausalLM, AutoModelForSequenceClassification, AutoTokenizer

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--recipe", required=True)
ap.add_argument("--steps", type=int, default=400)
ap.add_argument("--batch", type=int, default=4)
ap.add_argument("--accum", type=int, default=4, help="梯度累积：每 accum 个小批次更新一次，等效批大小 = batch × accum")
ap.add_argument("--max-len", type=int, default=1024)
ap.add_argument("--lr", type=float, default=2e-4)
ap.add_argument("--rank", type=int, default=16, help="LoRA 秩")
ap.add_argument("--gen-tokens", type=int, default=256)
ap.add_argument("--n-ifeval", type=int, default=150)
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--eval-only", action="store_true", help="不训练：有已训练的 LoRA 就加载它，没有就直接评测基座")
ap.add_argument("--split", default="test", choices=["test", "dev"], help="在哪个固定评测集上生成；dev 给第 8 步找坏例用，结果写到 <方案>_dev 目录")
args = ap.parse_args()
torch.manual_seed(args.seed)
dev = E.device()
run_dir = os.path.join(E.STEP["07_sft"], args.recipe if args.seed == 0 else f"{args.recipe}_s{args.seed}")  # 训练产物目录
out = run_dir + "_dev" if args.split == "dev" else run_dir  # dev 评测单独放，不覆盖 test 的结果
os.makedirs(out, exist_ok=True)
tok = AutoTokenizer.from_pretrained(E.BASE_MODEL)
tok.padding_side = "left"  # 生成时左侧补齐，回答紧接在指令后面
IM_S, IM_E = "<|im_start|>", "<|im_end|>"  # Qwen 的对话模板标记


def encode(m):
    ids, lab = [], []
    for x in m:
        head = tok(f"{IM_S}{x['role']}\n", add_special_tokens=False).input_ids
        body = tok(f"{x['content']}{IM_E}\n", add_special_tokens=False).input_ids
        ids += head + body
        lab += [-100] * len(head) + (body if x["role"] == "assistant" else [-100] * len(body))  # -100 表示这个位置不算 loss：只在助手回答上学习
    return ids[: args.max_len], lab[: args.max_len]


model = AutoModelForCausalLM.from_pretrained(E.BASE_MODEL, torch_dtype=torch.float32).to(dev)
t0 = time.time()
card = {}
card_p = os.path.join(E.STEP["05_select"], args.recipe, "card.json")
if os.path.isfile(card_p):
    card = json.load(open(card_p, encoding="utf-8"))  # 数据卡片：记录这次训练用的是哪一版数据
if args.eval_only and os.path.isdir(os.path.join(run_dir, "adapter")):
    model = PeftModel.from_pretrained(model, os.path.join(run_dir, "adapter"))  # 加载已训练的 LoRA 权重
    print(f"加载 {run_dir}/adapter")
if not args.eval_only:
    d = os.path.join(E.STEP["05_select"], args.recipe)
    data = [encode(json.loads(l)["messages"]) for l in open(os.path.join(d, "train.jsonl"), encoding="utf-8")]
    data = [x for x in data if any(v != -100 for v in x[1])]  # 截断后没有回答的样本去掉
    model = get_peft_model(model, LoraConfig(r=args.rank, lora_alpha=2 * args.rank, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM"))
    model.print_trainable_parameters()  # 打印可训练参数占比，LoRA 通常不到 1%
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    rng = np.random.default_rng(args.seed)
    model.train()
    curve = []
    for step in range(args.steps):
        lr = args.lr * min(1, (step + 1) / 20) * (0.1 + 0.9 * (1 - step / args.steps))  # 前 20 步预热，之后线性衰减到 10%
        for g in opt.param_groups:
            g["lr"] = lr
        tot = 0.0
        for _ in range(args.accum):
            b = [data[i] for i in rng.integers(0, len(data), args.batch)]  # 有放回随机取一批
            L = max(len(x[0]) for x in b)
            ids = torch.tensor([x[0] + [tok.pad_token_id] * (L - len(x[0])) for x in b], device=dev)  # 右侧补齐
            lab = torch.tensor([x[1] + [-100] * (L - len(x[1])) for x in b], device=dev)
            att = torch.tensor([[1] * len(x[0]) + [0] * (L - len(x[0])) for x in b], device=dev)
            loss = model(input_ids=ids, attention_mask=att, labels=lab).loss / args.accum  # 除以 accum，累积后等于平均
            loss.backward()
            tot += loss.item()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)  # 梯度裁剪，防止偶尔的大梯度
        opt.step()
        opt.zero_grad()
        curve.append({"step": step + 1, "loss": round(tot, 4)})
        if (step + 1) % 25 == 0:
            print(f"  步 {step + 1}/{args.steps} · loss {np.mean([c['loss'] for c in curve[-25:]]):.3f} · {time.time() - t0:.0f}s", flush=True)
    model.save_pretrained(os.path.join(run_dir, "adapter"))
    json.dump(curve, open(os.path.join(run_dir, "curve.json"), "w"))
model.eval()

ho = E.read("01_raw", "heldout.parquet")
test = ho[ho.split == args.split]  # 只取指定的那一半
ev = E.read("01_raw", "evals.parquet")
SUPPORTED = ("length_constraints:number_words", "change_case:english_lowercase", "punctuation:no_comma", "detectable_format:json_format",
             "detectable_format:number_bullet_lists", "keywords:existence", "startend:end_checker", "change_case:english_capital", "detectable_format:title")
ife = ev[ev.eval_name == "ifeval"].copy()
ife["meta_d"] = ife.meta.map(json.loads)
ife = ife[ife.meta_d.map(lambda m: all(i in SUPPORTED for i in m["ids"]))].head(args.n_ifeval)  # 只留本脚本能判分的题
items = [(args.split, k, r.prompt, None) for k, r in test.reset_index(drop=True).iterrows()] + ([("ifeval", r.idx, r.prompt, r.meta_d) for _, r in ife.iterrows()] if args.split == "test" else [])  # 题号 k 在同一个 split 里固定，第 7 步按它配对；dev 不做 IFEval


def check(resp, meta):
    ok = []
    for i, kw in zip(meta["ids"], meta["kwargs"]):
        kw = {k: v for k, v in kw.items() if v is not None}
        w = len(resp.split())
        if i == "length_constraints:number_words":
            ok.append(w >= kw["num_words"] if kw.get("relation") == "at least" else w < kw["num_words"])
        elif i == "change_case:english_lowercase":
            ok.append(resp == resp.lower())
        elif i == "change_case:english_capital":
            ok.append(resp == resp.upper())
        elif i == "punctuation:no_comma":
            ok.append("," not in resp)
        elif i == "detectable_format:json_format":
            s = resp.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            try:
                json.loads(s)
                ok.append(True)
            except ValueError:
                ok.append(False)
        elif i == "detectable_format:number_bullet_lists":
            ok.append(len(re.findall(r"^\s*[*-]\s", resp, re.M)) == kw["num_bullets"])  # re.M：^ 匹配每一行开头
        elif i == "keywords:existence":
            ok.append(all(k.lower() in resp.lower() for k in kw["keywords"]))
        elif i == "startend:end_checker":
            ok.append(resp.strip().endswith(kw["end_phrase"]))
        elif i == "detectable_format:title":
            ok.append(bool(re.search(r"<<[^\n]+>>", resp)))
    return all(ok)  # 一道题的所有指令都满足才算对


gens = []
with torch.no_grad():
    for s in range(0, len(items), 8):
        b = items[s:s + 8]
        prompts = [f"{IM_S}user\n{p}{IM_E}\n{IM_S}assistant\n" for _, _, p, _ in b]
        enc = tok(prompts, return_tensors="pt", padding=True, add_special_tokens=False).to(dev)
        o = model.generate(**enc, max_new_tokens=args.gen_tokens, do_sample=False, pad_token_id=tok.pad_token_id,
                           eos_token_id=[tok.convert_tokens_to_ids(IM_E), tok.eos_token_id], repetition_penalty=1.1)  # do_sample=False：贪心解码，结果可复现
        for (kind, idx, p, meta), seq in zip(b, o[:, enc.input_ids.shape[1]:]):
            r = tok.decode(seq, skip_special_tokens=True).strip()
            gens.append({"kind": kind, "idx": int(idx), "prompt": p, "response": r, "resp_len": len(r), "ifeval_ok": check(r, meta) if meta else None})
        print(f"  生成 {min(s + 8, len(items))}/{len(items)} · {time.time() - t0:.0f}s", flush=True)
del model
if dev == "mps":
    torch.mps.empty_cache()
g = pd.DataFrame(gens)
rt = AutoTokenizer.from_pretrained(E.RM_EVAL)
rm = AutoModelForSequenceClassification.from_pretrained(E.RM_EVAL).to(dev).eval()
sc = []
with torch.no_grad():
    for s in range(0, len(g), 8):
        enc = rt(list(g.prompt[s:s + 8]), list(g.response[s:s + 8]), truncation=True, max_length=768, padding=True, return_tensors="pt").to(dev)
        sc += rm(**enc).logits[:, 0].float().cpu().tolist()
g["rm_eval"] = np.round(sc, 4)
g.to_parquet(os.path.join(out, "gens.parquet"), index=False)
t = g[g.kind == args.split]
res = {"recipe": args.recipe, "seed": args.seed, "args": vars(args), "data_card": card, "base_model": E.BASE_MODEL, "rm_eval_model": E.RM_EVAL,
       "rm_eval_mean": round(float(t.rm_eval.mean()), 4), "split": args.split, "ifeval_acc": round(float(g[g.kind == "ifeval"].ifeval_ok.mean()), 4) if args.split == "test" else None,
       "resp_len_median": int(t.resp_len.median()), "n_test": len(t), "n_ifeval": int((g.kind == "ifeval").sum()), "elapsed_s": round(time.time() - t0)}
json.dump(res, open(os.path.join(out, "result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\n{args.recipe}：{args.split} 奖励分 {res['rm_eval_mean']:+.3f} · IFEval 准确率 {res['ifeval_acc'] or 0:.1%}（{res['n_ifeval']} 题）· 回答中位长度 {res['resp_len_median']} 字符 · 耗时 {res['elapsed_s']}s")
