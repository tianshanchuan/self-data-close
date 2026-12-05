#!/usr/bin/env python3
"""下载 Qwen3-8B-Base 到本地目录（走 hf-mirror，支持断点续传）。

用法：HF_ENDPOINT=https://hf-mirror.com python fetch_qwen3_8b.py [目标目录]
重跑即续传：已完成的文件跳过，未完成的从 .incomplete 继续。
"""
import os
import sys
import time

from huggingface_hub import snapshot_download

REPO = "Qwen/Qwen3-8B-Base"
DEST = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/models/Qwen3-8B-Base")

if __name__ == "__main__":
    os.makedirs(DEST, exist_ok=True)
    print(f"repo={REPO}\ndest={DEST}\nendpoint={os.environ.get('HF_ENDPOINT')}", flush=True)
    t0 = time.time()
    path = snapshot_download(
        repo_id=REPO,
        local_dir=DEST,
        allow_patterns=[
            "*.safetensors", "*.json", "*.txt", "*.model", "merges.txt", "vocab.json", "*.py",
        ],
        ignore_patterns=["*.pth", "*.bin", "*.gguf", "*.onnx", "*.h5", "*.msgpack"],
        max_workers=8,
    )
    dt = time.time() - t0
    total = sum(
        os.path.getsize(os.path.join(dp, f))
        for dp, _, fs in os.walk(DEST) for f in fs
    )
    print(f"完成：{path}  用时 {dt/60:.1f} 分钟  共 {total/1e9:.2f} GB", flush=True)
