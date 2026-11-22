#!/usr/bin/env python3
"""公开网页语料切片：FineWeb（datasets-server 行接口，轻量，无需整片下载）或 WikiText 兜底。
输出 jsonl + 盘点清单（文档数、字符数、来源分布、去重率）。
"""
import argparse
import json
import os
import re
import time
import urllib.request

ENDPOINT = "https://datasets-server.huggingface.co/rows"


def http_json(url, proxy, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "self-data-close/1.0"})
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        opener = urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as r:
        return json.load(r)


def fetch_fineweb(limit, proxy):
    rows = []
    offset = 0
    while len(rows) < limit:
        url = f"{ENDPOINT}?dataset=HuggingFaceFW%2Ffineweb&config=sample-10BT&split=train&offset={offset}&length=100"
        data = http_json(url, proxy)
        for r in data.get("rows", []):
            row = r.get("row", {})
            rows.append(
                {
                    "id": row.get("id", f"fineweb-{len(rows)}"),
                    "text": row.get("text", ""),
                    "url": row.get("url", ""),
                    "dump": row.get("dump", ""),
                }
            )
            if len(rows) >= limit:
                break
        offset += 100
    return rows


def fetch_wikitext(limit):
    from datasets import load_dataset

    ds = load_dataset("wikitext", "wikitext-2-raw-v1", split="train")
    rows = []
    for r in ds:
        t = (r.get("text") or "").strip()
        if len(t) < 50:
            continue
        rows.append({"id": f"wikitext-{len(rows)}", "text": t, "url": "wikitext-2-raw-v1", "dump": "wikitext"})
        if len(rows) >= limit:
            break
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="fineweb", choices=["fineweb", "wikitext"])
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--out", required=True)
    ap.add_argument("--inventory", required=True)
    args = ap.parse_args()

    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    t0 = time.time()
    print(f"来源：{args.source}，目标 {args.limit} 条；代理：{proxy or '直连'}")
    if args.source == "fineweb":
        try:
            rows = fetch_fineweb(args.limit, None)
        except Exception as e:  # noqa: BLE001
            print(f"直连失败（{e.__class__.__name__}），尝试代理 …")
            if not proxy:
                raise SystemExit("无法直连 datasets-server，请设置 HTTPS_PROXY 或改用 --source wikitext")
            rows = fetch_fineweb(args.limit, proxy)
    else:
        rows = fetch_wikitext(args.limit)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    texts = [r["text"] for r in rows]
    uniq = len(set(texts))
    avg = sum(len(t) for t in texts) / max(1, len(texts))
    dumps = {}
    for r in rows:
        dumps[r.get("dump", "?")] = dumps.get(r.get("dump", "?"), 0) + 1
    inv = {
        "source": args.source,
        "docs": len(rows),
        "chars": sum(len(t) for t in texts),
        "avg_chars": round(avg, 1),
        "exact_duplicates": len(rows) - uniq,
        "dump_top": dict(sorted(dumps.items(), key=lambda x: -x[1])[:5]),
        "elapsedMs": int((time.time() - t0) * 1000),
        "license": "FineWeb: ODC-By 1.0 / WikiText: CC BY-SA",
    }
    with open(args.inventory, "w", encoding="utf-8") as f:
        json.dump(inv, f, ensure_ascii=False, indent=2)
    print(f"写入 {len(rows)} 条（{inv['chars']} 字符，平均 {avg:.0f}，精确重复 {inv['exact_duplicates']} 条）")
    print(f"盘点：{args.inventory}（{inv['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
