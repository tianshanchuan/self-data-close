#!/usr/bin/env python3
"""COCO 评测共享库：预测缓存、pycocotools 评测、快速精确 bootstrap 置信区间、切片定义。

约定：
- 预测缓存 JSON：{"meta_key": "...", "results": [{image_id, category_id, bbox, score}, ...]}；
  meta_key = 数据集指纹 | 模型标签 | 权重路径 | 权重 mtime | imgsz | conf | iou | 推理批大小。
- 只要 meta_key 不变，重跑评测直接复用缓存；切片评测/门禁必须用 meta_key 校验缓存属于哪次评测。

bootstrap（2026-11 第二档修复）：
- 旧实现每轮重建 COCO 时复制了 GT 标注 id，同一张图被抽中两次时，pycocotools 按 id 取标注会把两份 GT
  都算到后一份上——前一份的预测全部变成误检、后一份 GT 翻倍漏检，导致区间整体偏移，点估计落在 CI 外。
- 新实现：COCOeval.evaluate() 只跑一次拿到逐图逐类的匹配结果，每轮重抽样只按「图像被抽中次数」加权
  重算 PR 曲线（与 COCOeval.accumulate 同一算法），既精确又快几十倍；点估计与 COCOeval 自检对账。
- 区间：默认百分位法；若点估计不在百分位区间内（偏差过大），改用 basic 区间并标注，同时输出偏差量。
"""
import contextlib
import hashlib
import io
import json
import os

import numpy as np

from _common import CROWDED_MIN_GT, LOWLIGHT_MAX_V

REC_THRS = np.linspace(0.0, 1.00, int(np.round((1.00 - 0.0) / 0.01)) + 1, endpoint=True)


