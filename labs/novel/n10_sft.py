#!/usr/bin/env python3
"""n10 SFT 与评测。

- init=base 训练 B1，init=cpt 训练 B2，其余设置完全相同，两组之差才能归因于 CPT。
- 只对补全部分算 loss：prompt 全部 -100。损失显式移位（logits[:, :-1] 对 labels[:, 1:]），
  开训前用真实批次的 leak_rate 检查，高于 0.2 立即退出（不移位会让模型直接抄答案）。
- 每个 epoch 结束在 dev.jsonl 上评测，按开发集字段准确率保留最好的 adapter。
- 不带 --final 不碰测试集；带 --final 才跑 test_trap / test_natural / ood_trap。
- 生成：贪心解码，max_new_tokens=1400；同一题分别跑 with_state 和 no_state，no_state 不跑「远」档。
- --b0：不训练，用 P10 少样本提示生成 B0 对照组（零点）。

用法：
  python n10_sft.py --init base|cpt --cpt-run r1 --data-dir 07_sft_build --lr 1e-4 --epochs 2 \
      --lora-r 32 --lora-alpha 64 --max-len 6144 --accum 16 --run-name b2 --seed 0 [--final] [--b0]

退出码：0 成功；1 泄漏检查失败；2 输入错误。
"""
import argparse
import json
import os
import random
import time

import pandas as pd

import n_env as E
import n_common as C

LEAK_LIMIT = 0.2
MAX_NEW_TOKENS = 1400
SPLIT_FILE = {"train": "train.jsonl", "dev": "dev.jsonl", "test": "test_trap.jsonl",
              "test_natural": "test_natural.jsonl", "ood": "ood_trap.jsonl"}


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def pick_device():
    import torch
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def build_tiny():
    from transformers import Qwen3Config, Qwen3ForCausalLM
    cfg = Qwen3Config(vocab_size=135600, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
                      num_attention_heads=4, num_key_value_heads=2, head_dim=16, max_position_embeddings=256,
                      tie_word_embeddings=False, pad_token_id=0, eos_token_id=1)
    return Qwen3ForCausalLM(cfg)


def encode_example(row, tok, max_len):
    """prompt 与 completion 分别编码后拼接（不要整段一起编码再按字符位置切，分词会在边界合并）。"""
    p = tok.encode(row["prompt"], add_special_tokens=False)
    c = tok.encode(row["completion"], add_special_tokens=False)
    ids, labels = C.build_sft_example(p, c)
    if len(ids) > max_len:
        over = len(ids) - max_len
        if over >= len(p):          # 补全本身就超长：保留补全尾部，提示丢空
            ids, labels = ids[-max_len:], labels[-max_len:]
        else:
            ids, labels = ids[over:], labels[over:]   # 从 prompt 左侧截断，不截补全
    return ids, labels


def pad_batch(rows, tok, max_len, pad_id):
    import torch
    feats = [encode_example(r, tok, max_len) for r in rows]
    L = max(len(f[0]) for f in feats)
    ids = torch.full((len(feats), L), pad_id, dtype=torch.long)
    labels = torch.full((len(feats), L), -100, dtype=torch.long)
    for i, (a, b) in enumerate(feats):
        ids[i, :len(a)] = torch.tensor(a)
        labels[i, :len(b)] = torch.tensor(b)
    return ids, labels


def shifted_loss(logits, labels):
    """显式移位：logits[:, :-1] 对 labels[:, 1:]。这是项目E踩过的坑，不能省。"""
    import torch.nn.functional as F
    return F.cross_entropy(logits[:, :-1].reshape(-1, logits.shape[-1]), labels[:, 1:].reshape(-1),
                           ignore_index=-100)


def gold_table(row):
    """自然样本的标准答案状态表在 completion 里；陷阱样本的期望值在 meta.trap.expected。"""
    parsed = C.parse_completion(row.get("completion", ""))
    return parsed["entities"] if parsed else []


