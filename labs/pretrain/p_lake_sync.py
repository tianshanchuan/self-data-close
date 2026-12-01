"""把各步骤的本地产物写入 Iceberg，供 DBeaver 分析和 dbt 断言使用（不重新计算，只搬运结果）。

每一步对应的表（都在 iceberg.pretrain 下）：
  1  docs_raw、heldout_val             2  docs_filtered        3  docs_dedup        4  docs_scored
  5  mix_cards、mix_shares、mix_docs    6  decontam_report、decontam_docs        7  ablation_runs、ablation_compare
只写本地已经有产物的步骤；所有表合成一次 spark-sql 写完（JVM 只启动一次）。正文 text 不进表。

运行：python labs/pretrain/p_lake_sync.py              （所有已完成的步骤）
      python labs/pretrain/p_lake_sync.py --steps 5,6   （只同步指定步骤）
"""
import argparse
import glob
import json
import os

import pandas as pd

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--steps", default="1,2,3,4,5,6,7")
args = ap.parse_args()
want = {int(s) for s in args.steps.split(",")}  # 集合推导式："1,5" → {1, 5}
items = []  # 待写入的 (DataFrame, 表名, 分区列)
has = lambda step: bool(glob.glob(os.path.join(E.STEP[step], "docs-*.parquet")))  # 这一步有没有本地产物
meta = lambda step: E.read_docs(step).drop(columns="text")  # 读这一步的全部分片，去掉正文
empty = lambda **cols: pd.DataFrame({k: pd.Series(dtype=v) for k, v in cols.items()})  # 带类型的空表：没有数据时也能建出列类型正确的 Iceberg 表

if 1 in want and has("01_raw"):
    items.append((meta("01_raw"), "pretrain.docs_raw", None))
    items.append((pd.read_parquet(os.path.join(E.STEP["01_raw"], "heldout_val.parquet")).drop(columns="text"), "pretrain.heldout_val", None))
for n, step, table in ((2, "02_filtered", "docs_filtered"), (3, "03_dedup", "docs_dedup"), (4, "04_scored", "docs_scored")):  # 第 2–4 步结构相同，循环处理
    if n in want and has(step):
        items.append((meta(step), f"pretrain.{table}", None))

if 5 in want:
    cards, shares, docs = [], [], []
    for p in sorted(glob.glob(os.path.join(E.STEP["05_mix"], "*", "card.json"))):  # 每个方案目录下一张数据卡片
        c = json.load(open(p, encoding="utf-8"))
        cards.append({k: c.get(k) for k in ("recipe", "description", "tokens", "docs", "seed", "tokenizer", "doc_ids_sha1")})
        tgt = c.get("mix_target") or {}  # 旧版卡片没有目标比例时为空，dbt 会把它报成违规
        for b, actual in (c.get("mix_actual") or {}).items():  # 只有分档配比方案才有实际配比
            shares.append({"recipe": c["recipe"], "bucket": b, "target": tgt.get(b), "actual": float(actual)})
        docs.append(pd.read_parquet(os.path.join(os.path.dirname(p), "doc_ids.parquet")).assign(recipe=c["recipe"]))  # assign 新增一列方案名
    if cards:
        items.append((pd.DataFrame(cards), "pretrain.mix_cards", None))
        items.append((pd.DataFrame(shares).astype({"target": "float64"}) if shares else empty(recipe="string", bucket="string", target="float64", actual="float64"), "pretrain.mix_shares", None))
        items.append((pd.concat(docs, ignore_index=True)[["recipe", "doc_id"]], "pretrain.mix_docs", ["recipe"]))

if 6 in want:
    reps, hits = [], []
    for p in sorted(glob.glob(os.path.join(E.STEP["06_decontam"], "*_report.json"))):
        r = json.load(open(p, encoding="utf-8"))
        for ev, cnt in r["by_eval"].items():  # 每个评测集一行
            reps.append({"recipe": r["recipe"], "ngram": r["ngram"], "criterion": r.get("criterion", "hits"), "threshold": float(r.get("threshold", 0)),
                         "docs": r["docs"], "eval_name": ev, "contaminated_docs": int(cnt)})  # get 给旧版报告默认值
        try:
            h = pd.read_csv(p.replace("_report.json", "_contaminated.csv"))
        except (FileNotFoundError, pd.errors.EmptyDataError):  # 没有污染文档时 csv 可能是空文件
            h = pd.DataFrame()
        if "coverage" in h and len(h):  # 覆盖率口径：每篇污染文档一行；只有表头的空 csv 读出来各列都是 object，拼进去会让数值列变成字符串，所以跳过
            hits.append(h[["doc_id", "eval_name", "shared", "cov_target", "cov_train", "coverage"]].assign(recipe=r["recipe"])
                        .astype({"doc_id": "string", "eval_name": "string", "shared": "int64", "cov_target": "float64", "cov_train": "float64", "coverage": "float64"}))  # 显式指定类型，Iceberg 里数值列才是数值
    if reps:
        items.append((pd.DataFrame(reps), "pretrain.decontam_report", None))
        items.append((pd.concat(hits, ignore_index=True)[["recipe", "doc_id", "eval_name", "shared", "cov_target", "cov_train", "coverage"]] if hits
                      else empty(recipe="string", doc_id="string", eval_name="string", shared="int64", cov_target="float64", cov_train="float64", coverage="float64"),
                      "pretrain.decontam_docs", None))

if 7 in want:
    runs = []
    for p in sorted(glob.glob(os.path.join(E.STEP["07_ablation"], "*", "result.json"))):
        r = json.load(open(p))
        a = r["args"]  # 训练时的命令行参数
        runs.append({"recipe": r["recipe"], "seed": r["seed"], "params_m": r["params_M"], "steps": a["steps"], "batch": a["batch"], "ctx": a["ctx"],
                     "layers": a["layers"], "dim": a["dim"], "heads": a["heads"], "lr": a["lr"], "tokens_seen": r["tokens_seen"],
                     "final_val_loss": float(sum(r["final_val_losses"]) / len(r["final_val_losses"])),
                     "data_fingerprint": r["data_card"]["doc_ids_sha1"], "elapsed_s": r["elapsed_s"],
                     "config_key": f'{a["steps"]}-{a["batch"]}-{a["ctx"]}-{a["layers"]}-{a["dim"]}-{a["heads"]}-{a["lr"]}'})  # 训练配置指纹：所有方案必须相同，对比才公平
    if runs:
        items.append((pd.DataFrame(runs), "pretrain.ablation_runs", None))
    cmp = os.path.join(E.STEP["07_ablation"], "compare.json")
    if os.path.isfile(cmp):
        items.append((pd.DataFrame(json.load(open(cmp, encoding="utf-8"))), "pretrain.ablation_compare", None))

if not items:
    raise SystemExit("没有可同步的产物：先运行对应步骤")
print("将写入：" + "、".join(t for _, t, _ in items), flush=True)
E.to_iceberg_many(items)
