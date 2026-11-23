#!/usr/bin/env python3
"""平台入口：YOLO 预标注。

自动选择图片目录并代调 dataclose 的 PySpark 预标注脚本：
  优先 --images-dir 参数（可多次），否则 $ARTIFACTS/coco_dataset/images → $ARTIFACTS/frames。
0 张图片时明确报错，而不是静默产出 0 行。
"""
import argparse
import glob
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DATACLOSE = __import__("_common").dataclose_dir()
SCRIPT = os.path.join(DATACLOSE, "projects", "pyspark-special", "yolo_prelabel.py")


def count_images(d):
    if not d or not os.path.isdir(d):
        return 0
    n = 0
    for pat in ("*.jpg", "*.jpeg", "*.png"):
        n += len(glob.glob(os.path.join(d, pat)))
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--images-dir", action="append", default=[], help="候选图片目录（按顺序取第一个非空）")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--model", default="yolov8n.pt")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    arts = os.environ.get("ARTIFACTS") or ""
    cands = list(args.images_dir) or [os.path.join(arts, "coco_dataset", "images"), os.path.join(arts, "frames")]
    chosen = None
    for d in cands:
        n = count_images(d)
        print(f"候选图片目录：{d} → {n} 张")
        if n > 0 and chosen is None:
            chosen = d
    if not chosen:
        raise SystemExit(
            "没有找到图片：请先运行「COCO 检测建集」（产出 coco_dataset/images）"
            "或「视频抽帧」（产出 frames/），再跑本作业。"
        )

    cmd = [sys.executable, SCRIPT, "--images", chosen, "--out", args.out]
    if args.limit:
        cmd += ["--limit", str(args.limit)]
    cmd += ["--smoke"] if args.smoke else ["--model", args.model]
    print(f"预标注：{chosen} → {args.out}（{'smoke 冒烟' if args.smoke else args.model}）")
    sys.exit(subprocess.run(cmd).returncode)


if __name__ == "__main__":
    main()
