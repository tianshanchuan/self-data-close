#!/usr/bin/env python3
"""YOLOv8n 微调：COCO 建集产物 → YOLO 格式 → 在 MPS/CPU 上训练 → 报告 mAP。
输入：dataset.coco 产物（images/ + annotations/instances_train.json/instances_test.json）。

可信度修复（2026-11）：
- 默认 --classes-mode coco80：按类名映射到预训练 yolov8n 的 80 类，检测头沿用预训练权重；
  旧行为（只保留子集里出现的类，nc≠80 → 检测头重新初始化）保留为 --classes-mode subset，用于对照；
- 支持 --freeze N 冻结前 N 层（小样本微调常用，默认 10 = 冻结骨干）；
- 报告写清 metric_source（ultralytics val 的口径），评测站用 pycocotools 对账。
"""
import argparse
import json
import os
import shutil
import time

from _common import write_json_atomic


def coco_to_yolo(coco_path, img_dir, out_dir, split, name_to_idx=None):
    """COCO 标注 → YOLO 标签（cx cy w h，归一化）+ images 软链。
    name_to_idx 给定时按类名映射（coco80）；否则按子集内类别重新编号（subset）。"""
    data = json.load(open(coco_path, encoding="utf-8"))
    imgs = {im["id"]: im for im in data["images"]}
    cats = sorted(data["categories"], key=lambda c: c["id"])
    if name_to_idx is not None:
        cat_index = {c["id"]: name_to_idx[c["name"]] for c in cats if c["name"] in name_to_idx}
    else:
        cat_index = {c["id"]: i for i, c in enumerate(cats)}
    label_dir = os.path.join(out_dir, "labels", split)
    image_dir = os.path.join(out_dir, "images", split)
    os.makedirs(label_dir, exist_ok=True)
    os.makedirs(image_dir, exist_ok=True)
    lines_by_img = {im_id: [] for im_id in imgs}
    dropped = 0
    for a in data["annotations"]:
        im = imgs.get(a["image_id"])
        if im is None or a.get("iscrowd"):
            continue
        x, y, w, h = a["bbox"]
        cls = cat_index.get(a["category_id"])
        if cls is None:
            dropped += 1
            continue
        cx = (x + w / 2) / im["width"]
        cy = (y + h / 2) / im["height"]
        lines_by_img[a["image_id"]].append(f"{cls} {cx:.6f} {cy:.6f} {w / im['width']:.6f} {h / im['height']:.6f}")
    n_img = 0
    for im_id, lines in lines_by_img.items():
        if not lines:
            continue
        im = imgs[im_id]
        src = os.path.join(img_dir, im["file_name"])
        dst = os.path.join(image_dir, im["file_name"])
        if not os.path.exists(dst):
            try:
                os.symlink(os.path.abspath(src), dst)
            except OSError:
                shutil.copyfile(src, dst)
        with open(os.path.join(label_dir, os.path.splitext(im["file_name"])[0] + ".txt"), "w") as f:
            f.write("\n".join(lines))
        n_img += 1
    return cats, n_img, dropped



