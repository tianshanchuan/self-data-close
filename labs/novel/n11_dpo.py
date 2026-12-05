#!/usr/bin/env python3
"""n11 on-policy DPO。

流程（规格页 n11）：
1. 选题：从 B_train 的 train.jsonl 取 prompt，约 40% 陷阱型、60% 自然样本。
2. 采样：用 SFT 模型每题采样 k 条（温度 0.9、top_p 0.95）。
3. 打标：程序比对状态表字段得 field_ok；用 J_train（P8）判叙事是否违反状态。pass = field_ok 且 violations 为空。
4. 筛题：只保留通过率在 [pass-lo, pass-hi] 的题（全对全错都没有对比信号）。
5. 配对：chosen 取 pass 且 fluency 最高；rejected 取 field_ok=false（没有就取 violations 非空）；
   两条 token 长度差不超过 len-diff-max；每题最多 2 对。
6. 质检：q_tie / q_identical / q_rm_flip / q_len_only。
7. 训练：L = -log σ(β[(logπ(c)-logπref(c)) - (logπ(r)-logπref(r))]) + α·NLL(c)，reference 用关闭 adapter 的同一模型。

用法：
  python n11_dpo.py --sft-run b2 --k 8 --temperature 0.9 --top-p 0.95 --pass-lo 0.1 --pass-hi 0.9 \
      --len-diff-max 0.15 --beta 0.1 --lr 5e-6 --pref-ftx 0.1 --run-name b3 [--judge mock|api:MODEL] [--final]

退出码：0 成功；1 训练中出现非有限 loss；2 输入错误。
"""
import argparse
import json
import math
import os
import random
import time

import pandas as pd

import n_env as E
import n_common as C
from n10_sft import (SPLIT_FILE, build_tiny, cell_of, encode_example, evaluate, generate, judge_row,
                     load_jsonl, over_edited, pad_batch, pick_device)

TRAP_RATIO = 0.4
PAIRS_PER_PROMPT = 2
QC_WARN = 0.10


def ntok(tok, text):
    return len(tok.encode(text, add_special_tokens=False))


def sample_k(model, tok, prompt, k, temperature, top_p, device, max_new):
    import torch
    ids = tok.encode(prompt, add_special_tokens=False)
    x = torch.tensor([ids], device=device).repeat(k, 1)
    with torch.no_grad():
        out = model.generate(x, max_new_tokens=max_new, do_sample=True, temperature=temperature, top_p=top_p,
                             pad_token_id=tok.eos_token_id)
    texts = []
    for i in range(k):
        t = tok.decode(out[i][len(ids):])
        if t.count("【新状态表】") > 1:
            j = t.index("【新状态表】")
            t = t[:t.index("【新状态表】", j + 1)]
        texts.append(t)
    return texts


def seq_logprob(model, ids, labels, device):
    """补全部分的 log π（只对 labels != -100 的位置求和）。"""
    import torch
    import torch.nn.functional as F
    ids, labels = ids.to(device), labels.to(device)
    logits = model(input_ids=ids).logits[:, :-1]
    lp = F.log_softmax(logits.float(), dim=-1)
    tgt = labels[:, 1:]
    mask = (tgt != -100).float()
    safe = tgt.clamp(min=0)
    tok_lp = lp.gather(-1, safe.unsqueeze(-1)).squeeze(-1)
    return (tok_lp * mask).sum(dim=-1), mask.sum(dim=-1).clamp(min=1)


def build_pairs(recs, pass_lo, pass_hi, len_diff_max):
    """从一道题的 k 条采样里挑出偏好对。返回 (通过率, [(chosen, rejected), ...])。

    规则（规格页 n11 第 4、5 步）：通过率不在 [pass_lo, pass_hi] 的题整道丢掉；
    chosen 取 pass 且 fluency 最高；rejected 取 field_ok=false，没有就取 violations 非空的；
    两条 token 长度差除以较长者不超过 len_diff_max；每题最多 PAIRS_PER_PROMPT 对。
    """
    if not recs:
        return 0.0, []
    rate = sum(1 for x in recs if x["pass"]) / len(recs)
    if not (pass_lo <= rate <= pass_hi):
        return rate, []
    chosen_pool = [x for x in recs if x["pass"]]
    rejected_pool = [x for x in recs if not x["field_ok"]] or [x for x in recs if json.loads(x["violations"])]
    if not chosen_pool or not rejected_pool:
        return rate, []
    chosen = sorted(chosen_pool, key=lambda x: -(x["fluency"] or 0))[0]
    out = []
    for rej in rejected_pool:
        if len(out) >= PAIRS_PER_PROMPT:
            break
        longer = max(chosen["len_tokens"], rej["len_tokens"])
        if abs(chosen["len_tokens"] - rej["len_tokens"]) / max(1, longer) > len_diff_max:
            continue
        out.append((chosen, rej))
    return rate, out