def judge_row(row, out_text):
    """程序判分：陷阱题按 expected 比字段；自然样本与标准答案的状态表逐字段比。"""
    parsed = C.parse_completion(out_text)
    if parsed is None:
        return {"parsed_ok": False, "field_correct": False, "narrative": None, "table_json": None}
    trap = (row.get("meta") or {}).get("trap")
    if trap:
        ok = C.score_trap_field(trap["expected"], parsed["entities"])
    else:
        gold = {e["name"]: e for e in gold_table(row)}
        ok = False
        for e in parsed["entities"]:
            g = gold.get(e["name"])
            if g is None:
                continue
            for f in ("位置", "伤势"):
                if g.get(f) is not None:
                    ok = True          # 至少比到一个字段，才有判对的可能
                    if e.get(f) != g.get(f):
                        return {"parsed_ok": True, "field_correct": False, "narrative": parsed["narrative"],
                                "table_json": json.dumps(parsed["entities"], ensure_ascii=False)}
        if not ok:
            # 输出的状态表一个标准答案实体都没覆盖：不能算对（否则乱写的输出会被判成正确）
            return {"parsed_ok": True, "field_correct": False, "narrative": parsed["narrative"],
                    "table_json": json.dumps(parsed["entities"], ensure_ascii=False)}
    return {"parsed_ok": True, "field_correct": bool(ok), "narrative": parsed["narrative"],
            "table_json": json.dumps(parsed["entities"], ensure_ascii=False)}


def over_edited(row, out_text):
    """noop 样本：本不该变的状态被改了没有。"""
    if row.get("kind") != "noop":
        return None
    parsed = C.parse_completion(out_text)
    if parsed is None:
        return True
    before = C.parse_state_table(row["prompt"].split("【前文】")[0].replace("【状态表】", ""))
    b = {e["name"]: e for e in before}
    for e in parsed["entities"]:
        old = b.get(e["name"])
        if old is None:
            continue
        for f in ("位置", "伤势"):
            if old.get(f) is not None and e.get(f) != old.get(f):
                return True
    return False


def cell_of(row):
    c = (row.get("meta") or {}).get("cell") or {}
    return c.get("type"), c.get("dist")


def generate(model, tok, prompt, device, max_new=MAX_NEW_TOKENS):
    import torch
    ids = tok.encode(prompt, add_special_tokens=False)
    x = torch.tensor([ids], device=device)
    with torch.no_grad():
        out = model.generate(x, max_new_tokens=max_new, do_sample=False, temperature=None, top_p=None,
                             pad_token_id=tok.eos_token_id)
    text = tok.decode(out[0][len(ids):])
    # P10 的结束条件：出现第二个【新状态表】或「【示例」就截断
    if "【示例" in text:
        text = text[:text.index("【示例")]
    if text.count("【新状态表】") > 1:
        i = text.index("【新状态表】")
        text = text[:text.index("【新状态表】", i + 1)]
    return text


def evaluate(model, tok, rows, group, split, device, judge=None, max_new=MAX_NEW_TOKENS):
    """对一批题分别跑 with_state / no_state，返回记录列表。no_state 不跑「远」档。"""
    out = []
    for r in rows:
        typ, dist = cell_of(r)
        for mode in ("with_state", "no_state"):
            if mode == "no_state" and dist == "远":
                continue
            prompt = r["prompt"]
            if mode == "no_state":
                # 去掉提示里的【状态表】段
                head, _, rest = prompt.partition("【前文】")
                prompt = "【前文】" + rest
            text = generate(model, tok, prompt, device, max_new)
            j = judge_row(r, text)
            rec = {"sample_id": r["sample_id"], "group": group, "split": r.get("split", split), "mode": mode,
                   "cell_type": typ, "cell_dist": dist, "output": text, **j,
                   "verdict": None, "over_edit": over_edited(r, text)}
            if judge is not None and (r.get("meta") or {}).get("trap"):
                trap = r["meta"]["trap"]
                exp = trap["expected"]
                fdesc = f"{exp['entity']}的{exp['field']}是{exp['must_equal']}"
                res = judge.call_json("p7", judge.model, {"fact_desc": fdesc, "state_table": prompt,
                                                          "action": trap.get("action", ""), "narrative": j["narrative"] or ""})
                if res and res.get("verdict") in ("contradict", "consistent", "not_mentioned"):
                    ev = res.get("evidence") or ""
                    if ev and C.normalize_for_match(ev) not in C.normalize_for_match(j["narrative"] or ""):
                        rec["verdict"] = None      # 引文不是续写子串：按 parse_failed 处理
                    else:
                        rec["verdict"] = res["verdict"]
            out.append(rec)
    return out


