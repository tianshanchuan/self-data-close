#!/usr/bin/env python3
"""真实 COCO mAP 评测：pycocotools + 预测缓存 + bootstrap 置信区间。

要点：
- 同一份预测缓存被「总体评测 / bootstrap / 切片评测」复用，避免重复推理（几百图从 20s+ 降到秒级重算）；
- 两模型（微调 / 预训练）使用同一推理分辨率与同一测试集；
- ΔmAP50 给出 95% bootstrap CI（按图像配对重抽样），供门禁做非劣性判定；
- 输出逐类 AP50 与 GT 框数，供切片/坏例分析。
"""
import argparse
import json
import os
import time

from _common import write_json_atomic
from _coco_shared import (
    bootstrap_ci,
    ds_key,
    eval_result,
    load_preds_cache,
    preds_cache_path,
    predict_model,
    save_preds_cache,
)


def _img_key(name):
    """图片身份键：COCO 文件名前导数字（= 原始 image id）；退化副本（如 xxx__fog3.jpg）也映射回原图。"""
    stem = os.path.splitext(os.path.basename(str(name)))[0]
    digits = ""
    for ch in stem:
        if not ch.isdigit():
            break
        digits += ch
    return int(digits) if digits else stem


def train_dir_of(weights):
    """weights = .../yolo_out/run/run/weights/best.pt → .../yolo_out（含 train_report.json）"""
    if not weights:
        return ""
    d = os.path.abspath(weights)
    for _ in range(4):
        d = os.path.dirname(d)
    return d if os.path.isfile(os.path.join(d, "train_report.json")) else ""


def trained_image_keys(weights):
    """这份权重训练/选模时见过的图（train + val）。返回 (keys 或 None, 来源说明)。
    优先 train_ids.json（新训练脚本写）；其次训练报告记录的数据集标注；再次 yolo_dataset 标签文件名。"""
    d = train_dir_of(weights)
    if not d:
        return None, "找不到训练报告（不是平台训练产物）"
    p = os.path.join(d, "train_ids.json")
    if os.path.isfile(p):
        try:
            j = json.load(open(p, encoding="utf-8"))
            return {_img_key(x) for x in (j.get("train_files") or []) + (j.get("val_files") or [])}, "train_ids.json"
        except (OSError, ValueError):
            pass
    try:
        rep = json.load(open(os.path.join(d, "train_report.json"), encoding="utf-8"))
    except (OSError, ValueError):
        rep = {}
    ds = rep.get("dataset") or ""
    keys, found = set(), False
    for name in ("instances_train.json", "instances_val.json"):
        f = os.path.join(ds, "annotations", name)
        if ds and os.path.isfile(f):
            found = True
            keys |= {_img_key(im["file_name"]) for im in json.load(open(f, encoding="utf-8")).get("images", [])}
    if found:
        return keys, f"训练报告记录的数据集 {ds}"
    for split in ("train", "val"):
        ld = os.path.join(d, "yolo_dataset", "labels", split)
        if os.path.isdir(ld):
            keys |= {_img_key(f) for f in os.listdir(ld) if f.endswith(".txt")}
    if keys:
        return keys, "yolo_dataset 标签文件名"
    return None, "训练集已不可追溯"


def leakage_check(test_keys, weights, label):
    keys, src = trained_image_keys(weights)
    if keys is None:
        return {"label": label, "checked": False, "reason": src}
    ov = sorted(test_keys & keys, key=str)
    return {"label": label, "checked": True, "source": src, "train_images": len(keys), "overlap": len(ov), "examples": [str(x) for x in ov[:5]]}


