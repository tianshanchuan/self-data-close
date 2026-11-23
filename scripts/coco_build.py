#!/usr/bin/env python3
"""检测数据建集：COCO 2017 val 子集 → 去重 → train/val/test 三切分 → COCO 标注 + 清单 Parquet + 数据集卡片。

两种模式：
1. 全量建集：--limit 控制抽样数（默认随机挑选，可 --pick first），--val-ratio / --test-ratio 切分；
2. 定向扩展：--base-dataset 上一版数据集目录 + --add-pool 难例池 JSONL（或随机对照池），
   固定沿用 base 的 test/val 切分，只向 train 追加新图，输出新目录。
"""
import argparse
import json
import os
import random
import shutil
import time
from _common import normalize_input_dirs, write_json_atomic, write_text_atomic  # noqa: E402


def dhash(path, size=9):
    import numpy as np
    from PIL import Image

    img = Image.open(path).convert("L").resize((size, size - 1), Image.LANCZOS)
    a = np.asarray(img, dtype=np.int16)
    return np.packbits((a[:, 1:] > a[:, :-1]).flatten())


def near_dup(h, hashes, max_hamming=5):
    import numpy as np

    return any(int(np.unpackbits(np.bitwise_xor(h, o)).sum()) <= max_hamming for o in hashes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco-dir", required=True, help="含 val2017/ 与 annotations/instances_val2017.json 的目录")
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--test-ratio", type=float, default=0.2)
    ap.add_argument("--val-ratio", type=float, default=0.1, help="从 train 中再切出 val 的比例（用于早停/选权重）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--pick", choices=["random", "first"], default="random", help="候选池抽样方式")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dedupe", action="store_true", default=True)
    ap.add_argument("--no-dedupe", action="store_true", help="关闭感知哈希去重（对照实验用）")
    ap.add_argument("--base-dataset", default="", help="定向扩展模式：上一版数据集目录")
    ap.add_argument("--add-pool", default="", help="定向扩展模式：难例池 JSONL（含 image_id）")
    ap.add_argument("--add-n", type=int, default=0, help="定向扩展模式：最多追加 N 张")
    ap.add_argument("--field-labeled", default="", help="定向扩展模式：人工标注导回目录（含 labeled/instances.json），把真实回流图追加进 train")
    args = normalize_input_dirs(ap.parse_args())

    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq

    t0 = time.time()
    img_dir = os.path.join(args.coco_dir, "val2017")
    ann_path = os.path.join(args.coco_dir, "annotations", "instances_val2017.json")
    if not os.path.isdir(img_dir) or not os.path.isfile(ann_path):
        raise SystemExit(f"缺少 COCO 数据：{img_dir} 或 {ann_path}（先运行「COCO 数据下载」作业）")
    coco = json.load(open(ann_path, encoding="utf-8"))
    cats = {c["id"]: c for c in coco["categories"]}
    imgs = {im["id"]: im for im in coco["images"]}
    anns_by_img = {}
    for a in coco["annotations"]:
        anns_by_img.setdefault(a["image_id"], []).append(a)

    # 真实回流（人工标注）：把 labeled/instances.json 并入同一套 COCO 字典，image_id 用 9 亿以上的号段避免与 COCO 冲突；
    # 类别按名称对齐 COCO 80 类；图片从 labeled/images 拷贝（不在 val2017 里）
    field_src = {}
    field_pool_rows = []
    if args.field_labeled:
        fl = args.field_labeled if os.path.isdir(args.field_labeled) else os.path.dirname(args.field_labeled)
        fj = json.load(open(os.path.join(fl, "labeled", "instances.json"), encoding="utf-8"))
        name2id = {c["name"]: c["id"] for c in coco["categories"]}
        fcat = {c["id"]: c["name"] for c in fj["categories"]}
        base_id = 900000000
        idmap = {}
        for k, im in enumerate(fj["images"]):
            nid = base_id + k + 1
            idmap[im["id"]] = nid
            im2 = {"id": nid, "file_name": im["file_name"], "width": im["width"], "height": im["height"]}
            imgs[nid] = im2
            coco["images"].append(im2)
            field_src[nid] = os.path.join(fl, "labeled", "images", im["file_name"])
            field_pool_rows.append({"image_id": nid, "file_name": im["file_name"], "strategy": "field-human"})
        next_aid = max([a["id"] for a in coco["annotations"]] + [0]) + 1
        for a in fj["annotations"]:
            cid = name2id.get(fcat.get(a["category_id"]))
            if cid is None or a["image_id"] not in idmap:
                continue
            a2 = {"id": next_aid, "image_id": idmap[a["image_id"]], "category_id": cid, "bbox": a["bbox"],
                  "area": a.get("area", a["bbox"][2] * a["bbox"][3]), "iscrowd": 0}
            next_aid += 1
            coco["annotations"].append(a2)
            anns_by_img.setdefault(a2["image_id"], []).append(a2)
        print(f"真实回流（人工标注）：{len(field_pool_rows)} 张、{sum(len(anns_by_img.get(r['image_id'], [])) for r in field_pool_rows)} 框并入")
        if not args.base_dataset:
            raise SystemExit("--field-labeled 只能在定向扩展模式下使用（需要 --base-dataset）")

    if args.no_dedupe:
        args.dedupe = False
    rng = random.Random(args.seed)
    extending = bool(args.base_dataset)
    base_rows = []
    if extending:
        base_mf = os.path.join(args.base_dataset, "manifest.parquet")
        if not os.path.isfile(base_mf):
            raise SystemExit(f"缺少上一版数据集清单：{base_mf}")
        base_rows = pq.read_table(base_mf).to_pylist()
        pool = []
        if args.add_pool:
            with open(args.add_pool, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            r = json.loads(line)
                            if r.get("image_id") in imgs and len(anns_by_img.get(r["image_id"], [])) > 0:
                                pool.append(r)
                        except Exception:
                            continue
        base_ids = {r["image_id"] for r in base_rows}
        # 真实回流图排在难例池前面（真实分布优先于 COCO 模拟难例）
        pool = [r for r in field_pool_rows if len(anns_by_img.get(r["image_id"], [])) > 0] + pool

        def pool_item(im, r):
            """难例池行可带 degrade（域偏移补数）：图像按同样的确定性退化写出，文件名带后缀，GT 原样复用。"""
            dg = r.get("degrade")
            if not dg:
                return {"im": im, "split": "train"}
            from _shift import degraded_name

            im2 = dict(im)
            im2["file_name"] = degraded_name(im["file_name"], dg["kind"], dg.get("severity", 3))
            return {"im": im2, "split": "train", "src": im["file_name"], "degrade": dg}
        pool = [r for r in pool if r["image_id"] not in base_ids]
        add_n = args.add_n or len(pool)
        pool = pool[:add_n]
        print(f"定向扩展：base {len(base_rows)} 图，候选池 {len(pool)} 张待追加，去重={'开' if args.dedupe else '关'}")
        kept = []
        base_file = {}
        base_dir_img = os.path.join(args.base_dataset, "images")
        for r in base_rows:
            if r["image_id"] not in imgs:
                # 上一轮追加的真实回流图（不在 COCO 标注里）：从上一版数据集自带的标注恢复
                bj = getattr(main, "_base_anns", None)
                if bj is None:
                    bj = {}
                    for nm in ("train", "val", "test"):
                        pth = os.path.join(args.base_dataset, "annotations", f"instances_{nm}.json")
                        if os.path.isfile(pth):
                            d = json.load(open(pth, encoding="utf-8"))
                            for im0 in d["images"]:
                                bj[im0["id"]] = (im0, [a for a in d["annotations"] if a["image_id"] == im0["id"]])
                    main._base_anns = bj
                if r["image_id"] not in bj:
                    raise SystemExit(f"上一版数据集里的图 {r['image_id']} 既不在 COCO 也不在其自带标注里")
                im0, a0 = bj[r["image_id"]]
                imgs[im0["id"]] = im0
                coco["images"].append(im0)
                for a in a0:
                    coco["annotations"].append(a)
                    anns_by_img.setdefault(a["image_id"], []).append(a)
            im = dict(imgs[r["image_id"]])
            if r.get("file_name") and r["file_name"] != im["file_name"]:
                im["file_name"] = r["file_name"]  # 上一轮扩展里的退化图：沿用其文件名
            base_file[im["id"]] = os.path.join(base_dir_img, im["file_name"])
            kept.append({"im": im, "split": r["split"], "from_base": True})
        added_ids = []
        if args.dedupe:
            base_hashes = []
            for r in base_rows:
                p = field_src.get(r["image_id"]) or base_file.get(r["image_id"]) or os.path.join(img_dir, imgs[r["image_id"]]["file_name"])
                if os.path.isfile(p):
                    base_hashes.append(dhash(p))
            for r in pool:
                im = imgs[r["image_id"]]
                p = field_src.get(im["id"]) or os.path.join(img_dir, im["file_name"])
                if not os.path.isfile(p):
                    continue
                h = dhash(p)
                if near_dup(h, base_hashes):
                    continue
                base_hashes.append(h)
                kept.append(pool_item(im, r))
                added_ids.append(im["id"])
        else:
            for r in pool:
                im = imgs[r["image_id"]]
                kept.append(pool_item(im, r))
                added_ids.append(im["id"])
        test_ids = {r["image_id"] for r in base_rows if r["split"] == "test"}
        val_ids = {r["image_id"] for r in base_rows if r["split"] == "val"}
        report_mode = {
            "mode": "extend",
            "base": os.path.abspath(args.base_dataset),
            "added": len(added_ids),
            "add_pool": args.add_pool,
            "field_labeled": os.path.abspath(args.field_labeled) if args.field_labeled else "",
            "field_added": sum(1 for i in added_ids if i in field_src),
            "test_fixed": True,
        }
        split_of = {k["im"]["id"]: k["split"] for k in kept}
    else:
        candidates = [im for im in coco["images"] if len(anns_by_img.get(im["id"], [])) > 0]
        if args.pick == "random":
            rng.shuffle(candidates)
        else:
            candidates = candidates[: args.limit]
        picked = candidates[: args.limit]
        print(f"COCO 子集：{len(picked)} 张（含标注），抽样方式={args.pick}，类别 {len(cats)} 个")
        kept = []
        hashes = []
        hash_by_id = {}
        dup = 0
        for im in picked:
            p = os.path.join(img_dir, im["file_name"])
            if not os.path.isfile(p):
                continue
            h = dhash(p)
            if args.dedupe and near_dup(h, hashes):
                dup += 1
                continue
            hashes.append(h)
            hash_by_id[im["id"]] = h
            kept.append({"im": im, "split": "train"})
        print(f"去重：保留 {len(kept)} 张，近似重复 {dup} 张")
        rng.shuffle(kept)
        n_test = max(1, int(len(kept) * args.test_ratio))
        n_val = max(1, int((len(kept) - n_test) * args.val_ratio))
        test_ids = {k["im"]["id"] for k in kept[:n_test]}
        val_ids = {k["im"]["id"] for k in kept[n_test:n_test + n_val]}
        for k in kept:
            iid = k["im"]["id"]
            k["split"] = "test" if iid in test_ids else "val" if iid in val_ids else "train"
        # 跨切分近重复：test 与 train/val 之间
        train_hashes = [hash_by_id[k["im"]["id"]] for k in kept if k["split"] != "test"]
        cross_pairs = 0
        for k in kept:
            if k["split"] != "test":
                continue
            h = hash_by_id[k["im"]["id"]]
            cross_pairs += sum(1 for o in train_hashes if int(np.unpackbits(np.bitwise_xor(h, o)).sum()) <= 5)
        print(f"跨切分近重复（dHash≤5）：{cross_pairs} 对")
        report_mode = {
            "mode": "build",
            "pick": args.pick,
            "base": "",
            "added": 0,
            "add_pool": "",
            "test_fixed": False,
            "duplicates_removed": dup,
            "cross_split_near_dups": cross_pairs,
        }
        split_of = {k["im"]["id"]: k["split"] for k in kept}

    train_imgs = [k["im"] for k in kept if k["split"] == "train"]
    val_imgs = [k["im"] for k in kept if k["split"] == "val"]
    test_imgs = [k["im"] for k in kept if k["split"] == "test"]

    out_img = os.path.join(args.out, "images")
    out_ann = os.path.join(args.out, "annotations")
    os.makedirs(out_img, exist_ok=True)
    os.makedirs(out_ann, exist_ok=True)
    degraded = 0
    for k in kept:
        im = k["im"]
        dst = os.path.join(out_img, im["file_name"])
        if k.get("degrade"):
            from _shift import write_degraded

            src = os.path.join(img_dir, k["src"])
            if os.path.isfile(src):
                write_degraded(src, dst, k["degrade"]["kind"], k["degrade"].get("severity", 3), k["src"])
                degraded += 1
            continue
        if k.get("from_base") and extending:
            src = base_file.get(im["id"]) or os.path.join(img_dir, im["file_name"])
            if not os.path.isfile(src):
                src = os.path.join(img_dir, im["file_name"])
        else:
            src = field_src.get(im["id"]) or os.path.join(img_dir, im["file_name"])
        if os.path.isfile(src):
            shutil.copyfile(src, dst)

    def write_anns(im_list, name):
        ids = {im["id"] for im in im_list}
        anns = [a for a in coco["annotations"] if a["image_id"] in ids]
        cat_ids = {a["category_id"] for a in anns}
        data = {
            "info": {"description": f"COCO val2017 子集（{name}）", "created": time.strftime("%Y-%m-%d")},
            "licenses": coco.get("licenses", []),
            "images": [im for im in im_list],
            "annotations": anns,
            "categories": [c for c in coco["categories"] if c["id"] in cat_ids],
        }
        p = os.path.join(out_ann, f"instances_{name}.json")
        write_json_atomic(p, data)
        return p, len(anns), len(cat_ids)

    tr_path, tr_n, tr_c = write_anns(train_imgs, "train")
    va_path, va_n, va_c = write_anns(val_imgs, "val")
    te_path, te_n, te_c = write_anns(test_imgs, "test")

    rows = []
    for k in kept:
        im = k["im"]
        rows.append({
            "image_id": im["id"],
            "file_name": im["file_name"],
            "width": im["width"],
            "height": im["height"],
            "n_boxes": len(anns_by_img.get(im["id"], [])),
            "split": k["split"],
        })
    mf = os.path.join(args.out, "manifest.parquet")
    mf_tmp = mf + ".tmp"
    pq.write_table(pa.Table.from_pylist(rows), mf_tmp)
    os.replace(mf_tmp, mf)

    kept_ids = {k["im"]["id"] for k in kept}
    cat_counts = {}
    for a in coco["annotations"]:
        if a["image_id"] not in kept_ids:
            continue
        c = cats.get(a["category_id"], {}).get("name", str(a["category_id"]))
        cat_counts[c] = cat_counts.get(c, 0) + 1
    top = sorted(cat_counts.items(), key=lambda x: -x[1])[:8]
    dedupe_line = "dHash 汉明距离 ≤5 视为重复（开启）" if args.dedupe else "关闭（--no-dedupe 对照实验）"
    import hashlib

    test_hash = hashlib.sha1(",".join(map(str, sorted(test_ids))).encode()).hexdigest()[:16]
    val_hash = hashlib.sha1(",".join(map(str, sorted(val_ids))).encode()).hexdigest()[:16]
    mode_desc = "定向扩展（追加 train，test/val 固定）" if extending else "全量建集"
    card = f"""# 数据集卡片 · COCO val2017 子集

- 来源：COCO val2017（http://cocodataset.org），标注 CC BY 4.0
- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}
- 模式：{mode_desc}
- 原始图像：{len(kept)} 张；训练/验证/测试 = {len(train_imgs)}/{len(val_imgs)}/{len(test_imgs)}
- train：{len(train_imgs)} 张 / {tr_n} 框 / {tr_c} 类；val：{len(val_imgs)} 张 / {va_n} 框 / {va_c} 类；test：{len(test_imgs)} 张 / {te_n} 框 / {te_c} 类
- 切分：seed={args.seed}，test 比例={args.test_ratio}，val 比例={args.val_ratio}；test_ids_hash={test_hash}，val_ids_hash={val_hash}
- 去重：{dedupe_line}
- 追加来源：{report_mode.get('add_pool') or '—'}（新增 {report_mode.get('added', 0)} 张）
- 类别分布（本数据集 top8，共 {sum(cat_counts.values())} 框 / {len(cat_counts)} 类）：{json.dumps(dict(top), ensure_ascii=False)}

## 字段

- images/：图像文件
- annotations/instances_train.json、instances_val.json、instances_test.json：COCO 标注
- manifest.parquet：image_id / file_name / 尺寸 / 框数 / split（train|val|test）

## 复现

同 seed + 同源数据 → 同切分；去重阈值改变时哈希与切分会变。
"""
    card_path = os.path.join(args.out, "DATASET_CARD.md")
    write_text_atomic(card_path, card)

    report = {
        "task": "COCO 检测数据建集",
        "images": len(kept),
        "duplicates_removed": report_mode.get("duplicates_removed", 0),
        "dedupe": bool(args.dedupe),
        "limit": args.limit,
        "pick": report_mode.get("pick", ""),
        "mode": report_mode["mode"],
        "base": report_mode.get("base", ""),
        "added": report_mode.get("added", 0),
        "added_degraded": degraded,
        "add_pool": report_mode.get("add_pool", ""),
        "field_labeled": report_mode.get("field_labeled", ""),
        "field_added": report_mode.get("field_added", 0),
        "test_fixed": report_mode.get("test_fixed", False),
        "test_ids_hash": test_hash,
        "val_ids_hash": val_hash,
        "cross_split_near_dups": report_mode.get("cross_split_near_dups", 0),
        "boxes": sum(cat_counts.values()),
        "classes": len(cat_counts),
        "category_top": dict(top),
        "train": {"images": len(train_imgs), "boxes": tr_n, "classes": tr_c},
        "val": {"images": len(val_imgs), "boxes": va_n, "classes": va_c},
        "test": {"images": len(test_imgs), "boxes": te_n, "classes": te_c},
        "seed": args.seed,
        "out": args.out,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    write_json_atomic(os.path.join(args.out, "build_report.json"), report)
    print(f"train {len(train_imgs)} 张/{tr_n} 框 · val {len(val_imgs)} 张/{va_n} 框 · test {len(test_imgs)} 张/{te_n} 框")
    print(f"标注：{tr_path} / {va_path} / {te_path}；清单与卡片已写入 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
