#!/usr/bin/env python3
"""真实评测：用 lm-evaluation-harness 跑开源小模型（默认 Qwen2.5-0.5B-Instruct）。
输出 results.json + 报告，记录任务分数与样本数，供对照/回归使用。
"""
import argparse
import json
import os
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--tasks", default="arc_easy")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    t0 = time.time()
    import lm_eval

    print(f"lm-eval：model={args.model} tasks={args.tasks} limit={args.limit}")
    results = lm_eval.simple_evaluate(
        model="hf",
        model_args=f"pretrained={args.model},dtype=float32",
        tasks=[t.strip() for t in args.tasks.split(",") if t.strip()],
        limit=args.limit,
        device="cpu",
        batch_size=4,
        num_fewshot=0,
    )
    metrics = {}
    for task, data in (results.get("results") or {}).items():
        metrics[task] = {
            k: round(v, 4) if isinstance(v, (int, float)) else v
            for k, v in data.items()
            if isinstance(v, (int, float)) and not k.endswith("_stderr")
        }
    out = {
        "task": "lm-evaluation-harness 真实评测",
        "model": args.model,
        "tasks": args.tasks,
        "limit": args.limit,
        "results": metrics,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"结果：{json.dumps(metrics, ensure_ascii=False)}")
    print(f"写入 {args.out}（{out['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
