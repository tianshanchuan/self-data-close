#!/usr/bin/env python3
"""环视阶段 4a：把 nuScenes 3D 框投影到 6 路相机，生成 COCO 版式的 2D 检测数据集。

产物与 dataset.coco 同构（images/ + annotations/instances_{train,val,test}.json + manifest.parquet + build_report.json），
因此训练、评测、切片、挖掘、扩展、门禁等作业可直接复用。

- 类别映射到 COCO 80 类的名字（car/truck/bus/person/bicycle/motorcycle），沿用预训练检测头（classes-mode coco80）；
- 每个关键帧的 6 路相机各算一张图；3D 框用标定投影到像素平面，取可见顶点的外接框；
- 按 scene 切分 train/val/test（同一场景不跨切分，避免相邻帧泄漏），test 固定、写 test_ids_hash。
图像不复制，manifest 记录 nuScenes 原图的相对路径（images/ 仅作占位；训练脚本按 file_name 读原图需 --image-root）。
为简化闭环打通，这里把每路相机图复制进 images/（mini 体量可接受）。
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import time

import numpy as np

from _common import write_json_atomic, write_text_atomic  # noqa: E402

CAMS = ["CAM_FRONT", "CAM_FRONT_RIGHT", "CAM_BACK_RIGHT", "CAM_BACK", "CAM_BACK_LEFT", "CAM_FRONT_LEFT"]
# nuScenes 类别前缀 → COCO 类名（沿用预训练头）
NU2COCO = [
    ("human.pedestrian", "person"), ("vehicle.bicycle", "bicycle"), ("vehicle.motorcycle", "motorcycle"),
    ("vehicle.car", "car"), ("vehicle.truck", "truck"), ("vehicle.bus", "bus"),
    ("vehicle.emergency", "truck"), ("vehicle.construction", "truck"), ("vehicle.trailer", "truck"),
]
COCO_IDS = {"person": 1, "bicycle": 2, "car": 3, "motorcycle": 4, "bus": 6, "truck": 8}


def quat_to_rot(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])


def box_corners(center, size, rot):
    w, l, h = size  # nuScenes: width,length,height
    x = l / 2 * np.array([1, 1, 1, 1, -1, -1, -1, -1])
    y = w / 2 * np.array([1, -1, -1, 1, 1, -1, -1, 1])
    z = h / 2 * np.array([1, 1, -1, -1, 1, 1, -1, -1])
    corners = rot @ np.vstack([x, y, z])
    return corners + np.array(center).reshape(3, 1)


def coco_name(cat):
    for pre, name in NU2COCO:
        if cat.startswith(pre):
            return name
    return None


def load_table(root, name):
    return json.load(open(os.path.join(root, name + ".json"), encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nuscenes-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cams", default=",".join(CAMS), help="参与的相机，逗号分隔")
    ap.add_argument("--min-box-px", type=float, default=8.0, help="投影后框的最小边长（像素），过小丢弃")
    ap.add_argument("--test-scenes", type=int, default=2, help="留作 test 的场景数")
    ap.add_argument("--val-scenes", type=int, default=1, help="留作 val 的场景数")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    t0 = time.time()

    meta = os.path.join(args.nuscenes_dir, "v1.0-mini")
    root = args.nuscenes_dir
    if not os.path.isdir(meta):
        meta, root = args.nuscenes_dir, os.path.dirname(args.nuscenes_dir.rstrip("/"))
    cams = [c for c in args.cams.split(",") if c]

    samples = load_table(meta, "sample")
    sdata = load_table(meta, "sample_data")
    ego = {e["token"]: e for e in load_table(meta, "ego_pose")}
    calib = {c["token"]: c for c in load_table(meta, "calibrated_sensor")}
    sensor = {s["token"]: s for s in load_table(meta, "sensor")}
    scenes = {s["token"]: s for s in load_table(meta, "scene")}
    anns = load_table(meta, "sample_annotation")
    cats = {c["token"]: c for c in load_table(meta, "category")} if os.path.isfile(os.path.join(meta, "category.json")) else {}
    inst = {i["token"]: i for i in load_table(meta, "instance")}
    anns_by_sample = {}
    for a in anns:
        anns_by_sample.setdefault(a["sample_token"], []).append(a)

    chan_of = {cs["token"]: (sensor.get(cs["sensor_token"]) or {}).get("channel") for cs in calib.values()}
    cam_sd = {}  # (sample_token, channel) -> sample_data
    for sd in sdata:
        if sd.get("is_key_frame") and chan_of.get(sd["calibrated_sensor_token"]) in cams:
            cam_sd[(sd["sample_token"], chan_of[sd["calibrated_sensor_token"]])] = sd

    # 场景切分（固定种子）
    sc_tokens = sorted({s["scene_token"] for s in samples})
    rng = __import__("random").Random(args.seed)
    rng.shuffle(sc_tokens)
    test_sc = set(sc_tokens[:args.test_scenes])
    val_sc = set(sc_tokens[args.test_scenes:args.test_scenes + args.val_scenes])

    def split_of(scene_token):
        return "test" if scene_token in test_sc else "val" if scene_token in val_sc else "train"

    out_img = os.path.join(args.out, "images")
    out_ann = os.path.join(args.out, "annotations")
    os.makedirs(out_img, exist_ok=True)
    os.makedirs(out_ann, exist_ok=True)
    categories = [{"id": cid, "name": nm} for nm, cid in sorted(COCO_IDS.items(), key=lambda x: x[1])]
    coco = {sp: {"images": [], "annotations": [], "categories": categories} for sp in ("train", "val", "test")}
    manifest = []
    ann_id = 1
    img_id = 0
    kept_boxes = 0
    for s in samples:
        sp = split_of(s["scene_token"])
        sample_anns = anns_by_sample.get(s["token"], [])
        for cam in cams:
            sd = cam_sd.get((s["token"], cam))
            if not sd:
                continue
            cs = calib[sd["calibrated_sensor_token"]]
            pose = ego[sd["ego_pose_token"]]
            K = np.array(cs["camera_intrinsic"])
            if K.shape != (3, 3):
                continue
            ego_R = quat_to_rot(pose["rotation"])
            ego_t = np.array(pose["translation"])
            cam_R = quat_to_rot(cs["rotation"])
            cam_t = np.array(cs["translation"])
            W, H = sd.get("width", 1600), sd.get("height", 900)
            img_id += 1
            fn = f"{sp}_{img_id:06d}_{cam}.jpg"
            src = os.path.join(root, sd["filename"])
            boxes = []
            for a in sample_anns:
                nm = coco_name(cats.get(inst.get(a["instance_token"], {}).get("category_token"), {}).get("name", ""))
                if not nm or nm not in COCO_IDS:
                    continue
                corners = box_corners(a["translation"], a["size"], quat_to_rot(a["rotation"]))
                pc = ego_R.T @ (corners - ego_t.reshape(3, 1))
                pc = cam_R.T @ (pc - cam_t.reshape(3, 1))
                if (pc[2] <= 0.5).all():
                    continue
                front = pc[:, pc[2] > 0.5]
                if front.shape[1] < 1:
                    continue
                uv = K @ front
                uv = uv[:2] / uv[2]
                x1, y1 = float(uv[0].min()), float(uv[1].min())
                x2, y2 = float(uv[0].max()), float(uv[1].max())
                x1, y1 = max(0.0, x1), max(0.0, y1)
                x2, y2 = min(W, x2), min(H, y2)
                if x2 - x1 < args.min_box_px or y2 - y1 < args.min_box_px:
                    continue
                boxes.append((COCO_IDS[nm], [x1, y1, x2 - x1, y2 - y1]))
            if not boxes:
                continue
            if os.path.isfile(src):
                try:
                    shutil.copyfile(src, os.path.join(out_img, fn))
                except OSError:
                    pass
            coco[sp]["images"].append({"id": img_id, "file_name": fn, "width": W, "height": H})
            for cid, bb in boxes:
                coco[sp]["annotations"].append({"id": ann_id, "image_id": img_id, "category_id": cid,
                                                "bbox": [round(v, 2) for v in bb], "area": round(bb[2] * bb[3], 2), "iscrowd": 0})
                ann_id += 1
                kept_boxes += 1
            manifest.append({"image_id": img_id, "file_name": fn, "width": W, "height": H,
                             "n_boxes": len(boxes), "split": sp, "scene": scenes.get(s["scene_token"], {}).get("name", ""), "camera": cam})

    for sp in ("train", "val", "test"):
        json.dump(coco[sp], open(os.path.join(out_ann, f"instances_{sp}.json"), "w", encoding="utf-8"), ensure_ascii=False)

    def ids_hash(sp):
        ids = sorted(im["id"] for im in coco[sp]["images"])
        return hashlib.sha1(",".join(map(str, ids)).encode()).hexdigest()[:16]

    test_hash, val_hash = ids_hash("test"), ids_hash("val")
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq

        pq.write_table(pa.Table.from_pylist(manifest), os.path.join(args.out, "manifest.parquet"))
    except Exception as e:  # noqa: BLE001
        print(f"manifest.parquet 写入失败：{e}")
        raise SystemExit(1)

    counts = {sp: {"images": len(coco[sp]["images"]), "boxes": len(coco[sp]["annotations"])} for sp in ("train", "val", "test")}
    report = {
        "task": "nuScenes 3D→2D 投影建集（COCO 版式）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "nuScenes v1.0-mini",
        "cameras": cams,
        "images": sum(c["images"] for c in counts.values()),
        "boxes": kept_boxes,
        "classes": len(categories),
        "class_map": {nm: cid for nm, cid in COCO_IDS.items()},
        "mode": "build",
        "dedupe": False,
        "test_fixed": True,
        "test_ids_hash": test_hash,
        "val_ids_hash": val_hash,
        "train": counts["train"], "val": counts["val"], "test": counts["test"],
        "test_scenes": sorted(test_sc), "val_scenes": sorted(val_sc),
        "seed": args.seed,
        "out": os.path.abspath(args.out),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    write_json_atomic(os.path.join(args.out, "build_report.json"), report)
    card = (f"# nuScenes 2D 检测数据集（投影自 3D 框）\n\n"
            f"- 来源：nuScenes v1.0-mini，{len(cams)} 路相机\n"
            f"- 图片 {report['images']}，框 {kept_boxes}，类别 {len(categories)}（映射到 COCO 名）\n"
            f"- 切分（按场景，不跨切分）：train {counts['train']['images']} / val {counts['val']['images']} / test {counts['test']['images']}\n"
            f"- test_ids_hash={test_hash}\n")
    write_text_atomic(os.path.join(args.out, "DATASET_CARD.md"), card)
    print(f"建集完成：train {counts['train']['images']} / val {counts['val']['images']} / test {counts['test']['images']} 图，共 {kept_boxes} 框")


if __name__ == "__main__":
    main()
