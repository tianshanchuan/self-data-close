#!/usr/bin/env python3
"""人工标注 · 第 1 步：把回流池（或任何无标注图片池）的前 N 张 + 模型预标注，导出成 CVAT 可导入的 COCO 标注包。

- 预标注用当前模型（conf ≥ --conf），作为标注员的起点，可大幅减少从零画框的工作量；
- 类别表固定为 COCO 80 类（与训练/评测同口径），导回时按类别名对齐；
- 若 .env 配了 CVAT_URL / CVAT_USER / CVAT_PASSWORD 且 CVAT 在线：自动创建任务、上传图片、导入预标注，打印任务链接；
  否则只产出标注包，按 README_标注说明.md 手工导入 CVAT（或任何支持 COCO 1.0 的标注工具）。
产物：package/images/、package/annotations/instances_default.json、package/prelabel_meta.json、task.json、README_标注说明.md
"""
import argparse
import base64
import io
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic  # noqa: E402,F401


def load_jsonl(p):
    out = []
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def coco80():
    try:
        from ultralytics import YOLO

        names = YOLO("yolov8n.pt").names
        return [names[i] for i in sorted(names)]
    except Exception:  # noqa: BLE001
        return []


def cvat_request(method, url, user, pw, body=None, ctype="application/json"):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode())
    if body is not None:
        req.add_header("Content-Type", ctype)
    with urllib.request.urlopen(req, timeout=120) as r:
        txt = r.read()
        return json.loads(txt) if txt else {}


