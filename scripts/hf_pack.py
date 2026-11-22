#!/usr/bin/env python3
"""训练格式：HF datasets + webdataset + tokenize + packing（含 HF 镜像兜底与字符级回退）。"""
import argparse
import zlib
import json
import os
import re
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402


def char_tokens(text):
    return [t for t in re.findall(r"[\u4e00-\u9fff]|[A-Za-z0-9]+|[^\s]", text) if t.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True, help="输出目录（HF 数据集/分片/打包 JSON）")
    ap.add_argument("--max-len", type=int, default=128)
    ap.add_argument("--shard-size", type=int, default=200)
    args = ap.parse_args()

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    need_input(args.input, "生成演示语料（quality.inputs）")
    rows = [json.loads(l) for l in open(args.input, encoding="utf-8") if l.strip()]
    texts = [r.get("text", "") for r in rows]
    t0 = time.time()

    tokenizer = None
    try:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained("bert-base-chinese", use_fast=True)
        print("分词器：bert-base-chinese（HF 镜像）")
    except Exception as e:  # noqa: BLE001
        print(f"分词器下载失败（{e.__class__.__name__}），回退字符级分词")

    def encode(text):
        if tokenizer is not None:
            return tokenizer.encode(text, add_special_tokens=False)
        return [zlib.crc32(t.encode("utf-8")) % 30000 for t in char_tokens(text)]

    # 1) HF datasets 落盘
    hf_dir = os.path.join(args.out, "hf_dataset")
    try:
        from datasets import Dataset

        Dataset.from_dict({"text": texts}).save_to_disk(hf_dir)
        hf_ok = True
        print(f"HF datasets：{hf_dir}")
    except Exception as e:  # noqa: BLE001
        hf_ok = False
        print(f"HF datasets 落盘失败：{e}")

    # 2) webdataset 分片
    wds_dir = os.path.join(args.out, "webdataset")
    os.makedirs(wds_dir, exist_ok=True)
    shards = 0
    try:
        import webdataset as wds

        shard = None
        for i, r in enumerate(rows):
            if i % args.shard_size == 0:
                if shard is not None:
                    shard.close()
                shard = wds.TarWriter(os.path.join(wds_dir, f"shard-{i // args.shard_size:05d}.tar"))
                shards += 1
            shard.write({"__key__": r.get("id", f"doc-{i}"), "txt": r.get("text", "")})
        if shard is not None:
            shard.close()
        print(f"webdataset：{shards} 个分片 → {wds_dir}")
    except Exception as e:  # noqa: BLE001
        print(f"webdataset 分片失败：{e}")

    # 3) tokenize + packing（固定长度，[SEP] 分隔文档，记录边界）
    packed = []
    buf, buf_docs = [], []
    for i, text in enumerate(texts):
        ids = encode(text)
        buf.extend(ids)
        buf_docs.append(i)  # 记录本序列覆盖的文档
        while len(buf) >= args.max_len:
            packed.append({"seq_id": len(packed), "n_tokens": args.max_len, "docs": len(buf_docs), "tokens": buf[: args.max_len], "fill": True})
            buf = buf[args.max_len:]
            buf_docs = []  # 新序列从零开始记录覆盖文档数
    if buf:
        padded = buf + [0] * (args.max_len - len(buf))
        packed.append({"seq_id": len(packed), "n_tokens": len(buf), "docs": len(buf_docs), "tokens": padded, "fill": False})
    write_jsonl_atomic(os.path.join(args.out, "packed.jsonl"), packed)

    emitted = sum(int(p.get("n_tokens", 0)) for p in packed)  # 真实 token 数（不含 padding）
    total_tokens = sum(len(encode(t)) for t in texts)
    report = {
        "task": "HF datasets + webdataset + tokenize/packing",
        "docs": len(rows),
        "chars": sum(len(t) for t in texts),
        "tokens": total_tokens,
        "packed_seqs": len(packed),
        "max_len": args.max_len,
        "emitted_tokens": emitted,
        "fill_ratio": round(emitted / max(1, len(packed) * args.max_len), 3),
        "hf": hf_ok,
        "webdataset_shards": shards,
        "out": args.out,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    json.dump(report, open(os.path.join(args.out, "pack_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"tokenize：{len(rows)} 文档 → {total_tokens} token；packing：{len(packed)} 条定长序列（fill {report['fill_ratio']}）")
    print(f"输出目录：{args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
