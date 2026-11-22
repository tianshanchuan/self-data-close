#!/usr/bin/env python3
"""COCO 评测共享库：预测缓存、pycocotools 评测、bootstrap 置信区间、切片定义。

约定：
- 预测缓存 JSON：{"meta": {...}, "results": [{image_id, category_id, bbox, score}, ...]}
- 只要 dataset/weights/imgsz/conf/iou 不变，重跑评测直接复用缓存（bootstrap/切片共用同一份预测）。
"""
import hashlib
import json
import os

import numpy as np


def ds_key(coco_gt, img_dir):
    ids = sorted(int(i) for i in coco_gt.getImgIds())
    h = hashlib.sha1((",".join(map(str, ids)) + img_dir).encode()).hexdigest()[:16]
    return h


def preds_cache_path(out_dir, label):
    return os.path.join(out_dir, f"preds_{label}.json")


def load_preds_cache(path, meta_key=None):
    """meta_key=None 表示只读缓存、不校验指纹（切片评测/门禁用）。"""
    if not os.path.isfile(path):
        return None
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if meta_key is not None and d.get("meta_key") != meta_key:
        return None
    return d.get("results") or []


def save_preds_cache(path, meta_key, results):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    json.dump({"meta_key": meta_key, "results": results}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, path)


def predict_model(model, coco_gt, img_dir, name2id, imgsz, conf, iou, device, label):
    """逐图推理，返回 pycocotools 结果列表（缓存友好）。"""
    preds = []
    skipped = 0
    for im_id in sorted(coco_gt.getImgIds()):
        im = coco_gt.loadImgs(im_id)[0]
        path = os.path.join(img_dir, im["file_name"])
        if not os.path.exists(path):
            continue
        res = model.predict(path, conf=conf, iou=iou, imgsz=imgsz, verbose=False, device=device)
        if not res or res[0].boxes is None:
            continue
        names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names or []))
        for b in res[0].boxes:
            x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
            cat_id = name2id.get(names.get(int(b.cls[0].item())))
            if cat_id is None:
                skipped += 1
                continue
            preds.append({
                "image_id": int(im_id),
                "category_id": int(cat_id),
                "bbox": [x1, y1, x2 - x1, y2 - y1],
                "score": float(b.conf[0].item()),
            })
    return preds, skipped


def eval_result(coco_gt, preds):
    """一次 COCOeval；返回 mAP50 / mAP50-95 / per-class AP50（numpy 数组）。"""
    if not preds:
        return {"mAP50": 0.0, "mAP50-95": 0.0, "per_class": {}, "precision": None, "params": None, "error": "no predictions"}
    from pycocotools.cocoeval import COCOeval

    ev = COCOeval(coco_gt, coco_gt.loadRes(preds), "bbox")
    ev.evaluate()
    ev.accumulate()
    ev.summarize()
    prec = ev.eval["precision"]  # [T, R, K, A, M]
    per_class = {}
    for k, cid in enumerate(ev.params.catIds):
        p = prec[0, :, k, 0, 2]
        p = p[p > -1]
        per_class[int(cid)] = float(np.mean(p)) if p.size else None
    stats = [float(x) for x in ev.stats]
    return {
        "mAP50": round(float(stats[1]), 4),
        "mAP50-95": round(float(stats[0]), 4),
        "AP_small": round(float(stats[3]), 4),
        "AP_medium": round(float(stats[4]), 4),
        "AP_large": round(float(stats[5]), 4),
        "per_class": per_class,
        "stats": stats,
    }


def _copy_coco(coco_gt):
    """复制一份 COCO 实例，用于 bootstrap 重抽样（不修改原对象）。"""
    from pycocotools.coco import COCO

    clone = COCO()
    clone.dataset = json.loads(json.dumps(coco_gt.dataset))
    clone.createIndex()
    return clone