def _dataset_identity(ds_dir):
    """数据集身份：建集报告里的 test/val 切分哈希（评测端据此确认测试集来自同一版本）。湖仓导出目录与原目录同构，带同一份 build_report。"""
    try:
        br = json.load(open(os.path.join(ds_dir, "build_report.json"), encoding="utf-8"))
        return {"test_ids_hash": br.get("test_ids_hash"), "val_ids_hash": br.get("val_ids_hash"), "mode": br.get("mode"), "images": br.get("images")}
    except (OSError, ValueError):
        return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="dataset.coco 产物目录（含 images/ 与 annotations/）")
    ap.add_argument("--out", required=True, help="训练输出目录")
    ap.add_argument("--epochs", type=int, default=50, help="训练轮数上限（配合 --patience 早停）")
    ap.add_argument("--patience", type=int, default=10, help="早停耐心：连续 N 轮验证集无提升就停（ultralytics 默认 100≈不早停）")
    ap.add_argument("--lr0", type=float, default=0.01, help="初始学习率（小样本微调常用 0.001；探针实验再定）")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--freeze", type=int, default=10, help="冻结前 N 层（0=不冻结；10≈冻结 yolov8n 骨干）")
    ap.add_argument("--classes-mode", choices=["coco80", "subset"], default="coco80")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--optimizer", choices=["auto", "SGD", "AdamW", "Adam"], default="auto",
                    help="auto=ultralytics 自动选（会忽略 --lr0）；SGD/AdamW 时 --lr0 才生效")
    ap.add_argument("--warmup-epochs", type=float, default=3.0, help="学习率预热轮数（ultralytics 默认 3）")
    args = ap.parse_args()
    lr0_applies = args.optimizer != "auto"

    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    img_dir = os.path.join(args.dataset, "images")
    ann_dir = os.path.join(args.dataset, "annotations")
    train_ann = os.path.join(ann_dir, "instances_train.json")
    val_ann = os.path.join(ann_dir, "instances_val.json")
    if not os.path.isfile(train_ann):
        raise SystemExit(f"缺少训练标注：{train_ann}（先跑「COCO 检测建集」作业）")
    # 兼容旧版本数据集（没有 val）：从 train 按 seed 切 10% 作 val，并在报告标注
    val_source = "dataset-val"
    fallback_val = None
    if not os.path.isfile(val_ann):
        val_source = "split-from-train"
        fallback_val = os.path.join(args.out, "_val_fallback.json")
        rngv = __import__("random").Random(args.seed)
        data_tr = json.load(open(train_ann, encoding="utf-8"))
        ids = sorted({im["id"] for im in data_tr["images"]})
        rngv.shuffle(ids)
        n_val = max(1, int(len(ids) * 0.1))
        val_ids = set(ids[:n_val])
        sub = {
            "info": data_tr.get("info", {}),
            "licenses": data_tr.get("licenses", []),
            "images": [im for im in data_tr["images"] if im["id"] in val_ids],
            "annotations": [a for a in data_tr["annotations"] if a["image_id"] in val_ids],
            "categories": data_tr["categories"],
        }
        json.dump(sub, open(fallback_val, "w", encoding="utf-8"), ensure_ascii=False)
        # 从 train 标注里剔除 val 图，避免训练泄漏
        train_ids = set(ids) - val_ids
        sub_tr = {
            "info": data_tr.get("info", {}),
            "licenses": data_tr.get("licenses", []),
            "images": [im for im in data_tr["images"] if im["id"] in train_ids],
            "annotations": [a for a in data_tr["annotations"] if a["image_id"] in train_ids],
            "categories": data_tr["categories"],
        }
        train_ann = os.path.join(args.out, "_train_fallback.json")
        json.dump(sub_tr, open(train_ann, "w", encoding="utf-8"), ensure_ascii=False)
        val_ann = fallback_val
        print(f"数据集没有 val 切分：从 train 按 seed={args.seed} 切出 {n_val} 张作为 val")

    import torch
    from ultralytics import YOLO

    weights = "yolov8n.pt"
    model = YOLO(weights)
    pre_names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names))
    name_to_idx = {v: int(k) for k, v in pre_names.items()} if args.classes_mode == "coco80" else None

    yolo_dir = os.path.join(args.out, "yolo_dataset")
    if os.path.isdir(yolo_dir):
        shutil.rmtree(yolo_dir)
    cats, n_train, drop_tr = coco_to_yolo(train_ann, img_dir, yolo_dir, "train", name_to_idx)
    _, n_val, drop_va = coco_to_yolo(val_ann, img_dir, yolo_dir, "val", name_to_idx)
    names = [pre_names[i] for i in sorted(pre_names)] if name_to_idx is not None else [c["name"] for c in cats]
    data_yaml = os.path.join(yolo_dir, "data.yaml")
    with open(data_yaml, "w", encoding="utf-8") as f:
        f.write(f"path: {os.path.abspath(yolo_dir)}\ntrain: images/train\nval: images/val\nnames:\n")
        for i, n in enumerate(names):
            f.write(f"  {i}: {json.dumps(n, ensure_ascii=False)}\n")
    head_reset = len(names) != len(pre_names)
    print(f"YOLO 数据集：train {n_train} 张，val {n_val} 张；类别模式 {args.classes_mode}（{len(names)} 类）"
          f"；检测头重置={head_reset}；丢弃未映射标注 {drop_tr + drop_va} 条")

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"训练设备：{device}（PyTorch {torch.__version__}）· imgsz={args.imgsz} · epochs 上限={args.epochs} · patience={args.patience} · "
          f"optimizer={args.optimizer} · lr0={args.lr0 if lr0_applies else '由 auto 决定（--lr0 不生效）'} · warmup={args.warmup_epochs} · batch={args.batch} · freeze={args.freeze} · seed={args.seed}")
    if not lr0_applies:
        print("⚠ optimizer=auto：ultralytics 会忽略 lr0，自己选优化器与学习率；实际值见训练报告 optimizer_effective / lr0_effective")

    def run(dev):
        return model.train(
            data=data_yaml, epochs=args.epochs, patience=max(1, args.patience), lr0=args.lr0,
            optimizer=args.optimizer, warmup_epochs=args.warmup_epochs,
            imgsz=args.imgsz, batch=args.batch, freeze=args.freeze or None,
            seed=args.seed, device=dev, project=os.path.join(args.out, "run"), name="run", exist_ok=True,
            verbose=False, plots=False, workers=0,
        )

    try:
        run(device)
    except Exception as e:  # noqa: BLE001
        print(f"{device} 训练失败（{e.__class__.__name__}: {e}），回退 CPU")
        device = "cpu"
        run("cpu")

    # 实际生效的优化器与学习率（auto 时与 --lr0 无关）
    opt_eff, lr_eff = args.optimizer, (args.lr0 if lr0_applies else None)
    try:
        opt = model.trainer.optimizer
        opt_eff = type(opt).__name__
        g0 = opt.param_groups[0]
        lr_eff = round(float(g0.get("initial_lr", g0.get("lr"))), 8)
    except Exception:  # noqa: BLE001
        pass
    print(f"实际优化器：{opt_eff} · 实际初始学习率：{lr_eff}")

    # 读取训练曲线：实际轮数、最优轮（按 ultralytics fitness = 0.1*mAP50 + 0.9*mAP50-95）
    csv_path = os.path.join(args.out, "run", "run", "results.csv")
    epochs_ran = 0
    best_epoch = None
    best_fitness = None
    try:
        import csv as _csv

        rows = list(_csv.DictReader(open(csv_path, encoding="utf-8")))
        epochs_ran = len(rows)
        for r in rows:
            try:
                e = int(float(r["epoch"]))
                f = 0.1 * float(r["metrics/mAP50(B)"]) + 0.9 * float(r["metrics/mAP50-95(B)"])
            except (KeyError, ValueError):
                continue
            if best_fitness is None or f > best_fitness:
                best_fitness = f
                best_epoch = e
    except (OSError, ValueError):
        pass
    early_stopped = epochs_ran > 0 and epochs_ran < args.epochs
    print(f"训练曲线：实际 {epochs_ran}/{args.epochs} 轮，最优第 {best_epoch} 轮（fitness={round(best_fitness, 4) if best_fitness is not None else '—'}），早停={'是' if early_stopped else '否'}")

    best = os.path.join(args.out, "run", "run", "weights", "best.pt")
    if not os.path.exists(best):
        best = os.path.join(args.out, "run", "weights", "best.pt")
    metrics = {}
    try:
        val = YOLO(best).val(data=data_yaml, imgsz=args.imgsz, device="cpu", verbose=False, plots=False)
        metrics = {
            "mAP50": round(float(val.box.map50), 4),
            "mAP50-95": round(float(val.box.map), 4),
            "precision": round(float(val.box.mp), 4),
            "recall": round(float(val.box.mr), 4),
        }
        print(f"验证（ultralytics val，imgsz={args.imgsz}）：mAP@0.5={metrics['mAP50']} mAP@0.5:0.95={metrics['mAP50-95']}")
    except Exception as e:  # noqa: BLE001
        print(f"本地验证失败（{e}），以训练日志为准")

    report = {
        "task": "YOLOv8n 检测微调（MPS/CPU）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": os.path.abspath(args.dataset),
        "dataset_identity": _dataset_identity(args.dataset),
        "device": device,
        "epochs": args.epochs,
        "epochs_requested": args.epochs,
        "epochs_ran": epochs_ran,
        "best_epoch": best_epoch,
        "best_fitness": round(best_fitness, 4) if best_fitness is not None else None,
        "early_stopped": early_stopped,
        "patience": args.patience,
        "lr0": args.lr0,
        "lr0_applies": lr0_applies,
        "optimizer": args.optimizer,
        "optimizer_effective": opt_eff,
        "lr0_effective": lr_eff,
        "warmup_epochs": args.warmup_epochs,
        "imgsz": args.imgsz,
        "batch": args.batch,
        "freeze": args.freeze,
        "seed": args.seed,
        "classes": len(names),
        "classes_mode": args.classes_mode,
        "head_reset": head_reset,
        "train_images": n_train,
        "val_images": n_val,
        "metric_source": f"ultralytics val（imgsz={args.imgsz}，val 来源={val_source}）",
        "val_source": val_source,
        "weights": os.path.relpath(best, os.path.dirname(args.out)) if os.path.exists(best) else "未找到",
        "metrics": metrics,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    # 训练身份：记录本次训练 / 选模实际用到的图（评测端据此做训练/测试泄漏检查）
    try:
        tr_files = sorted(im["file_name"] for im in json.load(open(train_ann, encoding="utf-8")).get("images", []))
        va_files = sorted(im["file_name"] for im in json.load(open(val_ann, encoding="utf-8")).get("images", []))
        ids_doc = {"train_files": tr_files, "val_files": va_files, "dataset": os.path.abspath(args.dataset)}
        write_json_atomic(os.path.join(args.out, "train_ids.json"), ids_doc)
        import hashlib

        report["train_ids"] = {"file": "train_ids.json", "train": len(tr_files), "val": len(va_files),
                               "sha1": hashlib.sha1("\n".join(tr_files + ["--"] + va_files).encode()).hexdigest()[:16]}
    except (OSError, ValueError) as e:
        report["train_ids"] = {"error": str(e)}
        print(f"⚠ 未能记录训练图清单（{e}）：评测端将无法做泄漏检查")
    write_json_atomic(os.path.join(args.out, "train_report.json"), report)
    print(f"训练完成（{report['elapsedMs']}ms），权重：{report['weights']}")
    print(f"报告：{os.path.join(args.out, 'train_report.json')}")


if __name__ == "__main__":
    main()
