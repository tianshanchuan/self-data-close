#!/usr/bin/env python3
"""图像归一化 + 按时间分区写 Parquet：解码 → 尺寸归一化 → 按时间桶分区落 Parquet。"""
import argparse
import json
import os
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True, help="源图像目录（jpg/png）")
    ap.add_argument("--out", required=True, help="归一化图像输出目录")
    ap.add_argument("--parquet", required=True, help="Parquet 数据集输出目录（按 ts_bucket 分区）")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=360)
    ap.add_argument("--fps", type=float, default=30.0)
    args = ap.parse_args()

    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    from PIL import Image

    files = sorted(
        f for f in os.listdir(args.frames) if f.lower().endswith((".jpg", ".jpeg", ".png"))
    )
    if not files:
        raise SystemExit(f"目录里没有图像：{args.frames}")

    os.makedirs(args.out, exist_ok=True)
    rows = []
    t0 = time.time()
    base_ts = 1710000000  # 演示用起始时间（2024-03-09 附近）
    for idx, name in enumerate(files):
        src = os.path.join(args.frames, name)
        img = Image.open(src).convert("RGB").resize((args.width, args.height), Image.LANCZOS)
        dst = os.path.join(args.out, name)
        img.save(dst, quality=92)
        ts = int(base_ts + idx / args.fps)
        bucket = time.strftime("%Y%m%d", time.localtime(ts))
        rows.append(
            {
                "path": os.path.basename(dst),
                "width": args.width,
                "height": args.height,
                "ts": ts,
                "ts_bucket": bucket,
                "src": name,
            }
        )

    table = pa.Table.from_pylist(rows)
    pq.write_to_dataset(table, root_path=args.parquet, partition_cols=["ts_bucket"])
    buckets = sorted({r["ts_bucket"] for r in rows})
    total = sum(os.path.getsize(os.path.join(args.out, f)) for f in os.listdir(args.out))
    elapsed = int((time.time() - t0) * 1000)

    summary = {
        "task": "图像归一化 + 时间分区 Parquet",
        "frames": len(files),
        "size": f"{args.width}x{args.height}",
        "partitions": buckets,
        "out": args.out,
        "parquet": args.parquet,
        "bytes": total,
        "elapsedMs": elapsed,
    }
    summary_path = os.path.join(args.out, "_normalize_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"归一化 {len(files)} 张 → {args.width}x{args.height}，写入 {args.out}（{total/1024:.1f} KB）")
    print(f"按时间分区写 Parquet → {args.parquet}，分区：{', '.join(buckets)}")
    print(f"完成（{elapsed}ms）")


if __name__ == "__main__":
    main()