def bootstrap_ci(coco_gt, preds_ft, preds_pt, n_boot=300, seed=42, sub_ids=None):
    """按图像做配对 bootstrap：每轮重抽样测试图，重算两模型 mAP50 与 Δ，给出 95% CI。

    做法：每轮给被抽中的图分配新的 image_id（重复抽中则复制），标注/预测同步重编号，
    再分别构造 COCO 做 COCOeval。数据量小（几百图）时总耗时可控。
    """
    import random

    from pycocotools.cocoeval import COCOeval

    t0 = os.times()
    rng = random.Random(seed)
    img_ids = sorted(int(i) for i in (sub_ids if sub_ids is not None else coco_gt.getImgIds()))
    n = len(img_ids)
    if n == 0 or not preds_ft or not preds_pt:
        return None
    anns_by_img = {i: list(coco_gt.getAnnIds(imgIds=[i], iscrowd=None)) for i in img_ids}
    img_rec = {i: coco_gt.loadImgs(i)[0] for i in img_ids}
    cats = {c["id"]: c for c in coco_gt.loadCats(coco_gt.getCatIds())}
    ann_rec = {a["id"]: a for a in coco_gt.dataset["annotations"]}
    preds_ft_by = {}
    for p in preds_ft:
        preds_ft_by.setdefault(p["image_id"], []).append(p)
    preds_pt_by = {}
    for p in preds_pt:
        preds_pt_by.setdefault(p["image_id"], []).append(p)

    def build_coco(ids):
        ds = {"info": {}, "licenses": [], "images": [], "annotations": [], "categories": list(cats.values())}
        nid = 0
        for i in ids:
            nid += 1
            im = dict(img_rec[i])
            im["id"] = nid
            ds["images"].append(im)
            for aid in anns_by_img[i]:
                a = dict(ann_rec[aid])
                a["image_id"] = nid
                ds["annotations"].append(a)
        from pycocotools.coco import COCO

        c = COCO()
        c.dataset = ds
        c.createIndex()
        return c

    def remap_preds(by, ids):
        out = []
        nid = 0
        for i in ids:
            nid += 1
            for p in by.get(i, []):
                out.append({"image_id": nid, "category_id": p["category_id"], "bbox": p["bbox"], "score": p["score"]})
        return out

    ft_samples, pt_samples, d_samples = [], [], []
    for _ in range(n_boot):
        ids = [rng.choice(img_ids) for _ in range(n)]
        cgt = build_coco(ids)
        p_ft = remap_preds(preds_ft_by, ids)
        p_pt = remap_preds(preds_pt_by, ids)
        try:
            ev_ft = COCOeval(cgt, cgt.loadRes(p_ft), "bbox")
            ev_ft.evaluate()
            ev_ft.accumulate()
            ev_ft.summarize()
            ft_v = float(ev_ft.stats[1])
            ev_pt = COCOeval(cgt, cgt.loadRes(p_pt), "bbox")
            ev_pt.evaluate()
            ev_pt.accumulate()
            ev_pt.summarize()
            pt_v = float(ev_pt.stats[1])
        except Exception as e:  # noqa: BLE001
            if os.environ.get("SDC_BOOT_DEBUG"):
                import traceback
                traceback.print_exc()
            continue
        ft_samples.append(ft_v)
        pt_samples.append(pt_v)
        d_samples.append(ft_v - pt_v)

    def ci(samples):
        if len(samples) < max(10, n_boot * 0.5):
            return None
        arr = np.asarray(samples)
        lo, hi = np.percentile(arr, [2.5, 97.5])
        return [round(float(lo), 4), round(float(hi), 4)]

    out = {
        "mAP50": {"ft": ci(ft_samples), "pt": ci(pt_samples), "delta": ci(d_samples)},
        "n_boot": len(d_samples),
        "seed": seed,
    }
    elapsed = round((os.times().user + os.times().system) - (t0.user + t0.system), 2)
    out["cpuSeconds"] = elapsed
    return out


# ── 切片定义（全部从 COCO 标注/图像直接计算）──────────────────────────
def hsv_mean_v(path):
    """图像 V 通道均值（HSV），用于低光照切片。"""
    from PIL import Image

    im = Image.open(path).convert("HSV")
    import numpy as np

    return float(np.asarray(im)[:, :, 2].mean())


