#!/usr/bin/env python3
"""COCO 数据下载与盘点：val2017 图片 + 标注（幂等，已在则跳过），写盘点清单。"""
import argparse
import json
import os
import shutil
import time
import urllib.request
import zipfile

URLS = {
    "val2017.zip": "http://images.cocodataset.org/zips/val2017.zip",
    "annotations_trainval2017.zip": "http://images.cocodataset.org/annotations/annotations_trainval2017.zip",
}


def remove_file(path):
    """删除半截文件；权限不足时尝试改名，仍不行则给出明确指引（而不是裸 PermissionError）。"""
    if not os.path.exists(path):
        return
    try:
        os.remove(path)
        return
    except PermissionError:
        alt = f"{path}.corrupt-{int(time.time())}"
        try:
            os.replace(path, alt)
            print(f"  无法删除，已重命名为：{os.path.basename(alt)}")
        except PermissionError:
            raise SystemExit(
                f"无法删除损坏文件 {path}（Operation not permitted）。\n"
                f"请手动删除该文件后重试，或让服务器进程拥有该目录的写权限。"
            )


def download(url, dst):
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}) if proxy else urllib.request.BaseHandler()
    )
    tmp = dst + ".part"
    have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
    req = urllib.request.Request(url)
    if have > 0:
        req.add_header("Range", f"bytes={have}-")
    with opener.open(req, timeout=120) as r:
        total = int(r.headers.get("Content-Length") or 0)
        mode = "ab" if have > 0 and getattr(r, "status", 200) == 206 else "wb"
        got = have if mode == "ab" else 0
        last_mark = -1
        with open(tmp, mode) as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                mark = got // (64 << 20)
                if mark > last_mark:
                    last_mark = mark
                    print(f"  下载 {os.path.basename(dst)}：{got / 1024 / 1024:.1f} MB", flush=True)
    os.replace(tmp, dst)
    print(f"  下载完成 {os.path.basename(dst)}：{got / 1024 / 1024:.1f} MB", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco-dir", required=True)
    ap.add_argument("--out", required=True, help="盘点清单 JSON")
    args = ap.parse_args()

    t0 = time.time()
    os.makedirs(args.coco_dir, exist_ok=True)
    for name, url in URLS.items():
        dst = os.path.join(args.coco_dir, name)
        if os.path.exists(dst):
            # 校验已有 zip，避免半成品被误用
            try:
                with zipfile.ZipFile(dst) as z:
                    if z.testzip() is None:
                        target = "val2017" if name == "val2017.zip" else "annotations"
                        if os.path.isdir(os.path.join(args.coco_dir, target)):
                            print(f"已存在且校验通过，跳过：{name}")
                            continue
                        print(f"zip 完整但缺少解压目录 {target}/，补解压：{name}")
            except zipfile.BadZipFile:
                pass
            if os.path.exists(dst):
                remove_file(dst)
        print(f"下载 {name} …")
        download(url, dst)
        target = "val2017" if name == "val2017.zip" else "annotations"
        if not os.path.isdir(os.path.join(args.coco_dir, target)):
            with zipfile.ZipFile(dst) as z:
                z.extractall(args.coco_dir)
            print(f"  解压到 {target}/")

    img_dir = os.path.join(args.coco_dir, "val2017")
    ann = os.path.join(args.coco_dir, "annotations", "instances_val2017.json")
    images = [f for f in os.listdir(img_dir) if f.endswith(".jpg")] if os.path.isdir(img_dir) else []
    meta = json.load(open(ann, encoding="utf-8"))
    inv = {
        "source": "COCO val2017",
        "license": "标注 CC BY 4.0；图像版权归原 Flickr 作者",
        "images": len(images),
        "annotations": len(meta.get("annotations", [])),
        "categories": len(meta.get("categories", [])),
        "dir": args.coco_dir,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    json.dump(inv, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"盘点：{len(images)} 张图 / {inv['annotations']} 个标注 / {inv['categories']} 类 → {args.out}")


if __name__ == "__main__":
    main()
