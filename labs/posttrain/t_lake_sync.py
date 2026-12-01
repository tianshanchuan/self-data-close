"""把后训练练习各步的产物同步到 Iceberg（Trino 里是 iceberg.posttrain.*），给 dbt 断言、DBeaver 分析和报告用。

  1  convs_raw、heldout、eval_prompts           2  convs_filtered          3  convs_dedup
  4  convs_scored                                5  select_cards、select_convs
  6  decontam_report、decontam_convs             7  sft_runs、sft_compare    8  loop_gaps、loop_extra
  9  pref_pairs
正文（messages、prompt、response）不入湖，只同步元数据和指标；需要看正文时回本地 parquet 按 conv_id 查。

运行：python labs/posttrain/t_lake_sync.py --steps 1,2,3
"""
import argparse
import glob
import json
import os

import pandas as pd

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--steps", default="1,2,3,4,5,6,7,8,9")
args = ap.parse_args()
want = {int(s) for s in args.steps.split(",")}
items = []
TEXT = ["messages", "prompt", "response"]
meta = lambda df: df.drop(columns=[c for c in TEXT if c in df.columns])  # 去掉正文列
empty = lambda **cols: pd.DataFrame({k: pd.Series(dtype=v) for k, v in cols.items()})  # 带类型的空表
ok = lambda step, name="convs.parquet": os.path.isfile(E.path(step, name))

if 1 in want and ok("01_raw"):
    items += [(meta(E.read("01_raw")), "posttrain.convs_raw", None),
              (meta(E.read("01_raw", "heldout.parquet")), "posttrain.heldout", None),
              (E.read("01_raw", "evals.parquet").drop(columns=["prompt", "meta"]).assign(prompt_sha1=[E.sha1(E.norm(p)) for p in E.read("01_raw", "evals.parquet").prompt]), "posttrain.eval_prompts", None)]
for n, step, table in ((2, "02_filtered", "convs_filtered"), (3, "03_dedup", "convs_dedup"), (4, "04_scored", "convs_scored")):
    if n in want and ok(step):
        items.append((meta(E.read(step)), f"posttrain.{table}", None))

if 5 in want:
    cards, convs = [], []
    for p in sorted(glob.glob(os.path.join(E.STEP["05_select"], "*", "card.json"))):
        c = json.load(open(p, encoding="utf-8"))
        cards.append({k: c[k] for k in ("recipe", "description", "convs", "seed", "conv_ids_sha1", "mean_rm", "mean_complexity", "topics", "resp_chars_median")} | {"source_share": json.dumps(c["source_share"])})  # | 合并两个字典
        convs.append(pd.read_parquet(os.path.join(os.path.dirname(p), "conv_ids.parquet")).assign(recipe=c["recipe"]))
    if cards:
        items += [(pd.DataFrame(cards), "posttrain.select_cards", None),
                  (pd.concat(convs, ignore_index=True)[["recipe", "conv_id"]], "posttrain.select_convs", ["recipe"])]

if 6 in want:
    reps, hits = [], []
    for p in sorted(glob.glob(os.path.join(E.STEP["06_decontam"], "*_report.json"))):
        r = json.load(open(p, encoding="utf-8"))
        reps += [{"recipe": r["recipe"], "ngram": r["ngram"], "criterion": r["criterion"], "threshold": float(r["threshold"]), "convs": r["convs"], "eval_name": k, "contaminated": int(v)} for k, v in r["by_eval"].items()]
        h = pd.read_csv(p.replace("_report.json", "_contaminated.csv"))
        if len(h):  # 只有表头的空文件读出来列类型不对，跳过
            hits.append(h.assign(recipe=r["recipe"]).astype({"conv_id": "string", "eval_name": "string", "target_idx": "int64", "shared": "int64", "coverage": "float64", "exact": "bool"}))
    if reps:
        items += [(pd.DataFrame(reps), "posttrain.decontam_report", None),
                  (pd.concat(hits, ignore_index=True)[["recipe", "conv_id", "eval_name", "target_idx", "shared", "coverage", "exact"]] if hits else
                   empty(recipe="string", conv_id="string", eval_name="string", target_idx="int64", shared="int64", coverage="float64", exact="bool"), "posttrain.decontam_convs", None)]

if 7 in want:
    runs = []
    for p in sorted(glob.glob(os.path.join(E.STEP["07_sft"], "*", "result.json"))):
        r = json.load(open(p, encoding="utf-8"))
        a = r["args"]
        runs.append({"run": os.path.basename(os.path.dirname(p)), "recipe": r["recipe"], "seed": r["seed"], "split": r.get("split", "test"), "eval_only": bool(a.get("eval_only")),
                     "steps": a["steps"], "batch": a["batch"], "accum": a["accum"], "lr": a["lr"], "rank": a["rank"], "max_len": a["max_len"],
                     "config_key": f'{a["steps"]}-{a["batch"]}-{a["accum"]}-{a["lr"]}-{a["rank"]}-{a["max_len"]}',  # 训练配置指纹：所有方案必须相同
                     "data_fingerprint": (r.get("data_card") or {}).get("conv_ids_sha1"), "base_model": r["base_model"], "rm_eval_model": r["rm_eval_model"],
                     "rm_eval_mean": r["rm_eval_mean"], "ifeval_acc": r["ifeval_acc"], "resp_len_median": r["resp_len_median"], "n_test": r["n_test"], "elapsed_s": r["elapsed_s"]})
    if runs:
        items.append((pd.DataFrame(runs).astype({"data_fingerprint": "string", "ifeval_acc": "float64"}), "posttrain.sft_runs", None))
    cmp = os.path.join(E.STEP["07_sft"], "compare.json")
    if os.path.isfile(cmp):
        items.append((pd.DataFrame(json.load(open(cmp, encoding="utf-8"))).astype({"convs": "float64"}), "posttrain.sft_compare", None))

if 8 in want and os.path.isfile(os.path.join(E.STEP["08_loop"], "gaps.csv")):
    items += [(pd.read_csv(os.path.join(E.STEP["08_loop"], "gaps.csv")), "posttrain.loop_gaps", None),
              (meta(pd.read_parquet(os.path.join(E.STEP["08_loop"], "extra.parquet")))[["conv_id", "topic", "rm_score", "rm_pct", "sim_to_bad"]], "posttrain.loop_extra", None)]

if 9 in want and os.path.isfile(os.path.join(E.STEP["09_pref"], "pairs.parquet")):
    items.append((pd.read_parquet(os.path.join(E.STEP["09_pref"], "pairs.parquet")).drop(columns=["prompt"]), "posttrain.pref_pairs", None))

if not items:
    raise SystemExit("没有可同步的产物：先运行对应步骤")
print("将写入：" + "、".join(t for _, t, _ in items), flush=True)
E.to_iceberg_many(items)
