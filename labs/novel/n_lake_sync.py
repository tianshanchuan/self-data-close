#!/usr/bin/env python3
"""把小说闭环的 parquet/jsonl 产物同步到 Iceberg（工作台方案第八节：账本要能用 SQL 查）。

- 章节、事件段、账本、实体、事件、SFT 样本、陷阱题格数、CPT 打包清单都写进 iceberg.novel.<表名>。
- 表结构与 labs/novel/dbt/models/sources.yml 一致，dbt 断言读这些表。
- 依赖 labs/surround/lab_env（唯一允许 import 的其他实验模块），需要湖仓栈在跑（docker compose）。
- 不入库的东西：CPT 的 .bin token 流（训练要 memmap 随机读，入库反而慢）、模型权重（只记路径与 sha256）。

用法：
  python n_lake_sync.py --filtered 04_filtered --ledger-dir 05_ledger --sft-dir 07_sft_build \
      --mix-dir 06_cpt_mix/series [--dry-run]
"""
import argparse
import glob
import json
import os

import pandas as pd

import n_env as E

SCHEMA = "novel"


def load_chapters(d):
    ch = pd.read_parquet(os.path.join(d, "chapters.parquet"))
    cols = ["book_id", "chapter_idx", "role", "dup_flag", "keep", "n_chars", "sha256"]
    return ch[[c for c in cols if c in ch.columns]].copy()


def load_segments(d):
    s = pd.read_parquet(os.path.join(d, "segments.parquet"))
    return s[["book_id", "seg_idx", "chapter_idx", "n_tokens", "role"]].copy()


def load_ledger(d):
    led = pd.read_parquet(os.path.join(d, "ledger.parquet"))
    keep = ["fact_id", "book_id", "entity_id", "field", "value", "item", "item_status", "other_entity_id",
            "valid_from_seg", "valid_to_seg", "evidence_seg", "evidence_quote", "agree", "uncertain",
            "unresolved", "role"]
    led = led[[c for c in keep if c in led.columns]].copy()
    for c in ("item", "item_status", "other_entity_id", "valid_to_seg"):
        if c in led.columns:
            led[c] = led[c].astype("string")
    return led


def load_entities(d):
    ent = pd.read_parquet(os.path.join(d, "entities.parquet"))
    out = pd.DataFrame({
        "book_id": ent.book_id,
        "entity_id": ent.entity_id,
        "canonical_name": ent.canonical_name,
        "type": ent.type,
        "n_aliases": ent.aliases.apply(lambda x: len(list(x)) if x is not None else 0),
        "n_unresolved": ent.unresolved_mentions.apply(lambda x: len(list(x)) if x is not None else 0),
    })
    return out


def load_events(d):
    ev = pd.read_parquet(os.path.join(d, "events.parquet"))
    ev = ev.copy()
    for c in ("old_value", "new_value"):
        if c in ev.columns:
            ev[c] = ev[c].astype("string")
    return ev


def load_sft(d):
    rows = []
    for name in ("train", "dev", "test_trap", "test_natural", "ood_trap"):
        p = os.path.join(d, f"{name}.jsonl")
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            meta = r.get("meta") or {}
            cell = meta.get("cell") or {}
            rows.append({"sample_id": r["sample_id"], "split": r["split"], "book_id": r["book_id"],
                         "seg_idx": int(r["seg_idx"]), "mode": r["mode"], "kind": r["kind"],
                         "cell_type": cell.get("type"), "cell_dist": cell.get("dist"),
                         "max_evidence_seg_in_prompt": int(meta.get("max_evidence_seg_in_prompt", -1))})
    df = pd.DataFrame(rows)
    for c in ("cell_type", "cell_dist"):
        if c in df.columns:
            df[c] = df[c].astype("string")
    return df