def load_train_meta(weights):
    """weights = .../yolo_out/run/run/weights/best.pt → .../yolo_out/train_report.json"""
    if not weights:
        return {}
    d = os.path.abspath(weights)
    for _ in range(4):
        d = os.path.dirname(d)
    p = os.path.join(d, "train_report.json")
    if not os.path.isfile(p):
        return {}
    try:
        rep = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mt = rep.get("metrics") or {}
    return {
        "train_report": p,
        "train_imgsz": rep.get("imgsz"),
        "epochs": rep.get("epochs"),
        "classes": rep.get("classes"),
        "classes_mode": rep.get("classes_mode", "subset"),
        "head_reset": rep.get("head_reset", rep.get("classes") not in (None, 80)),
        "train_images": rep.get("train_images"),
        "train_map50": mt.get("mAP50"),
        "val_source": rep.get("val_source"),
        "metric_source": rep.get("metric_source", f"ultralytics val（imgsz={rep.get('imgsz')}）"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="dataset.coco 产物目录（或湖仓导出的同构目录）")
    ap.add_argument("--weights", default="", help="微调权重路径；为空则只评基线")
    ap.add_argument("--baseline", default="", help="基线：空=预训练 yolov8n；champion.json=当前冠军；.pt=指定权重（配对比较）")
    ap.add_argument("--baseweight", default="", help="基线权重文件路径（优先级高于--baseline；用于闭环第二轮取第一轮权重）")
    ap.add_argument("--out", required=True, help="coco_metrics.json 输出路径")
    ap.add_argument("--conf", type=float, default=0.001)
    ap.add_argument("--iou", type=float, default=0.6)
    ap.add_argument("--imgsz", type=int, default=0, help="推理分辨率；0 = 跟随微调训练分辨率（无则 640）")
    ap.add_argument("--boot", type=int, default=1000, help="bootstrap 重抽样次数（0=不做 CI）；快速精确实现，1000 轮约数秒")
    ap.add_argument("--batch", type=int, default=16, help="推理批大小")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    t0 = time.time()
    img_dir = os.path.join(args.dataset, "images")
    gt_path = os.path.join(args.dataset, "annotations", "instances_test.json")
    if not os.path.isfile(gt_path):
        raise SystemExit(f"缺少评测标注：{gt_path}（先跑「COCO 检测建集」作业）")

    import numpy as np
    import torch
    from pycocotools.coco import COCO
    from ultralytics import YOLO

    coco_gt = COCO(gt_path)
    imgs = sorted(coco_gt.getImgIds())
    cats = coco_gt.loadCats(coco_gt.getCatIds())
    name2id = {c["name"]: c["id"] for c in cats}
    id2name = {c["id"]: c["name"] for c in cats}
    device = "mps" if torch.backends.mps.is_available() else "cpu"

    if args.weights and not os.path.isfile(args.weights):
        # 之前这里会静默降级为「只评基线」，运行仍显示成功
        raise SystemExit(f"微调权重不存在：{args.weights}（快照被清理或训练未产出 best.pt）——拒绝只评基线")
    weights = args.weights or ""
    # 基线槽位（结果里 label 仍为 "pretrained" 以兼容历史读者；真实基线见 report["baseline"]）
    baseline = {"kind": "pretrained", "label": "预训练 yolov8n", "weights": "yolov8n.pt"}
    
    # 优先级：baseweight > baseline > 预训练
    if args.baseweight and os.path.isfile(args.baseweight):
        baseline = {"kind": "weights", "label": "指定对照权重", "weights": args.baseweight}
    elif args.baseline:
        if os.path.isdir(args.baseline):
            args.baseline = os.path.join(args.baseline, "champion.json")  # 输入是发布版本目录
        if args.baseline.endswith(".json"):
            ch = json.load(open(args.baseline, encoding="utf-8"))
            # 优先用与 champion.json 同一快照里的 champion.pt（发布资产自带权重，不受后续发布覆盖）
            sib = os.path.join(os.path.dirname(os.path.abspath(args.baseline)), "champion.pt")
            cw = sib if os.path.isfile(sib) else ch.get("weights")
            if not cw or not os.path.isfile(cw):
                raise SystemExit(f"冠军记录里的权重不可用：{ch.get('weights')}")
            baseline = {"kind": "champion", "label": f"当前冠军 {ch.get('weights_label') or ''}".strip(),
                        "weights": cw, "source_weights": ch.get("weights"),
                        "champion": {k: ch.get(k) for k in ("promotedAt", "gate_run", "eval_run", "weights_label")}}
        elif os.path.isfile(args.baseline):
            baseline = {"kind": "weights", "label": "指定对照权重", "weights": args.baseline}
        else:
            raise SystemExit(f"基线不可用：{args.baseline}")
    from _coco_shared import sha1_file as _sha

    if weights and baseline["kind"] != "pretrained" and _sha(weights) == _sha(baseline["weights"]):
        raise SystemExit("挑战者与基线是同一份权重（内容相同），比较没有意义：换一个权重版本，或把基线选为「不使用」（=预训练）")

    # 训练/测试泄漏检查：挑战者与（非预训练）基线见过的图不得出现在测试集里
    test_keys = {_img_key(im["file_name"]) for im in coco_gt.loadImgs(imgs)}
    leak = {"checked": True, "overlap": 0, "models": []}
    if weights:
        leak["models"].append(leakage_check(test_keys, weights, "challenger"))
    if baseline["kind"] != "pretrained":
        leak["models"].append(leakage_check(test_keys, baseline.get("source_weights") or baseline["weights"], "baseline"))
    for m_ in leak["models"]:
        if not m_["checked"]:
            leak["checked"] = False
            print(f"⚠ 泄漏检查：{m_['label']} 的训练集无法追溯（{m_['reason']}），本次评测不能排除训练/测试泄漏")
        else:
            leak["overlap"] += m_["overlap"]
            print(f"泄漏检查：{m_['label']} 训练+验证 {m_['train_images']} 张（{m_['source']}）与测试集 {len(test_keys)} 张重叠 {m_['overlap']} 张")
    if leak["overlap"]:
        bad = [m_ for m_ in leak["models"] if m_.get("overlap")]
        raise SystemExit("训练/测试泄漏：" + "；".join(f"{m_['label']} 有 {m_['overlap']} 张测试图出现在训练/验证集（例 {', '.join(m_['examples'])}）" for m_ in bad)
                         + "——换一个与该权重同源的数据集版本（训练用的那个版本的 test 切分）")
    if not leak["models"]:
        leak = {"checked": True, "overlap": 0, "models": [], "note": "只评预训练基线（COCO 预训练集不含 val2017）"}
    # 数据集版本一致性（#2）：挑战者训练用的数据集与本次评测的数据集，test 切分必须是同一份（test_ids_hash 相同）。
    # 定向/随机扩展只追加 train、固定 test/val，因此「在 v9 上训练、在 v9 的扩展集上评测」是合法的同源比较；
    # 换了建集种子或抽样（test 不同）则拒绝评测——否则两次评测的数字不可比，也可能暗含泄漏。
    def _ident(d):
        try:
            br = json.load(open(os.path.join(d, "build_report.json"), encoding="utf-8"))
            return br.get("test_ids_hash"), br.get("val_ids_hash")
        except (OSError, ValueError):
            return None, None
    eval_test, eval_val = _ident(args.dataset)
    consistency = {"eval_test_ids_hash": eval_test, "models": []}
    for lab, w in ([("challenger", weights)] if weights else []) + ([("baseline", baseline.get("source_weights") or baseline["weights"])] if baseline["kind"] != "pretrained" else []):
        td = train_dir_of(w)
        tr = {}
        if td:
            try:
                tr = json.load(open(os.path.join(td, "train_report.json"), encoding="utf-8"))
            except (OSError, ValueError):
                tr = {}
        idt = tr.get("dataset_identity") or {}
        th = idt.get("test_ids_hash")
        if not th and tr.get("dataset"):
            th, _ = _ident(tr["dataset"])
        consistency["models"].append({"label": lab, "train_dataset": tr.get("dataset"), "train_test_ids_hash": th,
                                      "same": (th == eval_test) if (th and eval_test) else None})
    # A4：冠军基线的训练数据集必须可核对——快照被清理导致「无法核对」时拒绝评测，避免旧切分冠军与新测试集错配
    unk_bl = [m for m in consistency["models"] if m["label"] == "baseline" and m["same"] is None]
    if unk_bl and os.environ.get("SDC_ALLOW_UNVERIFIED_BASELINE") != "1":
        raise SystemExit("基线（冠军）的训练数据集无法核对（训练快照已清理或缺少数据集身份）：无法确认它与本次测试集同源。"
                         "请恢复该冠军的训练快照，或把基线选为「不使用」（=预训练）；确需继续可设 SDC_ALLOW_UNVERIFIED_BASELINE=1")
    if unk_bl:  # 走到这里只可能是设置了 SDC_ALLOW_UNVERIFIED_BASELINE=1：记入报告，可信度据此降级
        consistency["bypass"] = "SDC_ALLOW_UNVERIFIED_BASELINE=1：冠军基线的训练数据集无法核对，仍强行评测"
    consistency["checked"] = bool(eval_test) and all(m["same"] is not None for m in consistency["models"])
    consistency["ok"] = all(m["same"] is not False for m in consistency["models"])
    for m in consistency["models"]:
        tag = "一致" if m["same"] else ("不一致" if m["same"] is False else "无法核对")
        print(f"数据集版本一致性：{m['label']} 训练集的 test 切分 {m['train_test_ids_hash'] or '—'} vs 评测集 {eval_test or '—'} → {tag}")
    if not consistency["ok"]:
        bad = [m for m in consistency["models"] if m["same"] is False]
        raise SystemExit("数据集版本不一致：" + "；".join(f"{m['label']} 训练用的数据集（{m['train_dataset']}）与本次评测的测试集不是同一份切分" for m in bad)
                         + "——请用该权重训练时的数据集版本（或其定向/随机扩展集、湖仓导出）评测")
    meta = load_train_meta(weights) if weights else {}
    imgsz = args.imgsz or meta.get("train_imgsz") or 640
    cache_dir = os.path.dirname(os.path.abspath(args.out))
    dkey = ds_key(coco_gt, img_dir)
    print(f"评测口径：pycocotools · 测试集 {len(imgs)} 张 · 推理分辨率 {imgsz}px（两模型一致）· conf≥{args.conf} · NMS IoU {args.iou}")

    def get_preds(wpath, label):
        mt = 0
        try:
            mt = int(os.path.getmtime(wpath))
        except OSError:
            pass
        meta_key = f"{dkey}|{label}|{wpath}|{mt}|{imgsz}|{args.conf}|{args.iou}"
        cache_keys[label] = meta_key
        cache = preds_cache_path(cache_dir, label)
        cached = load_preds_cache(cache, meta_key)
        if cached is not None:
            print(f"复用预测缓存：{os.path.basename(cache)}（{len(cached)} 个框，跳过推理）")
            return cached, 0
        model = YOLO(wpath)
        preds, skipped = predict_model(model, coco_gt, img_dir, name2id, imgsz, args.conf, args.iou, device, label, batch=args.batch)
        save_preds_cache(cache, meta_key, preds)
        print(f"推理完成：{label} {len(preds)} 个框（跳过未映射类 {skipped} 条），缓存 {os.path.basename(cache)}")
        return preds, skipped

    cache_keys = {}
    results = []
    preds_ft = None
    if weights:
        print(f"评测微调权重：{weights}")
        preds_ft, sk = get_preds(weights, "fine_tuned")
        ev = eval_result(coco_gt, preds_ft)
        results.append({
            "weights": weights, "label": "fine_tuned", "classes": meta.get("classes") or 80,
            "num_predictions": len(preds_ft), "skipped_other_classes": sk,
            "mAP50": ev["mAP50"], "mAP50-95": ev["mAP50-95"],
            "AP_small": ev.get("AP_small"), "AP_medium": ev.get("AP_medium"), "AP_large": ev.get("AP_large"),
            "per_class_ap50": {id2name[cid]: v for cid, v in (ev.get("per_class") or {}).items()},
        })
    print(f"评测基线：{baseline['label']}（{baseline['weights']}）")
    preds_pt, sk_pt = get_preds(baseline["weights"], "pretrained")
    evpt = eval_result(coco_gt, preds_pt)
    results.append({
        "weights": baseline["weights"], "label": "pretrained", "baseline_kind": baseline["kind"], "classes": 80,
        "num_predictions": len(preds_pt), "skipped_other_classes": sk_pt,
        "mAP50": evpt["mAP50"], "mAP50-95": evpt["mAP50-95"],
        "AP_small": evpt.get("AP_small"), "AP_medium": evpt.get("AP_medium"), "AP_large": evpt.get("AP_large"),
        "per_class_ap50": {id2name[cid]: v for cid, v in (evpt.get("per_class") or {}).items()},
    })

    base = next((r for r in results if r["label"] == "pretrained"), None)
    fine = next((r for r in results if r["label"] == "fine_tuned"), None)
    delta = None
    delta_ci = None
    if base and fine:
        delta = {"mAP50": round(fine["mAP50"] - base["mAP50"], 4), "mAP50-95": round(fine["mAP50-95"] - base["mAP50-95"], 4)}
        print(f"微调 vs 基线（{baseline['label']}）：ΔmAP@0.5 = {delta['mAP50']:+.4f}，ΔmAP@0.5:0.95 = {delta['mAP50-95']:+.4f}")
        if args.boot and preds_ft:
            print(f"bootstrap CI（{args.boot} 轮，seed={args.seed}，按图像配对重抽样，快速精确实现）…")
            tb = time.time()
            delta_ci = bootstrap_ci(coco_gt, preds_ft, preds_pt, n_boot=args.boot, seed=args.seed,
                                    check_cocoeval={"ft": fine["mAP50"], "pt": base["mAP50"]})
            if delta_ci:
                d = delta_ci["delta"]
                ci = delta_ci["mAP50"]["delta"]
                # A3：报告里的 Δ 点估计与其 CI 必须来自同一估计器，否则点估计可能落在「别人的」CI 外。
                # 以快速精确实现为准写回 Δ（COCOeval 结果保留在 results 里做对照，差异由 selfCheck 把关）
                delta["mAP50"] = round(float(d["point"]), 4)
                delta["mAP50_source"] = "fast-exact（与 CI 同一估计器）"
                print(f"ΔmAP50 95% CI = [{ci[0]:+.4f}, {ci[1]:+.4f}]（{d['method']}，{delta_ci.get('n_boot')} 轮，{time.time() - tb:.1f}s）"
                      f"；点估计 {d['point']:+.4f} {'∈' if ci[0] <= d['point'] <= ci[1] else '∉'} CI；bootstrap 偏差 {d['bias']:+.4f}")
                sc = delta_ci.get("selfCheck") or {}
                print(f"自检：快速实现点估计 vs COCOeval 最大差 {sc.get('maxAbsDiff')}（{'一致' if sc.get('ok') else '不一致，CI 不可信'}）")
                delta_ci["note"] = "按图像配对 bootstrap（一次匹配、按抽中次数加权重算 PR）；CI 跨 0 表示无显著差异"

    per_class = []
    for cid, name in id2name.items():
        per_class.append({
            "name": name,
            "n_gt": len(coco_gt.getAnnIds(catIds=[cid], iscrowd=False)),
            "ap50_ft": (fine or {}).get("per_class_ap50", {}).get(name),
            "ap50_pt": (base or {}).get("per_class_ap50", {}).get(name),
        })
    per_class.sort(key=lambda r: -r["n_gt"])

    report = {
        "task": "COCO 真实 mAP 评测（pycocotools + bootstrap CI）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "device": device,
        "gt": "instances_test.json",
        "dataset": os.path.abspath(args.dataset),
        "images": len(imgs),
        "gt_boxes": len(coco_gt.getAnnIds(iscrowd=False)),
        "gt_classes": len(cats),
        "imgsz": imgsz,
        "conf": args.conf,
        "iou": args.iou,
        "results": results,
        "delta": delta,
        "delta_ci": delta_ci,
        "per_class": per_class,
        "fine_tuned_meta": meta,
        "baseline": baseline,
        "leakage": leak,
        "dataset_consistency": consistency,
        "cache_keys": cache_keys,
        "inputs": {"run_id": os.environ.get("SDC_RUN_ID", ""), "weights": weights or "", "dataset_key": dkey},
        "cost": {"elapsedMs": int((time.time() - t0) * 1000), "images": len(imgs),
                 "imagesPerSecond": round(len(imgs) / max(0.001, (time.time() - t0)), 2)},
    }
    write_json_atomic(args.out, report)
    print(f"写入 {args.out}（{report['cost']['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
