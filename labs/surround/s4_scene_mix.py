"""阶段 4.2：按场景标签配比抽样，产出 COCO 版式训练集 + 数据卡片。

输入：
  - 平台已产出的 nuScenes 2D 数据集（dataset.nuscenes-2d 的产物，COCO 版式，manifest 里有 scene/camera）
  - 场景标签宽表 out/scene/scene_tag_wide.parquet（s3_clips.py 产出）
  - 配比，例如 --mix "night=0.3,turn=0.2,ped=0.2"，剩余比例由"其它"补足
规则：
  - 只从 train 切分里抽，test/val 原样保留（test_ids_hash 不变，和平台评测兼容）
  - 每张图按"它所在场景的片段标签"归类：先匹配到的类别优先
  - 抽样固定种子，可复现；卡片写出目标配比、实际配比、各类可用量

运行：python labs/surround/s4_scene_mix.py --base <nuscenes_dataset 目录> --mix "night=0.3,turn=0.2,ped=0.2" --n 600
"""
import argparse
import json
import os
import random
import shutil

import pandas as pd

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--base", required=True, help="nuScenes 2D 数据集目录（含 images/ annotations/ manifest.parquet）")
ap.add_argument("--mix", default="night=0.3,turn=0.2,ped=0.2")
ap.add_argument("--n", type=int, default=600, help="训练集目标图片数")
ap.add_argument("--seed", type=int, default=42)
ap.add_argument("--out", default=os.path.join(E.OUT, "scene_mix_dataset"))
args = ap.parse_args()

RULES = {  # 类别名 -> 片段标签上的判定
    "night": lambda w: w.is_night.any(),
    "turn": lambda w: w.motion.str.startswith("turn").any(),
    "ped": lambda w: (w.n_pedestrian >= 5).any(),
    "rain": lambda w: w.is_rain.any(),
}
target = {k: float(v) for k, v in (x.split("=") for x in args.mix.split(","))}
target["other"] = max(0.0, 1 - sum(target.values()))

mf = pd.read_parquet(os.path.join(args.base, "manifest.parquet"))
wide = pd.read_parquet(os.path.join(E.OUT, "scene", "scene_tag_wide.parquet"))
tags_by_scene = {sc: g for sc, g in wide.groupby("scene")}


def bucket(scene):
    w = tags_by_scene.get(scene)
    if w is None:
        return "other"
    for k in target:
        if k != "other" and RULES[k](w):
            return k
    return "other"


train = mf[mf.split == "train"].copy()
train["bucket"] = train.scene.map(bucket)
rng = random.Random(args.seed)
picked, avail = [], train.bucket.value_counts().to_dict()
for k, share in target.items():
    pool = train[train.bucket == k].image_id.tolist()
    rng.shuffle(pool)
    picked += pool[: int(round(share * args.n))]
keep = set(picked) | set(mf[mf.split != "train"].image_id)

# 写出 COCO 版式数据集（标注按 image_id 过滤，图片软链接）
os.makedirs(os.path.join(args.out, "annotations"), exist_ok=True)
img_out = os.path.join(args.out, "images")
os.makedirs(img_out, exist_ok=True)
for sp in ("train", "val", "test"):
    d = json.load(open(os.path.join(args.base, "annotations", f"instances_{sp}.json"), encoding="utf-8"))
    ids = {im["id"] for im in d["images"] if im["id"] in keep}
    d["images"] = [im for im in d["images"] if im["id"] in ids]
    d["annotations"] = [a for a in d["annotations"] if a["image_id"] in ids]
    json.dump(d, open(os.path.join(args.out, "annotations", f"instances_{sp}.json"), "w", encoding="utf-8"))
    for im in d["images"]:
        dst = os.path.join(img_out, im["file_name"])
        if not os.path.lexists(dst):
            os.symlink(os.path.abspath(os.path.join(args.base, "images", im["file_name"])), dst)
sub = mf[mf.image_id.isin(keep)]
sub.to_parquet(os.path.join(args.out, "manifest.parquet"), index=False)
br = json.load(open(os.path.join(args.base, "build_report.json"), encoding="utf-8"))
actual = train[train.image_id.isin(picked)].bucket.value_counts(normalize=True).round(3).to_dict()
br.update({"task": "按场景标签配比抽样", "mode": "scene-mix", "base": os.path.abspath(args.base),
           "mix_target": target, "mix_actual": actual, "available": avail, "seed": args.seed,
           "train": {"images": int((sub.split == "train").sum())}})
json.dump(br, open(os.path.join(args.out, "build_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
card = "# 配比训练集\n\n| 类别 | 目标 | 实际 | 可用 |\n|---|---|---|---|\n" + "\n".join(
    f"| {k} | {target[k]:.2f} | {actual.get(k, 0):.2f} | {avail.get(k, 0)} |" for k in target)
open(os.path.join(args.out, "DATASET_CARD.md"), "w", encoding="utf-8").write(card)
print(card)
print(f"\n输出：{args.out}（test_ids_hash 沿用 {br.get('test_ids_hash')}）")