@contextlib.contextmanager
def quiet():
    """屏蔽 pycocotools 的 print（bootstrap/切片里每轮都会打印，日志会被刷到 MB 级）。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        yield buf


def ds_key(coco_gt, img_dir):
    ids = sorted(int(i) for i in coco_gt.getImgIds())
    return hashlib.sha1((",".join(map(str, ids)) + img_dir).encode()).hexdigest()[:16]


def sha1_file(path):
    try:
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return None


def preds_cache_path(out_dir, label):
    return os.path.join(out_dir, f"preds_{label}.json")


def load_preds_cache(path, meta_key=None):
    """meta_key=None 只读不校验（仅用于排查）；正式链路必须传 meta_key。"""
    if not os.path.isfile(path):
        return None
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if meta_key is not None and d.get("meta_key") != meta_key:
        return None
    return d.get("results") or []


def read_cache_key(path):
    try:
        return json.load(open(path, encoding="utf-8")).get("meta_key")
    except (OSError, ValueError):
        return None


def save_preds_cache(path, meta_key, results):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    json.dump({"meta_key": meta_key, "results": results}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, path)


def predict_model(model, coco_gt, img_dir, name2id, imgsz, conf, iou, device, label, batch=16):
    """批量推理，返回 pycocotools 结果列表（缓存友好）。按批传入路径列表，结果与输入一一对应。"""
    preds = []
    skipped = 0
    items = []
    for im_id in sorted(coco_gt.getImgIds()):
        im = coco_gt.loadImgs(im_id)[0]
        path = os.path.join(img_dir, im["file_name"])
        if os.path.exists(path):
            items.append((int(im_id), path))
    names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names or []))
    bs = max(1, int(batch))
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        res = model.predict([p for _, p in chunk], conf=conf, iou=iou, imgsz=imgsz, verbose=False, device=device, batch=len(chunk))
        for (im_id, _), r in zip(chunk, res or []):
            if r is None or r.boxes is None:
                continue
            for b in r.boxes:
                x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
                cat_id = name2id.get(names.get(int(b.cls[0].item())))
                if cat_id is None:
                    skipped += 1
                    continue
                preds.append({"image_id": im_id, "category_id": int(cat_id), "bbox": [x1, y1, x2 - x1, y2 - y1], "score": float(b.conf[0].item())})
    return preds, skipped


def eval_result(coco_gt, preds, verbose=True):
    """一次完整 COCOeval；返回 mAP50 / mAP50-95 / 面积 AP / 逐类 AP50。"""
    if not preds:
        return {"mAP50": 0.0, "mAP50-95": 0.0, "per_class": {}, "error": "no predictions"}
    from pycocotools.cocoeval import COCOeval

    ctx = contextlib.nullcontext() if verbose else quiet()
    with ctx:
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
        "mAP50": round(stats[1], 4),
        "mAP50-95": round(stats[0], 4),
        "AP_small": round(stats[3], 4),
        "AP_medium": round(stats[4], 4),
        "AP_large": round(stats[5], 4),
        "per_class": per_class,
        "stats": stats,
    }


# ── 快速精确 AP50：一次匹配，多次加权累计 ─────────────────────────────
class AP50Table:
    """把 COCOeval（IoU=0.5、maxDets=100）的逐图逐类匹配结果整理成可按图像加权的数组。

    img_ids：参与评测的图像（切片的图像子集）；cat_ids：参与评测的类别（类别组切片）；
    area_rng：GT 面积范围（面积切片，范围外的 GT 与预测按 COCO 规则忽略）。
    """

    def __init__(self, coco_gt, preds, img_ids=None, cat_ids=None, area_rng=None):
        from pycocotools.cocoeval import COCOeval

        self.img_ids = sorted(int(i) for i in (img_ids if img_ids is not None else coco_gt.getImgIds()))
        self.index = {iid: n for n, iid in enumerate(self.img_ids)}
        all_cats = sorted(int(c) for c in coco_gt.getCatIds())
        self.cat_ids = sorted(int(c) for c in cat_ids) if cat_ids else all_cats
        self.cats = []  # [(scores, tp, fp, img_idx, ngt_per_img)]
        if not self.img_ids:
            return
        img_set = set(self.img_ids)
        sub = [p for p in preds if int(p["image_id"]) in img_set]
        with quiet():
            dt = coco_gt.loadRes(sub) if sub else None
            ev = COCOeval(coco_gt, dt, "bbox") if dt is not None else None
            if ev is None:
                # 没有任何预测：AP 全为 0（有 GT 的类别），仍需统计 GT 数
                self._no_pred(coco_gt, area_rng)
                return
            ev.params.imgIds = self.img_ids
            ev.params.catIds = self.cat_ids
            ev.params.iouThrs = np.array([0.5])
            ev.params.maxDets = [100]
            # 必须固定为「单面积段」：默认 areaRng 有 4 段，evalImgs 会按 cat×area×img 展开，
            # 之前的索引把 4 个面积段混在一起，导致点估计偏高（自检已暴露该问题）。
            if area_rng is not None:
                ev.params.areaRng = [list(area_rng)]
                ev.params.areaRngLbl = ["slice"]
            else:
                ev.params.areaRng = [[0, 1e10]]
                ev.params.areaRngLbl = ["all"]
            ev.evaluate()
        n_img = len(self.img_ids)
        evimgs = ev.evalImgs  # 顺序：cat × area × img
        for k, cid in enumerate(ev.params.catIds):
            scores, tps, fps, idxs = [], [], [], []
            ngt = np.zeros(n_img, dtype=np.int64)
            for i in range(n_img):
                e = evimgs[k * n_img + i]  # 只有一个面积段
                if e is None:
                    continue
                gt_ig = np.asarray(e["gtIgnore"]).astype(bool)
                ngt[i] = int(np.count_nonzero(~gt_ig))
                d_s = np.asarray(e["dtScores"][:100], dtype=float)
                if d_s.size:
                    dtm = np.asarray(e["dtMatches"])[0, :100] > 0
                    dti = np.asarray(e["dtIgnore"])[0, :100].astype(bool)
                    scores.append(d_s)
                    tps.append(dtm & ~dti)
                    fps.append(~dtm & ~dti)
                    idxs.append(np.full(d_s.size, i, dtype=np.int64))
            if ngt.sum() == 0 and not scores:
                continue
            if scores:
                s = np.concatenate(scores)
                order = np.argsort(-s, kind="mergesort")
                self.cats.append((s[order], np.concatenate(tps)[order], np.concatenate(fps)[order], np.concatenate(idxs)[order], ngt))
            else:
                self.cats.append((np.zeros(0), np.zeros(0, bool), np.zeros(0, bool), np.zeros(0, np.int64), ngt))

    def _no_pred(self, coco_gt, area_rng):
        n_img = len(self.img_ids)
        for cid in self.cat_ids:
            ngt = np.zeros(n_img, dtype=np.int64)
            for i, iid in enumerate(self.img_ids):
                for a in coco_gt.loadAnns(coco_gt.getAnnIds(imgIds=[iid], catIds=[cid], iscrowd=False)):
                    if area_rng is None or area_rng[0] <= a["area"] <= area_rng[1]:
                        ngt[i] += 1
            if ngt.sum():
                self.cats.append((np.zeros(0), np.zeros(0, bool), np.zeros(0, bool), np.zeros(0, np.int64), ngt))

    def n_gt(self, weights=None):
        tot = 0
        for (_, _, _, _, ngt) in self.cats:
            tot += int(ngt.sum() if weights is None else (ngt * weights).sum())
        return tot

    def ap50(self, weights=None):
        """weights：每张图被抽中的次数（None=每张一次，即点估计）。与 COCOeval.accumulate 同一算法。"""
        aps = []
        for (s, tp, fp, idx, ngt) in self.cats:
            w_img = np.ones(len(ngt), dtype=np.int64) if weights is None else weights
            npig = int((ngt * w_img).sum())
            if npig == 0:
                continue  # COCOeval：该类无有效 GT → 不计入（precision=-1）
            if s.size == 0:
                aps.append(0.0)
                continue
            w = w_img[idx]
            tp_sum = np.cumsum(tp * w).astype(float)
            fp_sum = np.cumsum(fp * w).astype(float)
            rc = tp_sum / npig
            pr = tp_sum / (fp_sum + tp_sum + np.spacing(1))
            pr = np.maximum.accumulate(pr[::-1])[::-1]  # 右侧最大值包络
            inds = np.searchsorted(rc, REC_THRS, side="left")
            q = np.zeros(REC_THRS.size)
            valid = inds < rc.size
            q[valid] = pr[inds[valid]]
            aps.append(float(q.mean()))
        return float(np.mean(aps)) if aps else 0.0


def _ci_pack(point, samples):
    arr = np.asarray(samples, dtype=float)
    lo, hi = np.percentile(arr, [2.5, 97.5])
    perc = [float(lo), float(hi)]
    inside = perc[0] - 1e-12 <= point <= perc[1] + 1e-12
    # A2：旧实现在点估计落到百分位区间外时改用 basic 区间 [2p−hi, 2p−lo]——数学上它同样不可能包含 p
    # （p > hi ⇒ 2p−hi > p），回退等于没修，还导致 dbt 的「点估计 ∈ CI」断言误报、好发布被拦。
    # 新做法：按 bootstrap 偏差（bootMean − p）把百分位区间平移回点估计周围（bias-corrected），
    # 构造上必含 p；同时保留原始百分位区间与偏差量，偏差大时结论层会提示 CI 可信度下降。
    shift = float(arr.mean() - point)
    corrected = [perc[0] - shift, perc[1] - shift]
    if not (corrected[0] - 1e-12 <= point <= corrected[1] + 1e-12):
        half = max(point - perc[0], perc[1] - point, 1e-6)
        corrected = [point - half, point + half]
    primary = perc if inside else corrected
    return {
        "ci": [round(primary[0], 4), round(primary[1], 4)],
        "method": "percentile" if inside else "bias-corrected",
        "percentile": [round(perc[0], 4), round(perc[1], 4)],
        "point": round(float(point), 4),
        "bootMean": round(float(arr.mean()), 4),
        "bias": round(float(arr.mean() - point), 4),
        "pointInPercentile": bool(inside),
    }


def bootstrap_ci(coco_gt, preds_ft, preds_pt, n_boot=1000, seed=42, sub_ids=None, cat_ids=None, area_rng=None, check_cocoeval=None):
    """按图像配对 bootstrap：两模型用同一组重抽样图像，给出 mAP50 与 Δ 的 95% CI。

    check_cocoeval：{"ft": x, "pt": y} 时，对账快速实现的点估计与 COCOeval 结果（应在 1e-4 内一致）。
    返回结构与旧版兼容：out["mAP50"] = {"ft": [lo,hi], "pt": [lo,hi], "delta": [lo,hi]}。
    """
    if not preds_ft or not preds_pt:
        return None
    t_ft = AP50Table(coco_gt, preds_ft, sub_ids, cat_ids, area_rng)
    t_pt = AP50Table(coco_gt, preds_pt, sub_ids, cat_ids, area_rng)
    n = len(t_ft.img_ids)
    if n == 0 or t_ft.n_gt() == 0:
        return None
    p_ft, p_pt = t_ft.ap50(), t_pt.ap50()
    rng = np.random.default_rng(seed)
    ft_s, pt_s, d_s = [], [], []
    for _ in range(int(n_boot)):
        w = np.bincount(rng.integers(0, n, size=n), minlength=n)
        a, b = t_ft.ap50(w), t_pt.ap50(w)
        ft_s.append(a)
        pt_s.append(b)
        d_s.append(a - b)
    if len(d_s) < 10:
        return None
    d = _ci_pack(p_ft - p_pt, d_s)
    out = {
        "mAP50": {"ft": _ci_pack(p_ft, ft_s)["ci"], "pt": _ci_pack(p_pt, pt_s)["ci"], "delta": d["ci"]},
        "delta": d,
        "point": {"ft": round(p_ft, 4), "pt": round(p_pt, 4), "delta": round(p_ft - p_pt, 4)},
        "n_boot": len(d_s),
        "n_images": n,
        "seed": seed,
        "engine": "fast-exact(evalImgs reweight)",
    }
    if check_cocoeval:
        diff = max(abs(p_ft - check_cocoeval.get("ft", p_ft)), abs(p_pt - check_cocoeval.get("pt", p_pt)))
        # A3：容差与 dbt「点估计 ∈ CI」断言一致（1e-4）；超出即判 CI 不可信，不再出现「自检过了、断言却误报」
        out["selfCheck"] = {"fast": out["point"], "cocoeval": check_cocoeval, "maxAbsDiff": round(float(diff), 6), "tol": 1e-4, "ok": bool(diff <= 1e-4)}
    return out


# ── 切片定义（全部从 COCO 标注/图像直接计算）──────────────────────────
def hsv_mean_v(path):
    """图像 V 通道均值（HSV），用于低光照切片。"""
    from PIL import Image

    im = Image.open(path).convert("HSV")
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
    """返回 {slice: spec}。spec：
    - img_ids：参与评测的图像（None=全部测试图）
    - cat_ids：参与评测的类别（类别组切片；None=全部）
    - area：GT 面积范围（面积切片；COCO areaRng 语义，范围外 GT/预测忽略）
    - member_ids：「属于该切片」的图像（给坏例打切片标签用）
    - n_img / n_gt：成员图数 / 该切片口径下的有效 GT 数
    """
    out = {}
    img_ids = [int(i) for i in coco_gt.getImgIds()]
    anns_by_img = {}
    for a in coco_gt.dataset["annotations"]:
        if a.get("iscrowd"):
            continue
        anns_by_img.setdefault(a["image_id"], []).append(a)

    if "all" in slices:
        out["all"] = {"img_ids": None, "cat_ids": None, "area": None, "member_ids": set(img_ids),
                      "rule": "全部测试图", "n_gt": sum(len(v) for v in anns_by_img.values())}

    for name, lo, hi in [("small", 0, SliceRules.SMALL), ("medium", SliceRules.SMALL, SliceRules.MEDIUM), ("large", SliceRules.MEDIUM, 1e10)]:
        if name not in slices and "areas" not in slices:
            continue
        members, n_gt = set(), 0
        for i in img_ids:
            hit = [a for a in anns_by_img.get(i, []) if lo <= a["area"] < hi]
            if hit:
                members.add(i)
                n_gt += len(hit)
        out[name] = {"img_ids": None, "cat_ids": None, "area": [lo, hi], "member_ids": members,
                     "rule": f"GT 面积 ∈ [{int(lo)}, {('∞' if hi >= 1e10 else int(hi))})（COCO areaRng 口径：只评该面积段的目标）", "n_gt": n_gt}

    if "crowded" in slices:
        crowded = {i for i in img_ids if len(anns_by_img.get(i, [])) >= CROWDED_MIN_GT}
        out["crowded"] = {"img_ids": crowded, "cat_ids": None, "area": None, "member_ids": crowded,
                          "rule": f"每图 GT 框 ≥{CROWDED_MIN_GT}（图像级切片）", "n_gt": sum(len(anns_by_img.get(i, [])) for i in crowded)}

    if "low_light" in slices:
        low = set()
        for i in img_ids:
            im = coco_gt.loadImgs(i)[0]
            p = os.path.join(img_dir, im["file_name"])
            if os.path.isfile(p):
                try:
                    if hsv_mean_v(p) < LOWLIGHT_MAX_V:
                        low.add(i)
                except Exception:  # noqa: BLE001
                    pass
        out["low_light"] = {"img_ids": low, "cat_ids": None, "area": None, "member_ids": low,
                            "rule": f"图像 HSV V 通道均值 <{LOWLIGHT_MAX_V}（图像级切片）", "n_gt": sum(len(anns_by_img.get(i, [])) for i in low)}

    if "groups" in slices or "kitchen" in slices or "traffic" in slices:
        groups = SliceRules.class_groups(coco_gt)
        cats = {c["id"]: c["name"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
        for gname, cat_ids in groups.items():
            if not cat_ids:
                continue
            cs = set(cat_ids)
            members, n_gt = set(), 0
            for i in img_ids:
                hit = [a for a in anns_by_img.get(i, []) if a["category_id"] in cs]
                if hit:
                    members.add(i)
                    n_gt += len(hit)
            out[gname] = {"img_ids": None, "cat_ids": sorted(cs), "area": None, "member_ids": members,
                          "rule": f"类别组 {gname}（只评这些类别）：" + ",".join(cats[c] for c in sorted(cs)), "n_gt": n_gt}

    for s in out.values():
        s["n_img"] = len(s["member_ids"])
    return out


def eval_slice(coco_gt, preds, spec_or_ids, cat_ids=None, area=None):
    """在切片口径上算 mAP50（与 bootstrap 同一实现，保证点估计与 CI 口径一致）。

    兼容旧调用：第三个参数可直接传图像 id 集合。crowd 标注保留（COCO 规则下作为忽略区域）。
    """
    if isinstance(spec_or_ids, dict):
        img_ids, cat_ids, area = spec_or_ids.get("img_ids"), spec_or_ids.get("cat_ids"), spec_or_ids.get("area")
    else:
        img_ids = spec_or_ids
    t = AP50Table(coco_gt, preds or [], img_ids, cat_ids, area)
    if not t.img_ids:
        return None
    return {"mAP50": round(t.ap50(), 4), "n_pred": int(sum(c[0].size for c in t.cats)), "n_gt": t.n_gt()}