def few_shot_b0(dev_rows, tok, rng):
    """P10 的三个示例：kind=change、with_state、状态类型尽量各不相同、prompt ≤1500 token。

    状态类型优先取 meta.cell.type（陷阱题有）；自然样本没有 cell，用剩余行补齐并写 warning，
    否则真实数据上永远凑不满 3 个示例。
    """
    pool = [r for r in dev_rows if r.get("kind") in ("change", "natural") and r.get("mode") == "with_state"
            and E.n_tokens(r["prompt"]) <= 1500]
    pool.sort(key=lambda r: 0 if r.get("kind") == "change" else 1)   # change 优先，排序稳定不打乱原顺序
    rng.shuffle(pool)
    picked, seen = [], set()
    for r in pool:
        t = cell_of(r)[0]
        if t is not None and t in seen:
            continue
        if t is not None:
            seen.add(t)
        picked.append(r)
        if len(picked) == 3:
            return picked
    for r in pool:
        if r not in picked:
            picked.append(r)
        if len(picked) == 3:
            break
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="基座路径或 Hugging Face 名称；不传时读 NOVEL_BASE")
    ap.add_argument("--init", choices=["base", "cpt"], default="base")
    ap.add_argument("--cpt-run", default=None, help="init=cpt 时，n9 的 run 名")
    ap.add_argument("--cpt-dir", default=E.STEP["09_cpt"])
    ap.add_argument("--data-dir", default=E.STEP["07_sft_build"])
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lora-r", type=int, default=32)
    ap.add_argument("--lora-alpha", type=int, default=64)
    ap.add_argument("--max-len", type=int, default=6144)
    ap.add_argument("--accum", type=int, default=16)
    ap.add_argument("--run-name", default="b1")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--group", default=None, help="默认 b0→B0、init=base→B1、init=cpt→B2")
    ap.add_argument("--judge", default=None, help="api:模型名（P7 裁判）；不给则 verdict 记 null")
    ap.add_argument("--b0", action="store_true", help="不训练，只生成 B0 对照组")
    ap.add_argument("--final", action="store_true", help="允许碰 C 组测试集")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--tiny", action="store_true")
    ap.add_argument("--max-train-steps", type=int, default=None)
    ap.add_argument("--limit-eval", type=int, default=None, help="每份评测集最多取多少题（调试用）")
    ap.add_argument("--out", default=E.STEP["10_sft"])
    a = ap.parse_args()
    print("n10 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()

    group = a.group or ("B0" if a.b0 else ("B2" if a.init == "cpt" else "B1"))
    run_dir = os.path.join(a.out, a.run_name)
    os.makedirs(run_dir, exist_ok=True)
    tok = E.get_tokenizer()
    import torch
    torch.manual_seed(a.seed)
    device = pick_device()

    train_rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE["train"]))
    dev_rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE["dev"]))
    if not train_rows and not a.b0:
        raise E.Exit2("train.jsonl 为空：先跑 n7")
    if not dev_rows:
        raise E.Exit2("dev.jsonl 为空：无法早停，也做不了 B0 的示例")

    # ---- 模型 ----
    model_name = a.model or ("tiny-random-qwen3" if a.tiny else (E.SMOKE_MODEL if a.smoke else E.BASE_MODEL))
    if a.init == "cpt":
        if not a.cpt_run:
            raise E.Exit2("init=cpt 需要 --cpt-run")
        model_name = os.path.join(a.cpt_dir, a.cpt_run, "best")
        if not os.path.exists(model_name):
            raise E.Exit2(f"找不到 CPT 权重：{model_name}")
    if a.tiny:
        model = build_tiny()
    else:
        from transformers import AutoModelForCausalLM
        # 与 n9 的 load_model 对齐：mps 也用 bf16。MPS 从 torch 2.x 起支持 bf16，
        # 用 fp32 会让 0.6B 全参权重+梯度+AdamW 多占约 7GB，ctx=2048 时贴着 18GB 上限。
        model = AutoModelForCausalLM.from_pretrained(
            model_name, dtype=torch.bfloat16 if device in ("cuda", "mps") else torch.float32)
    model.to(device)

    judge = None
    if a.judge and a.judge.startswith("api:"):
        from n_llm import LLM
        judge = LLM(os.path.join(run_dir, "cache"), backend="api")
        judge.model = a.judge[len("api:"):]
    warnings = []
    if judge is None:
        warnings.append("未配 --judge：叙事一致率（verdict）记 null，只有字段准确率")

    # ---- B0：不训练，少样本提示 ----
    if a.b0:
        from prompts import render
        rng = random.Random(E.DATA_SEED)
        ex = few_shot_b0(dev_rows, tok, rng)
        if len(ex) < 3:
            warnings.append(f"B0 只选到 {len(ex)} 个示例（要求 3 个 kind=change、状态类型各异）")
        model.eval()
        recs = []
        for split in (["dev"] + (["test", "test_natural", "ood"] if a.final else [])):
            rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE[split]))
            if a.limit_eval:
                rows = rows[:a.limit_eval]
            for r in rows:
                typ, dist = cell_of(r)
                for mode in ("with_state", "no_state"):
                    if mode == "no_state" and dist == "远":
                        continue
                    prompt = render("p10", {"example_1_prompt": ex[0]["prompt"], "example_1_completion": ex[0]["completion"],
                                            "example_2_prompt": ex[1]["prompt"], "example_2_completion": ex[1]["completion"],
                                            "example_3_prompt": ex[2]["prompt"], "example_3_completion": ex[2]["completion"],
                                            "test_prompt": r["prompt"] if mode == "with_state"
                                            else "【前文】" + r["prompt"].partition("【前文】")[2]})
                    text = generate(model, tok, prompt, device)
                    j = judge_row(r, text)
                    recs.append({"sample_id": r["sample_id"], "group": "B0", "split": r.get("split", split), "mode": mode,
                                 "cell_type": typ, "cell_dist": dist, "output": text, **j,
                                 "verdict": None, "over_edit": over_edited(r, text)})
        pd.DataFrame(recs).to_parquet(os.path.join(run_dir, "generations.parquet"), index=False)
        json.dump({"group": "B0", "examples": [r["sample_id"] for r in ex], "model": model_name,
                   "prompt": "P10", "n": len(recs)},
                  open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        E.write_summary(run_dir, "n10_sft_b0", True, started, vars(a), [], [], {"generations": len(recs)}, warnings)
        print(f"B0 完成：{len(recs)} 条生成，示例 {[r['sample_id'] for r in ex]}")
        return

    # ---- LoRA ----
    from peft import LoraConfig, get_peft_model
    target = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
    model = get_peft_model(model, LoraConfig(r=a.lora_r, lora_alpha=a.lora_alpha, lora_dropout=0.05,
                                            target_modules=target, task_type="CAUSAL_LM"))
    model.print_trainable_parameters()
    model.train()
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=a.lr)
    pad_id = tok.eos_id if tok.eos_id is not None else 0

    def dev_acc():
        rows = dev_rows[:a.limit_eval] if a.limit_eval else dev_rows
        recs = evaluate(model, tok, rows, group, "dev", device, judge=None, max_new=200)
        n = [r for r in recs if r["parsed_ok"]]
        acc = sum(r["field_correct"] for r in recs) / max(1, len(recs))
        fmt = len(n) / max(1, len(recs))
        return acc, fmt

    curve = open(os.path.join(run_dir, "train_curve.jsonl"), "w", encoding="utf-8")
    best = {"acc": -1.0, "epoch": None}
    rng = random.Random(E.DATA_SEED * 100 + 10)
    step = 0
    for epoch in range(a.epochs):
        order = list(range(len(train_rows)))
        rng.shuffle(order)
        for i in range(0, len(order), a.accum):
            if a.max_train_steps and step >= a.max_train_steps:
                break
            batch_rows = [train_rows[j] for j in order[i:i + a.accum]]
            ids, labels = pad_batch(batch_rows, tok, a.max_len, pad_id)
            ids, labels = ids.to(device), labels.to(device)
            leak = C.leak_rate(ids[:, :-1].reshape(-1).tolist(), labels[:, 1:].reshape(-1).tolist())
            if leak >= LEAK_LIMIT:
                raise E.Gate(f"泄漏检查失败：x[t]==y[t] 比例 {leak:.3f} ≥ {LEAK_LIMIT}，标签没有右移，立即停止")
            # micro-batch 1 + 梯度累积：一次前向整个 batch 会在 24G 卡上直接爆显存
            opt.zero_grad(set_to_none=True)
            n_micro = ids.shape[0]
            total = 0.0
            for k in range(n_micro):
                logits = model(input_ids=ids[k:k + 1]).logits
                loss = shifted_loss(logits, labels[k:k + 1]) / n_micro
                loss.backward()
                total += float(loss.item())
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
            opt.step()
            step += 1
            curve.write(json.dumps({"step": step, "epoch": epoch, "loss": round(total, 6),
                                    "dev_field_acc": None}, ensure_ascii=False) + "\n")
            if step % 20 == 0:
                curve.flush()
        acc, fmt = dev_acc()
        curve.write(json.dumps({"step": step, "epoch": epoch, "loss": None, "dev_field_acc": round(acc, 4),
                                "dev_format_rate": round(fmt, 4)}, ensure_ascii=False) + "\n")
        curve.flush()
        print(f"  epoch {epoch}: dev field acc {acc:.4f}（格式合规 {fmt:.2f}）", flush=True)
        if acc > best["acc"]:
            best = {"acc": acc, "epoch": epoch}
            model.save_pretrained(os.path.join(run_dir, "adapter"), safe_serialization=True)
        if a.max_train_steps and step >= a.max_train_steps:
            break
    curve.close()
    if not os.path.exists(os.path.join(run_dir, "adapter")):
        model.save_pretrained(os.path.join(run_dir, "adapter"), safe_serialization=True)

    # ---- 生成 ----
    model.eval()
    recs = []
    splits = ["dev"] + (["test", "test_natural", "ood"] if a.final else [])
    for split in splits:
        rows = load_jsonl(os.path.join(a.data_dir, SPLIT_FILE[split]))
        if a.limit_eval:
            rows = rows[:a.limit_eval]
        recs += evaluate(model, tok, rows, group, split, device, judge=judge)
    pd.DataFrame(recs).to_parquet(os.path.join(run_dir, "generations.parquet"), index=False)
    cfg = {"group": group, "init": a.init, "cpt_run": a.cpt_run, "model": model_name, "lr": a.lr,
           "epochs": a.epochs, "lora_r": a.lora_r, "lora_alpha": a.lora_alpha, "max_len": a.max_len,
           "accum": a.accum, "seed": a.seed, "steps": step, "best_epoch": best["epoch"],
           "best_dev_field_acc": best["acc"], "final": bool(a.final), "judge": a.judge, "device": device}
    json.dump(cfg, open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    fmt_rate = sum(r["parsed_ok"] for r in recs) / max(1, len(recs))
    E.write_review(run_dir, f"n10 SFT {a.run_name}（{group}）",
                   {"组": group, "init": a.init, "步数": step, "best epoch": best["epoch"],
                    "dev 字段准确率": round(best["acc"], 4), "格式合规率": round(fmt_rate, 4),
                    "生成条数": len(recs), "设备": device}, None, warnings)
    E.write_summary(run_dir, "n10_sft", True, started, vars(a), [], [], {"steps": step, "generations": len(recs)}, warnings)
    print(f"n10 完成：{group}，{step} 步，dev 字段准确率 {best['acc']:.4f}，生成 {len(recs)} 条")


if __name__ == "__main__":
    main()
