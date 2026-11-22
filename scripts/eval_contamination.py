#!/usr/bin/env python3
"""污染检测：训练语料 vs 评测集 的重复 / 近重复扫描（MinHash LSH + 精确去重）。
输入：corpus.jsonl（训练语料）、questions.jsonl（评测问题）；可选 contaminated 版本。
"""
import argparse
import json
import os
import re
import time


def shingles(text, k=5):
    """字符 n-gram（中文按字切分；CJK 与拉丁统一），与 spark_minhash 的 t[i:i+5] 保持一致。
    空文本返回空集合，调用方必须跳过，不能让空签名进入 LSH。"""
    t = "".join(ch for ch in str(text or "").lower() if not ch.isspace())
    return {t[i:i + k] for i in range(max(0, len(t) - k + 1))}


def need_input(path, hint):
    """输入文件缺失时给出可执行的指引，而不是裸 traceback。"""
    if not os.path.exists(path):
        raise SystemExit(f"缺少输入文件：{path}\n先运行「{hint}」产出它，再重跑本作业。")

def load_jsonl(path):
    need_input(path, "生成演示语料（quality.inputs）")
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--eval", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=0.8)
    args = ap.parse_args()

    from datasketch import MinHash, MinHashLSH

    t0 = time.time()
    corpus = load_jsonl(args.corpus)
    evals = load_jsonl(args.eval)

    def vec(text):
        sh = shingles(text)
        if not sh:
            return None  # 空文本：无法构造有效签名，必须跳过
        m = MinHash(num_perm=128)
        for s in sh:
            m.update(s.encode("utf-8"))
        return m

    lsh = MinHashLSH(threshold=args.threshold, num_perm=128)
    inserted = 0
    for i, row in enumerate(corpus):
        m = vec(row.get("text", ""))
        if m is None:
            continue
        lsh.insert(f"train-{i}", m)
        inserted += 1
    if inserted == 0:
        raise SystemExit("训练语料全部为空文本，无法做污染扫描：请检查 corpus.jsonl 的 text 字段。")

    pairs = []
    contaminated = 0
    for j, row in enumerate(evals):
        m = vec(row.get("prompt", "") or row.get("text", ""))
        if m is None:
            continue
        hits = lsh.query(m)
        if hits:
            contaminated += 1
            pairs.append({"eval": row.get("prompt", row.get("text", ""))[:60], "corpus": hits[:3]})

    # 精确重复率（评测集内部）
    texts = [row.get("prompt", row.get("text", "")) for row in evals]
    exact_dups = len(texts) - len(set(texts))

    rate = contaminated / len(evals) if evals else 0.0
    verdict = "无污染" if contaminated == 0 else ("轻度污染" if rate < 0.2 else "严重污染")
    report = {
        "task": "训练语料 vs 评测集污染扫描（MinHash LSH, 阈值 %.2f）" % args.threshold,
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "corpusSize": len(corpus),
        "evalSize": len(evals),
        "contaminatedEvals": contaminated,
        "contaminationRate": round(rate, 4),
        "exactDuplicatesInEval": exact_dups,
        "pairs": pairs[:20],
        "verdict": verdict,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(args.out)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    os.replace(tmp, args.out)

    print(f"训练语料 {len(corpus)} 条，评测集 {len(evals)} 条（阈值 {args.threshold}）")
    print(f"命中污染的评测条目：{contaminated} 条（{rate:.1%}），评测集内部精确重复：{exact_dups} 条")
    for p in pairs[:5]:
        print(f"  评测「{p['eval']}…」 ≈ 训练 {', '.join(p['corpus'])}")
    print(f"结论：{verdict}")
    print(f"已写入 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