def load_cells(d):
    p = os.path.join(d, "cell_counts.json")
    if not os.path.exists(p):
        return pd.DataFrame(columns=["split", "cell_type", "cell_dist", "n"])
    cc = json.load(open(p, encoding="utf-8"))
    rows = [{"split": s, "cell_type": t, "cell_dist": dist, "n": n}
            for s, by_type in cc.items() for t, by_dist in by_type.items() for dist, n in by_dist.items()]
    return pd.DataFrame(rows)


def load_books(manifest):
    """书级角色表：工作台方案第八节第 1 条断言的对象是「每本书恰有一个角色」，不是每章。

    列名用 book_group 而不是 group：group 是 Trino 的保留字，裸用会报语法错误。
    """
    if not manifest or not os.path.exists(manifest):
        return pd.DataFrame(columns=["book_id", "book_group", "n_chapters"])
    man = json.load(open(manifest, encoding="utf-8"))
    return pd.DataFrame([{"book_id": b["book_id"], "book_group": b["group"], "n_chapters": int(b["n_chapters"])}
                         for b in man["books"]])


def load_mix(d):
    rows = []
    for mf in sorted(glob.glob(os.path.join(d, "manifest.json"))):
        m = json.load(open(mf, encoding="utf-8"))
        for f in m["files"]:
            rows.append({"recipe": m["recipe"], "name": f["name"], "n_windows": int(f["n_windows"]),
                         "n_tokens": int(f["n_tokens"]), "sha256": f["sha256"], "ctx": int(m["ctx"]),
                         "achieved_ratio": float(m.get("achieved_ratio") or 0.0),
                         "replay_cycles": int((m.get("replay") or {}).get("replay_cycles") or 0),
                         "split_manifest_sha256": m.get("split_manifest_sha256")})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--filtered", default=E.STEP["04_filtered"], help="n4 的产出目录（含 chapters.parquet）")
    ap.add_argument("--ledger-dir", default=E.STEP["05_ledger"], help="n5 的产出目录")
    ap.add_argument("--sft-dir", default=E.STEP["07_sft_build"], help="n7 的产出目录")
    ap.add_argument("--mix-dir", default=os.path.join(E.STEP["06_cpt_mix"], "series"), help="n6 的产出目录")
    ap.add_argument("--manifest", default=os.path.join(E.STEP["02_holdout"], "split_manifest.json"),
                    help="n2 的角色冻结清单（写 books 表）")
    ap.add_argument("--dry-run", action="store_true", help="只统计行数，不连湖仓（没有 docker 时用）")
    a = ap.parse_args()
    print("n_lake_sync 参数：" + json.dumps(vars(a), ensure_ascii=False))

    items = [
        (load_books(a.manifest), f"{SCHEMA}.books", ["book_group"]),
        (load_chapters(a.filtered), f"{SCHEMA}.chapters", ["book_id"]),
        (load_segments(a.ledger_dir), f"{SCHEMA}.segments", ["book_id"]),
        (load_ledger(a.ledger_dir), f"{SCHEMA}.ledger", ["book_id"]),
        (load_entities(a.ledger_dir), f"{SCHEMA}.entities", ["book_id"]),
        (load_events(a.ledger_dir), f"{SCHEMA}.events", ["book_id"]),
        (load_sft(a.sft_dir), f"{SCHEMA}.sft_samples", ["split"]),
        (load_cells(a.sft_dir), f"{SCHEMA}.cells", ["split"]),
        (load_mix(a.mix_dir), f"{SCHEMA}.cpt_mix", ["recipe"]),
    ]
    items = [it for it in items if len(it[0])]
    for df, table, _ in items:
        print(f"  {table}: {len(df)} 行")
    if a.dry_run:
        print("dry-run：没有写入湖仓。去掉 --dry-run 才会连 docker 里的 spark-iceberg。")
        return
    if not E.lake_ready():
        raise E.Exit2("湖仓不可用：先启动 docker compose 的 lakehouse 栈（Trino 127.0.0.1:8090）")
    E.to_iceberg_many(items)
    print(f"已写入 Iceberg {len(items)} 张表（schema={SCHEMA}），可用 Trino 查询 iceberg.novel.*")


if __name__ == "__main__":
    main()
