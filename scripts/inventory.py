#!/usr/bin/env python3
"""数据源盘点：统计 dataclose 数据集与项目产物的样本数、格式与磁盘占用，写 JSON 清单。"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DATACLOSE = __import__("_common").dataclose_dir()


def walk(path):
    n = 0
    size = 0
    for root, _, files in os.walk(path):
        for f in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n, size


def dirs_overview(root, limit=12):
    items = []
    if not os.path.isdir(root):
        return items
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        n, size = walk(p)
        items.append({"name": name, "files": n, "bytes": size})
    items.sort(key=lambda x: -x["bytes"])
    return items[:limit]


def cam_counts(root):
    out = {}
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        n = 0
        for _, _, files in os.walk(p):
            n += sum(1 for f in files if f.lower().endswith((".jpg", ".jpeg", ".png")))
        if n:
            out[name] = n
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--artifacts", default=os.path.join(os.path.dirname(__file__), "..", "data", "artifacts"))
    args = ap.parse_args()

    data_root = os.path.join(DATACLOSE, "datasets", "data")
    report = {
        "generatedAt": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "datasetsRoot": data_root,
        "datasets": dirs_overview(data_root),
        "cameras": cam_counts(os.path.join(data_root, "samples")),
        "label2": sum(1 for _, _, fs in os.walk(os.path.join(data_root, "training", "label_2")) for f in fs if f.endswith(".txt")),
        "v1_0_mini": sum(1 for _, _, fs in os.walk(os.path.join(data_root, "v1.0-mini")) for f in fs if f.endswith(".json")),
        "artifacts": dirs_overview(os.path.abspath(args.artifacts)),
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"数据源盘点 -> {args.out}")
    print(f"数据集目录：{data_root}")
    print(f"KITTI 标注：{report['label2']} 个 txt | nuScenes 元数据：{report['v1_0_mini']} 个 json")
    if report["cameras"]:
        print("相机图像：" + "，".join(f"{k} {v}" for k, v in report["cameras"].items()))
    for d in report["datasets"][:6]:
        print(f"  {d['name']:<14} {d['files']:>6} 个文件  {d['bytes']/1024/1024:>8.1f} MB")
    for a in report["artifacts"][:6]:
        print(f"  产物 {a['name']:<13} {a['files']:>6} 个文件  {a['bytes']/1024:>8.1f} KB")


if __name__ == "__main__":
    main()