def dpo_loss(margin, nll_chosen, beta, alpha):
    """L = -log σ(β·margin) + α·NLL(chosen)。margin = (logπc-logπrefc) - (logπr-logπrefr)。"""
    import torch
    return -torch.nn.functional.logsigmoid(beta * margin) + alpha * nll_chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sft-run", required=True, help="n10 的 run 名（B2）")
    ap.add_argument("--sft-dir", default=E.STEP["10_sft"])
    ap.add_argument("--data-dir", default=E.STEP["07_sft_build"])
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--temperature", type=float, default=0.9)
    ap.add_argument("--top-p", type=float, default=0.95)
    ap.add_argument("--pass-lo", type=float, default=0.1)
    ap.add_argument("--pass-hi", type=float, default=0.9)
    ap.add_argument("--len-diff-max", type=float, default=0.15)
    ap.add_argument("--beta", type=float, default=0.1)
    ap.add_argument("--lr", type=float, default=5e-6)
    ap.add_argument("--pref-ftx", type=float, default=0.1)
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=4096)
    ap.add_argument("--accum", type=int, default=4)
    ap.add_argument("--judge", default="mock", help="mock（测试）/ api:模型名（P8 训练裁判）")
    ap.add_argument("--max-prompts", type=int, default=None, help="只取多少道题做采样（调试用）")
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--run-name", default="b3")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--limit-eval", type=int, default=None)
    ap.add_argument("--out", default=E.STEP["11_dpo"])
    a = ap.parse_args()
    print("n11 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()
    run_dir = os.path.join(a.out, a.run_name)
    os.makedirs(run_dir, exist_ok=True)
    rng = random.Random(E.DATA_SEED * 100 + 11)

    sft_adapter = os.path.join(a.sft_dir, a.sft_run, "adapter")
    if not os.path.exists(sft_adapter):
        raise E.Exit2(f"找不到 SFT adapter：{sft_adapter}（先跑 n10）")
    train_rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE["train"]))
    if not train_rows:
        raise E.Exit2("train.jsonl 为空")

    import torch
    torch.manual_seed(a.seed)
    device = pick_device()
    tok = E.get_tokenizer()
    from peft import PeftModel
    from transformers import AutoModelForCausalLM
    # adapter 目录里只有 adapter 权重，基座名从 SFT 的 config.json 取
    sft_cfg = json.load(open(os.path.join(a.sft_dir, a.sft_run, "config.json"), encoding="utf-8"))
    base_name = sft_cfg.get("model") or E.SMOKE_MODEL
    if base_name == "tiny-random-qwen3":
        base = build_tiny()
    else:
        base = AutoModelForCausalLM.from_pretrained(base_name, dtype=torch.float32 if device != "cuda" else torch.bfloat16)
    # is_trainable=True 必须显式给：默认 False 会把 LoRA 参数设成 requires_grad=False，优化器拿到空参数表
    model = PeftModel.from_pretrained(base, sft_adapter, is_trainable=True).to(device)
    warnings = []

    judge = None
    if a.judge == "mock":
        from n_llm import LLM

        def mock_judge(kind, values):
            return {"violations": [], "fluency": 3}

        judge = LLM(os.path.join(run_dir, "cache"), backend="mock", mock_fn=mock_judge)
        judge.model = "mock"
        warnings.append("J_train 用 mock：pass 只由程序字段比对决定，叙事违规一律为空（仅测试）")
    elif a.judge.startswith("api:"):
        from n_llm import LLM
        judge = LLM(os.path.join(run_dir, "cache"), backend="api")
        judge.model = a.judge[len("api:"):]
    else:
        raise E.Exit2("--judge 需要 mock 或 api:模型名")

    # ---- 选题：40% 陷阱型、60% 自然 ----
    traps = [r for r in train_rows if r.get("kind") == "trap"]
    naturals = [r for r in train_rows if r.get("kind") != "trap"]
    n_trap = int(round((a.max_prompts or 1000) * TRAP_RATIO))
    picked = traps[:n_trap] + naturals[:max(0, (a.max_prompts or 1000) - n_trap)]
    if a.max_prompts:
        picked = picked[:a.max_prompts]
    if not picked:
        raise E.Exit2("没有可用于采样的 prompt")

    # ---- 采样 + 打标 ----
    model.eval()
    samples, pairs = [], []
    for r in picked:
        outs = sample_k(model, tok, r["prompt"], a.k, a.temperature, a.top_p, device, 300)
        recs = []
        for idx, text in enumerate(outs):
            j = judge_row(r, text)
            v = judge.call_json("p8", judge.model, {"state_table": r["prompt"], "action": "",
                                                    "narrative": j["narrative"] or ""}) or {}
            viol = [x for x in v.get("violations", []) if (x.get("quote") or "") in (j["narrative"] or "")]
            pass_ = bool(j["field_correct"]) and not viol
            rec = {"prompt_id": r["sample_id"], "k_idx": idx, "book_id": r.get("book_id"),
                   "kind": r.get("kind"), "text": text, "field_ok": bool(j["field_correct"]),
                   "parsed_ok": j["parsed_ok"], "violations": json.dumps(viol, ensure_ascii=False),
                   "fluency": v.get("fluency"), "pass": pass_,
                   "len_tokens": ntok(tok, r["prompt"]) + ntok(tok, text)}
            recs.append(rec)
        samples += recs
        rate, picked_pairs = build_pairs(recs, a.pass_lo, a.pass_hi, a.len_diff_max)
        for chosen, rej in picked_pairs:
            pairs.append({"prompt_id": r["sample_id"], "prompt": r["prompt"], "chosen": chosen["text"],
                          "rejected": rej["text"],
                          "meta": {"book_id": r.get("book_id"), "kind": r.get("kind"),
                                   "pass_rate": round(rate, 3), "chosen_fluency": chosen["fluency"],
                                   "rejected_field_ok": rej["field_ok"]}})
    pd.DataFrame(samples).to_parquet(os.path.join(run_dir, "samples.parquet"), index=False)
    with open(os.path.join(run_dir, "pairs.jsonl"), "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    # ---- 质检 ----
    qc = {"q_tie": 0, "q_identical": 0, "q_rm_flip": 0, "q_len_only": 0, "pairs": len(pairs)}
    for p in pairs:
        if p["chosen"] == p["rejected"]:
            qc["q_identical"] += 1
        if p["meta"]["chosen_fluency"] == 3 and p["meta"]["rejected_field_ok"]:
            qc["q_tie"] += 1
        if p["meta"]["rejected_field_ok"]:
            qc["q_rm_flip"] += 1
        lc, lr = ntok(tok, p["chosen"]), ntok(tok, p["rejected"])
        if abs(lc - lr) <= 3:
            qc["q_len_only"] += 1
    json.dump(qc, open(os.path.join(run_dir, "pair_qc.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if pairs:
        for k in ("q_tie", "q_identical", "q_rm_flip", "q_len_only"):
            if qc[k] / len(pairs) > QC_WARN:
                warnings.append(f"{k} 占比 {qc[k] / len(pairs):.2f} > {QC_WARN}：配对质量有问题，先看 pair_qc.json")
    if not pairs:
        warnings.append("没有生成任何偏好对：放宽 --pass-lo/--pass-hi 或增加 --k，否则 DPO 无数据可训")

    # ---- DPO 训练 ----
    curve = open(os.path.join(run_dir, "train_curve.jsonl"), "w", encoding="utf-8")
    step, bad = 0, None
    if pairs:
        opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=a.lr)
        model.train()
        for epoch in range(a.epochs):
            order = list(range(len(pairs)))
            rng.shuffle(order)
            for i in range(0, len(order), a.accum):
                if a.max_steps and step >= a.max_steps:
                    break
                batch = [pairs[j] for j in order[i:i + a.accum]]
                loss_sum = 0.0
                opt.zero_grad(set_to_none=True)
                rewards = {"chosen": [], "rejected": [], "acc": []}
                for p in batch:
                    ci, cl = pad_batch([{"prompt": p["prompt"], "completion": p["chosen"]}], tok, a.max_len, tok.eos_id)
                    ri, rl = pad_batch([{"prompt": p["prompt"], "completion": p["rejected"]}], tok, a.max_len, tok.eos_id)
                    lp_c, nc = seq_logprob(model, ci, cl, device)
                    lp_r, nr = seq_logprob(model, ri, rl, device)
                    with model.disable_adapter():
                        ref_c, _ = seq_logprob(model, ci, cl, device)
                        ref_r, _ = seq_logprob(model, ri, rl, device)
                    margin = (lp_c - ref_c) - (lp_r - ref_r)
                    loss = dpo_loss(margin, -lp_c / nc, a.beta, a.pref_ftx)
                    (loss / len(batch)).backward()
                    loss_sum += float(loss.item())
                    rewards["chosen"].append(float(lp_c.item()))
                    rewards["rejected"].append(float(lp_r.item()))
                    rewards["acc"].append(float((lp_c > lp_r).item()))
                torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                opt.step()
                step += 1
                rec = {"step": step, "epoch": epoch, "loss": round(loss_sum / len(batch), 6),
                       "reward_chosen": round(sum(rewards["chosen"]) / len(batch), 4),
                       "reward_rejected": round(sum(rewards["rejected"]) / len(batch), 4),
                       "margin": round(sum(rewards["chosen"]) - sum(rewards["rejected"]), 4) / len(batch),
                       "acc": round(sum(rewards["acc"]) / len(batch), 4)}
                if not all(math.isfinite(v) for v in (rec["loss"], rec["reward_chosen"], rec["reward_rejected"])):
                    bad = rec
                    break
                curve.write(json.dumps(rec, ensure_ascii=False) + "\n")
                curve.flush()
            if bad or (a.max_steps and step >= a.max_steps):
                break
    curve.close()
    model.save_pretrained(os.path.join(run_dir, "adapter"), safe_serialization=True)

    # ---- 生成（B3）----
    model.eval()
    recs = []
    for split in (["dev"] + (["test", "test_natural", "ood"] if a.final else [])):
        rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE[split]))
        if a.limit_eval:
            rows = rows[:a.limit_eval]
        recs += evaluate(model, tok, rows, "B3", split, device, judge=None)
    pd.DataFrame(recs).to_parquet(os.path.join(run_dir, "generations.parquet"), index=False)

    cfg = {"group": "B3", "sft_run": a.sft_run, "k": a.k, "temperature": a.temperature, "top_p": a.top_p,
           "pass_lo": a.pass_lo, "pass_hi": a.pass_hi, "len_diff_max": a.len_diff_max, "beta": a.beta,
           "lr": a.lr, "pref_ftx": a.pref_ftx, "epochs": a.epochs, "steps": step, "pairs": len(pairs),
           "prompts": len(picked), "judge": a.judge, "device": device, "final": bool(a.final)}
    json.dump(cfg, open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    E.write_review(run_dir, f"n11 on-policy DPO {a.run_name}",
                   {"采样题数": len(picked), "采样条数": len(samples), "偏好对": len(pairs),
                    "筛后通过率区间": f"[{a.pass_lo}, {a.pass_hi}]", "训练步数": step,
                    "质检": json.dumps(qc, ensure_ascii=False), "生成条数": len(recs)}, None, warnings)
    E.write_summary(run_dir, "n11_dpo", bad is None, started, vars(a), [], [],
                    {"prompts": len(picked), "samples": len(samples), "pairs": len(pairs), "steps": step}, warnings)
    print(f"n11 完成：{len(picked)} 题 → {len(samples)} 条采样 → {len(pairs)} 对，训练 {step} 步")
    if bad is not None:
        raise E.Gate(f"DPO 训练出现非有限 loss：{bad}")


if __name__ == "__main__":
    main()
