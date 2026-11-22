#!/usr/bin/env python3
"""采样配比：按领域/质量加权采样，固定随机种子，保证可复现（重跑哈希一致）。
输出 sample_config.json（含种子、权重、源哈希、结果哈希）与 sampled.jsonl。
"""
import argparse
import hashlib
import json
import os
import random
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402

DOMAINS = {
    "camera": ["相机", "图像", "视觉", "帧", "分辨率"],
    "lidar": ["点云", "激光", "标定", "坐标", "雷达"],
    "label": ["标注", "标签", "质检", "抽检", "kappa"],
    "eval": ["评测", "指标", "对照", "回归", "污染"],
    "stream": ["回流", "监控", "实时", "流式", "采集"],
}


def domain_of(text):
    best, score = "general", 0
    for d, kws in DOMAINS.items():
        s = sum(text.count(k) for k in kws)
        if s > score:
            best, score = d, s
    return best


def sha(texts):
    h = hashlib.sha256()
    for t in texts:
        h.update(t.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--config", required=True, help="配置 JSON 输出路径")
    ap.add_argument("--seed", type=int, default=2024)
    ap.add_argument("--target", type=int, default=80)
    args = ap.parse_args()

    need_input(args.input, "生成演示语料（quality.inputs）")
    rows = [json.loads(l) for l in open(args.input, encoding="utf-8") if l.strip()]
    weights = {"camera": 0.3, "lidar": 0.2, "label": 0.2, "eval": 0.2, "stream": 0.1, "general": 0.0}
    rng = random.Random(args.seed)

    by_domain = {}
    for r in rows:
        by_domain.setdefault(domain_of(r.get("text", r.get("prompt", ""))), []).append(r)

    picked = []
    for d, w in weights.items():
        pool = by_domain.get(d, [])
        if not pool or w == 0:
            continue
        n = max(1, round(args.target * w))
        rng.shuffle(pool)
        picked.extend(pool[:n])
    # 剩余名额从 general 与其余池补齐（保持确定性）
    rest = [r for r in rows if r not in picked]
    rng.shuffle(rest)
    need = args.target - len(picked)
    if need > 0:
        picked.extend(rest[:need])

    picked.sort(key=lambda r: r.get("id", ""))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_jsonl_atomic(args.out, picked)

    cfg = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seed": args.seed,
        "target": args.target,
        "weights": weights,
        "sourceDocs": len(rows),
        "picked": len(picked),
        "sourceHash": sha([r.get("text", "") for r in rows]),
        "resultHash": sha([r.get("text", "") for r in picked]),
        "domainCounts": {d: sum(1 for r in picked if domain_of(r.get("text", "")) == d) for d in weights},
        "reproducible": "同 seed + 同源数据 → resultHash 不变",
    }
    write_json_atomic(args.config, cfg)

    print(f"源数据 {len(rows)} 条 → 采样 {len(picked)} 条（seed={args.seed}）")
    print(f"领域分布：{cfg['domainCounts']}")
    print(f"结果哈希：{cfg['resultHash']}（重跑不变即证明可复现）")
    print(f"已写入 {args.out} 与 {args.config}")


if __name__ == "__main__":
    main()
