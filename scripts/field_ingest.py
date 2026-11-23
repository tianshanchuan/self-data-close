#!/usr/bin/env python3
"""真实回流数据接入：把现场回传的「无标注」图片接入闭环。

输入：收件箱目录（现场/车端回传的图片，直接拷进去即可）+ 当前数据集（用于跨集去重）+ 当前模型权重（用于不确定性排序）。
步骤：
1. 扫描收件箱图片，按内容 sha1 去掉完全相同的文件，损坏图片单独列出；
2. dHash（汉明距离 ≤ threshold）去掉收件箱内部近似重复、以及与当前数据集已有图片的近似重复；
3. 用当前模型推理，按不确定性排序（无检测 / 最大置信度低 / 预测框多 = 更值得标注）；
4. 输出 field_pool.jsonl（无真值，source=field）+ images/ + field_report.json。
与 mine.hard 的区别：这里的候选图没有真值，排序只用模型输出，不会因为「偷看真值」而高估定向收益。
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic, write_jsonl_atomic  # noqa: E402

EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def dhash(path, size=9):
    import numpy as np
    from PIL import Image

    img = Image.open(path).convert("L").resize((size, size - 1), Image.LANCZOS)
    a = np.asarray(img, dtype=np.int16)
    return (a[:, 1:] > a[:, :-1]).flatten()


def list_images(d):
    out = []
    for root, _, files in os.walk(d):
        for f in sorted(files):
            if f.lower().endswith(EXT) and not f.startswith("."):
                out.append(os.path.join(root, f))
    return out


def main():
    import numpy as np

    ap = argparse.ArgumentParser()
    ap.add_argument("--inbox", required=True, help="回流收件箱目录（无标注图片）")
    ap.add_argument("--dataset", default="", help="当前数据集目录（images/ 用于跨集去重）")
    ap.add_argument("--weights", default="", help="当前模型权重（不确定性排序；为空用预训练 yolov8n.pt）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--threshold", type=int, default=5)
    ap.add_argument("--max-images", type=int, default=2000)
    ap.add_argument("--imgsz", type=int, default=640)
    args = ap.parse_args()

    t0 = time.time()
    os.makedirs(args.inbox, exist_ok=True)
    files = list_images(args.inbox)
    if not files:
        raise SystemExit(f"收件箱是空的：{args.inbox}\n把现场回传的图片（jpg/png）拷进这个目录后再运行。")
    print(f"收件箱 {args.inbox}：{len(files)} 张图片")

    seen_sha, exact_dup, bad, cand = {}, 0, [], []
    for p in files:
        try:
            sha = hashlib.sha1(open(p, "rb").read()).hexdigest()
        except OSError as e:
            bad.append({"file": os.path.relpath(p, args.inbox), "error": str(e)[:120]})
            continue
        if sha in seen_sha:
            exact_dup += 1
            continue
        seen_sha[sha] = p
        try:
            h = dhash(p)
        except Exception as e:  # noqa: BLE001
            bad.append({"file": os.path.relpath(p, args.inbox), "error": str(e)[:120]})
            continue
        cand.append({"path": p, "sha1": sha, "h": h})
    print(f"完全重复 {exact_dup} 张，损坏 {len(bad)} 张，候选 {len(cand)} 张")

    base_h = []
    if args.dataset and os.path.isdir(os.path.join(args.dataset, "images")):
        for p in list_images(os.path.join(args.dataset, "images")):
            try:
                base_h.append(dhash(p))
            except Exception:  # noqa: BLE001
                pass
    B = np.array(base_h, dtype=bool) if base_h else np.zeros((0, 64), dtype=bool)
    kept, near_inbox, near_base = [], 0, 0
    K = []
    for c in cand:
        if len(B) and int(np.min(np.count_nonzero(B != c["h"], axis=1))) <= args.threshold:
            near_base += 1
            continue
        if K and int(np.min(np.count_nonzero(np.array(K) != c["h"], axis=1))) <= args.threshold:
            near_inbox += 1
            continue
        K.append(c["h"])
        kept.append(c)
        if len(kept) >= args.max_images:
            break
    print(f"近似重复：收件箱内部 {near_inbox} 张，与当前数据集 {near_base} 张；保留 {len(kept)} 张")
    if not kept:
        raise SystemExit("去重后没有可用的新图片（全部与已有数据重复）")

    out_img = os.path.join(args.out_dir, "images")
    if os.path.isdir(out_img):
        shutil.rmtree(out_img)
    os.makedirs(out_img, exist_ok=True)
    rows = []
    for c in kept:
        ext = os.path.splitext(c["path"])[1].lower()
        name = f"field_{c['sha1'][:16]}{ext}"
        shutil.copyfile(c["path"], os.path.join(out_img, name))
        rows.append({"file_name": name, "sha1": c["sha1"], "source": "field",
                     "origin": os.path.relpath(c["path"], args.inbox), "has_gt": False})

    model_name = args.weights if args.weights and os.path.isfile(args.weights) else "yolov8n.pt"
    try:
        from ultralytics import YOLO

        model = YOLO(model_name)
        paths = [os.path.join(out_img, r["file_name"]) for r in rows]
        for i in range(0, len(paths), 16):
            for r, res in zip(rows[i:i + 16], model(paths[i:i + 16], imgsz=args.imgsz, conf=0.05, verbose=False)):
                confs = [float(x) for x in res.boxes.conf.tolist()] if res.boxes is not None else []
                hi = [c for c in confs if c >= 0.25]
                mx = max(confs) if confs else 0.0
                amb = sum(1 for c in confs if 0.2 <= c <= 0.5)
                r.update({"n_pred": len(hi), "max_conf": round(mx, 4), "ambiguous": amb,
                          "uncertainty": round((1 - mx) * 0.6 + min(amb, 10) / 10 * 0.4, 4)})
        scorer = os.path.basename(model_name)
    except Exception as e:  # noqa: BLE001
        print(f"⚠ 不确定性推理失败（{e}），按收件顺序排序")
        scorer = None
        for r in rows:
            r.update({"n_pred": None, "max_conf": None, "ambiguous": None, "uncertainty": None})
    rows.sort(key=lambda r: -(r["uncertainty"] if r["uncertainty"] is not None else 0))
    for k, r in enumerate(rows):
        r["rank"] = k + 1

    os.makedirs(args.out_dir, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out_dir, "field_pool.jsonl"), rows)
    unc = [r["uncertainty"] for r in rows if r["uncertainty"] is not None]
    rep = {
        "task": "真实回流数据接入",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "inbox": os.path.abspath(args.inbox),
        "received": len(files), "exact_duplicates": exact_dup, "unreadable": bad,
        "near_dup_inbox": near_inbox, "near_dup_dataset": near_base, "kept": len(rows),
        "dataset": os.path.abspath(args.dataset) if args.dataset else "",
        "scorer": scorer, "weights": os.path.abspath(args.weights) if args.weights else "",
        "uncertainty_mean": round(sum(unc) / len(unc), 4) if unc else None,
        "no_detection": sum(1 for r in rows if r.get("n_pred") == 0),
        "has_gt": False,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    write_json_atomic(os.path.join(args.out_dir, "field_report.json"), rep)
    print(f"回流池 {len(rows)} 张（无真值），不确定性均值 {rep['uncertainty_mean']}，无检测 {rep['no_detection']} 张 → {args.out_dir}")


if __name__ == "__main__":
    main()