class SliceRules:
    SMALL = 32 * 32
    MEDIUM = 96 * 96

    @staticmethod
    def class_groups(coco_gt):
        cats = {c["id"]: c["name"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
        groups = {"kitchen": [], "traffic": []}
        kitchen_names = {"knife", "fork", "spoon", "bowl", "wine glass", "cup", "bottle"}
        traffic_names = {"car", "bus", "truck", "traffic light", "motorcycle", "bicycle"}
        for cid, name in cats.items():
            if name in kitchen_names:
                groups["kitchen"].append(cid)
            if name in traffic_names:
                groups["traffic"].append(cid)
        return groups


def compute_slices(coco_gt, img_dir, slices):
    """返回 {slice: {"img_ids": {...}, "n_gt": N, "rule": str}} 以及逐图坏例候选信息。
    slices 可传 "small"/"medium"/"large"/"crowded"/"low_light"/"kitchen"/"traffic"/"all" 子集。"""
    out = {}
    img_ids = [int(i) for i in coco_gt.getImgIds()]
    if "all" in slices:
        out["all"] = {"img_ids": set(img_ids), "rule": "全部测试图"}

    anns_by_img = {}
    for a in coco_gt.dataset["annotations"]:
        if a.get("iscrowd"):
            continue
        anns_by_img.setdefault(a["image_id"], []).append(a)

    # 面积切片：直接看每张图里该面积段的 GT 框
    for name, lo, hi in [("small", 0, SliceRules.SMALL), ("medium", SliceRules.SMALL, SliceRules.MEDIUM), ("large", SliceRules.MEDIUM, 1e12)]:
        ids = set()
        for i in img_ids:
            for a in anns_by_img.get(i, []):
                area = a["bbox"][2] * a["bbox"][3]
                if lo <= area < hi:
                    ids.add(i)
                    break
        out[name] = {"img_ids": ids, "rule": f"含面积 [{lo},{hi}) 的 GT 框"}

    if "crowded" in slices:
        crowded = {i for i in img_ids if len(anns_by_img.get(i, [])) >= 15}
        out["crowded"] = {"img_ids": crowded, "rule": "每图 GT 框 ≥15"}

    if "low_light" in slices:
        low = set()
        for i in img_ids:
            im = coco_gt.loadImgs(i)[0]
            p = os.path.join(img_dir, im["file_name"])
            if os.path.isfile(p):
                try:
                    if hsv_mean_v(p) < 70:
                        low.add(i)
                except Exception:
                    pass
        out["low_light"] = {"img_ids": low, "rule": "图像 HSV V 通道均值 <70"}

    if "groups" in slices or "kitchen" in slices or "traffic" in slices:
        groups = SliceRules.class_groups(coco_gt)
        cats = {c["id"]: c["name"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
        for gname, cat_ids in groups.items():
            ids = set()
            for i in img_ids:
                for a in anns_by_img.get(i, []):
                    if a["category_id"] in cat_ids:
                        ids.add(i)
                        break
            out[gname] = {"img_ids": ids, "rule": f"类别组 {gname}：" + ",".join(cats[c] for c in cat_ids)}

    # 统计每切片 GT 数
    for name, s in out.items():
        n_gt = sum(len(anns_by_img.get(i, [])) for i in s["img_ids"])
        s["n_img"] = len(s["img_ids"])
        s["n_gt"] = n_gt
    return out


def eval_slice(coco_gt, preds, img_ids):
    """在切片子集上跑 COCOeval；img_ids 为原始 id 集合。"""
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval

    subset = sorted(int(i) for i in img_ids)
    if not subset:
        return None
    imgs = {i: coco_gt.loadImgs(i)[0] for i in subset}
    cats = list(coco_gt.loadCats(coco_gt.getCatIds()))
    anns = [a for a in coco_gt.dataset["annotations"] if a["image_id"] in imgs and not a.get("iscrowd")]
    ds = {"info": {}, "licenses": [], "images": list(imgs.values()), "annotations": anns, "categories": cats}
    c = COCO()
    c.dataset = ds
    c.createIndex()
    sub_preds = [p for p in preds if p["image_id"] in imgs]
    if not sub_preds:
        return {"mAP50": 0.0, "mAP50-95": 0.0, "n_pred": 0, "n_gt": len(anns)}
    ev = COCOeval(c, c.loadRes(sub_preds), "bbox")
    ev.evaluate()
    ev.accumulate()
    ev.summarize()
    return {
        "mAP50": round(float(ev.stats[1]), 4),
        "mAP50-95": round(float(ev.stats[0]), 4),
        "AP_small": round(float(ev.stats[3]), 4),
        "AP_medium": round(float(ev.stats[4]), 4),
        "AP_large": round(float(ev.stats[5]), 4),
        "n_pred": len(sub_preds),
        "n_gt": len(anns),
    }