def multipart(fields, files):
    b = "----sdc" + str(int(time.time() * 1000))
    out = io.BytesIO()
    for k, v in fields:
        out.write(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    for k, name, data in files:
        out.write(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode())
        out.write(data)
        out.write(b"\r\n")
    out.write(f"--{b}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={b}"


def push_cvat(pkg, names, task_name):
    url = os.environ.get("CVAT_URL", "").rstrip("/")
    user, pw = os.environ.get("CVAT_USER", ""), os.environ.get("CVAT_PASSWORD", "")
    if not (url and user and pw):
        return {"pushed": False, "reason": "未配置 CVAT_USER / CVAT_PASSWORD（.env），只产出标注包"}
    try:
        task = cvat_request("POST", f"{url}/api/tasks", user, pw, json.dumps({
            "name": task_name, "labels": [{"name": n} for n in names]}).encode())
        tid = task["id"]
        img_dir = os.path.join(pkg, "images")
        files = [("client_files[%d]" % i, f, open(os.path.join(img_dir, f), "rb").read()) for i, f in enumerate(sorted(os.listdir(img_dir)))]
        body, ct = multipart([("image_quality", "95"), ("sorting_method", "lexicographical")], files)
        cvat_request("POST", f"{url}/api/tasks/{tid}/data", user, pw, body, ct)
        for _ in range(120):
            st = cvat_request("GET", f"{url}/api/tasks/{tid}/status", user, pw)
            if st.get("state") in ("Finished", "Failed"):
                break
            time.sleep(2)
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.write(os.path.join(pkg, "annotations", "instances_default.json"), "annotations/instances_default.json")
        body, ct = multipart([], [("annotation_file", "prelabels.zip", zbuf.getvalue())])
        cvat_request("PUT", f"{url}/api/tasks/{tid}/annotations?format=COCO%201.0", user, pw, body, ct)
        return {"pushed": True, "task_id": tid, "task_url": f"{url}/tasks/{tid}"}
    except Exception as e:  # noqa: BLE001
        return {"pushed": False, "reason": f"CVAT 推送失败：{str(e)[:200]}（标注包已生成，可手工导入）"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True, help="field_ingest 的输出目录（含 field_pool.jsonl 与 images/）")
    ap.add_argument("--weights", default="", help="预标注模型（为空用预训练 yolov8n.pt）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--top", type=int, default=200, help="按不确定性取前 N 张送标")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--returned-dir", default="", help="人工标注导回位置（默认 <out-dir>/returned）")
    args = ap.parse_args()
    ret_dir = os.path.abspath(args.returned_dir or os.path.join(args.out_dir, "returned"))

    pool_dir = args.pool if os.path.isdir(args.pool) else os.path.dirname(args.pool)
    rows = load_jsonl(os.path.join(pool_dir, "field_pool.jsonl"))[: args.top]
    if not rows:
        raise SystemExit("回流池为空：先运行「真实回流数据接入」")
    pkg = os.path.join(args.out_dir, "package")
    if os.path.isdir(pkg):
        shutil.rmtree(pkg)
    os.makedirs(os.path.join(pkg, "images"))
    os.makedirs(os.path.join(pkg, "annotations"))
    from PIL import Image

    names = coco80()
    if len(names) != 80:
        raise SystemExit("拿不到 COCO 80 类类别表（ultralytics / yolov8n.pt 不可用）")
    cats = [{"id": i + 1, "name": n, "supercategory": ""} for i, n in enumerate(names)]
    images, anns = [], []
    for k, r in enumerate(rows):
        src = os.path.join(pool_dir, "images", r["file_name"])
        shutil.copyfile(src, os.path.join(pkg, "images", r["file_name"]))
        w, h = Image.open(src).size
        images.append({"id": k + 1, "file_name": r["file_name"], "width": w, "height": h})
    model_name = args.weights if args.weights and os.path.isfile(args.weights) else "yolov8n.pt"
    from ultralytics import YOLO

    model = YOLO(model_name)
    aid = 0
    for i in range(0, len(images), 16):
        batch = images[i:i + 16]
        res = model([os.path.join(pkg, "images", im["file_name"]) for im in batch], imgsz=args.imgsz, conf=args.conf, verbose=False)
        for im, rr in zip(batch, res):
            for xyxy, c, cls in zip(rr.boxes.xyxy.tolist(), rr.boxes.conf.tolist(), rr.boxes.cls.tolist()):
                x1, y1, x2, y2 = xyxy
                aid += 1
                anns.append({"id": aid, "image_id": im["id"], "category_id": int(cls) + 1,
                             "bbox": [round(x1, 1), round(y1, 1), round(x2 - x1, 1), round(y2 - y1, 1)],
                             "area": round((x2 - x1) * (y2 - y1), 1), "iscrowd": 0, "score": round(float(c), 3)})
    write_json_atomic(os.path.join(pkg, "annotations", "instances_default.json"),
                      {"images": images, "annotations": anns, "categories": cats})
    write_json_atomic(os.path.join(pkg, "prelabel_meta.json"),
                      {"model": os.path.abspath(model_name) if os.path.isfile(model_name) else model_name, "conf": args.conf,
                       "images": len(images), "boxes": len(anns), "pool": os.path.abspath(pool_dir)})
    task_name = f"sdc-field-{time.strftime('%Y%m%d-%H%M%S')}"
    push = push_cvat(pkg, names, task_name)
    task = {"task": "人工标注任务", "task_name": task_name, "images": len(images), "prelabel_boxes": len(anns),
            "package": os.path.abspath(pkg), "returned_path": os.path.join(ret_dir, "instances_default.json"), "status": "sent_to_cvat" if push.get("pushed") else "package_ready", **push,
            "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_json_atomic(os.path.join(args.out_dir, "task.json"), task)
    readme = f"""# 人工标注说明（{task_name}）

共 {len(images)} 张回流图片，已带 {len(anns)} 个模型预标注框（conf ≥ {args.conf}），按不确定性从高到低排列。

## 标注
{'- 已自动推送到 CVAT：' + push['task_url'] if push.get('pushed') else '- CVAT 未自动推送（' + push.get('reason', '') + '）。手工导入：CVAT → 新建任务 → 标签用 COCO 80 类 → 上传 package/images/ → Actions → Upload annotations → 格式 COCO 1.0 → 选 package/annotations/instances_default.json'}
- 规则：修正错框、删除误检、补画漏检；类别只能用 COCO 80 类；看不清的目标不标。

## 导回
标注完成后：CVAT → Actions → Export task dataset → 格式 COCO 1.0（不含图片也可）→ 解压，
把其中的 annotations/instances_default.json 放到：

    {ret_dir}/instances_default.json

然后在控制台运行「人工标注导回 + 一致性质检」。
"""
    open(os.path.join(args.out_dir, "README_标注说明.md"), "w", encoding="utf-8").write(readme)
    os.makedirs(ret_dir, exist_ok=True)
    print(f"标注包：{len(images)} 张、预标注 {len(anns)} 框 → {pkg}")
    print("CVAT：" + (push.get("task_url") or push.get("reason", "")))


if __name__ == "__main__":
    main()
