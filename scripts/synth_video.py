#!/usr/bin/env python3
"""合成测试视频：10 秒 30fps，一个移动方块 + 帧号，作为抽帧与去重的确定性输入。"""
import argparse
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    import cv2
    import numpy as np

    fps, w, h, seconds = 30, 640, 360, 10
    frames = fps * seconds
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(args.out, fourcc, fps, (w, h))
    if not writer.isOpened():
        raise SystemExit(f"无法创建视频：{args.out}")
    for i in range(frames):
        img = np.full((h, w, 3), 235, dtype=np.uint8)
        x = int(40 + (w - 120) * (i % frames) / frames)
        cv2.rectangle(img, (x, 140), (x + 80, 220), (30, 60, 190), -1)
        cv2.putText(img, f"frame {i:04d}", (16, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (40, 40, 40), 2)
        writer.write(img)
    writer.release()
    size = os.path.getsize(args.out)
    print(f"生成视频：{args.out}")
    print(f"规格：{w}x{h} / {fps}fps / {seconds}s / {frames} 帧 / {size/1024/1024:.2f} MB")


if __name__ == "__main__":
    main()
