#!/usr/bin/env python3
"""闭环产物入湖（marts 层）：把一次门禁所判定的评测、切片/域偏移、门禁结论，以及坏例台账、难例池、需求单、轮次看板
写成 Iceberg 表，供 Trino/BI 查询与 dbt 断言。

输入（全部是资产版本，不读实时目录）：
- --gate-dir：eval.regression 版本目录（regression.json 里记录了它判定的 metrics/slices/shift/requirement 快照路径）
- --ledger-dir / --mining-file / --rounds-dir：可选，默认取最新版本

幂等：每张表按自己的业务键「先删后写」（评测按 metrics_sha1、门禁按 gate_key、难例池按 mining_key、需求单按 req_key；
台账与轮次是累积快照，整表替换）。重复执行同一组输入，表内容不变。
"""
import argparse
import hashlib
import json
import os
import sys
import time

from _common import normalize_input_dirs, write_json_atomic
from _lake import LOOP_DDL, loop_ddl_sql, spark_sql, sql_str, trino_query


def load(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def load_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    except (OSError, ValueError, TypeError):
        pass
    return out


def sha_of(path):
    try:
        return hashlib.sha1(open(path, "rb").read()).hexdigest()[:16]
    except (OSError, TypeError):
        return ""


def resolve_input(arg, fname, what):
    """平台把资产解析成「文件」或「目录」都可能：两种都接受。
    显式给了参数却找不到文件 → 直接失败（exit 2），不允许静默跳过（那会让运行显示成功但表没写）。"""
    if not arg:
        return ""
    cand = arg if os.path.isfile(arg) else os.path.join(arg, fname)
    if not os.path.isfile(cand):
        print(f"{what} 输入找不到 {fname}：{arg}（既不是该文件，目录里也没有）——拒绝静默跳过")
        sys.exit(2)
    return cand


def table_cols_live(table):
    try:
        return [r[0] for r in trino_query(f"SELECT column_name FROM iceberg.information_schema.columns WHERE table_schema='marts' AND table_name='{table}'")]
    except Exception:  # noqa: BLE001
        return []


def cols_of(table):
    return [c.strip().split(" ")[0] for c in LOOP_DDL[table].split(",")]


def types_of(table):
    return [c.strip().split(" ")[1] for c in LOOP_DDL[table].split(",")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate-dir", required=True)
    ap.add_argument("--ledger-dir", default="")
    ap.add_argument("--mining-file", default="", help="mine.hard 版本里的 hard_pool.jsonl（同目录还有 random_pool.jsonl 与 mining_report.json）")
    ap.add_argument("--rounds-dir", default="")
    ap.add_argument("--out", required=True)
    args = normalize_input_dirs(ap.parse_args(), names=["gate_dir"])

    t0 = time.time()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    ledger_file = resolve_input(args.ledger_dir, "ledger.jsonl", "坏例台账")
    rounds_file = resolve_input(args.rounds_dir, "rounds.json", "闭环轮次")
    mining_file = resolve_input(args.mining_file, "hard_pool.jsonl", "难例挖掘")
    gate = load(os.path.join(args.gate_dir, "regression.json"))
    if not gate or not gate.get("metrics_sha1"):
        print("门禁结果缺失或早于版本绑定（没有 metrics_sha1），无法确定入湖口径")
        sys.exit(2)
    msha = gate["metrics_sha1"]
    metrics = load(gate.get("metrics")) or {}
    slices = load(gate.get("slices")) if gate.get("slices") else None
    shift = load(gate.get("shift")) if gate.get("shift") else None
    req_path = gate.get("requirement") or ""
    req = load(req_path) if req_path else None
    gate_key = os.environ.get("SDC_LINEAGE") and (load(os.environ["SDC_LINEAGE"]) or {})
    gate_key = next((i.get("runId") for i in (gate_key or {}).get("inputs", []) if i.get("key") == "gate"), None) or sha_of(os.path.join(args.gate_dir, "regression.json"))

    tables, deletes = {}, []
    ft = next((r for r in metrics.get("results", []) if r.get("label") == "fine_tuned"), {})
    bl = next((r for r in metrics.get("results", []) if r.get("label") == "pretrained"), {})
    ci = ((metrics.get("delta_ci") or {}).get("mAP50") or {}).get("delta") or [None, None]
    base = metrics.get("baseline") or {"kind": "pretrained", "weights": bl.get("weights")}
    tables["eval_runs"] = [{
        "metrics_sha1": msha, "eval_run": (metrics.get("inputs") or {}).get("run_id", ""), "dataset": metrics.get("dataset"),
        "weights": ft.get("weights"), "baseline_kind": base.get("kind"), "baseline_weights": base.get("weights"),
        "images": metrics.get("images"), "map50_ft": ft.get("mAP50"), "map50_bl": bl.get("mAP50"),
        "delta": (metrics.get("delta") or {}).get("mAP50"), "ci_lo": ci[0], "ci_hi": ci[1],
        "ci_method": ((metrics.get("delta_ci") or {}).get("delta") or {}).get("method"), "imgsz": metrics.get("imgsz"), "loaded_at": now,
    }]
    deletes.append(("eval_runs", f"metrics_sha1 = {sql_str(msha)}"))
    srows = []
    for src_name, doc in (("slice", slices), ("shift", shift)):
        for r in (doc or {}).get("slices") or []:
            c = r.get("delta_ci") or [None, None]
            srows.append({"metrics_sha1": msha, "slice": r.get("slice"), "source": src_name, "rule": r.get("rule"),
                          "n_img": r.get("n_img"), "n_gt": r.get("n_gt"), "map50_ft": r.get("mAP50_ft"), "map50_bl": r.get("mAP50_pt"),
                          "delta": r.get("delta"), "ci_lo": c[0], "ci_hi": c[1], "insufficient": bool(r.get("insufficient")), "loaded_at": now})
    if srows:
        tables["eval_slices"] = srows
        deletes.append(("eval_slices", f"metrics_sha1 = {sql_str(msha)}"))
    tables["gate_decisions"] = [{
        "metrics_sha1": msha, "gate_key": gate_key, "target_slice": gate.get("target_slice"), "passed": bool(gate.get("passed")),
        "failed_rules": ",".join(r.get("rule") for r in gate.get("rules", []) if not r.get("passed") and not r.get("skipped")),
        "baseline_kind": (gate.get("baseline") or {}).get("kind"), "loaded_at": now,
    }]
    deletes.append(("gate_decisions", f"gate_key = {sql_str(gate_key)}"))

    empty = []
    legacy_rounds = 0
    if ledger_file:
        led = load_jsonl(ledger_file)
        if not led:
            empty.append("badcase_ledger")
        if led:
            tables["badcase_ledger"] = [{
                "image_id": r.get("image_id"), "file_name": r.get("file_name"), "hits": r.get("hits"), "missed": r.get("missed"),
                "fp": r.get("fp"), "confused": r.get("confused"), "worst_class": r.get("worst_class"),
                "slices": ",".join(r.get("slices") or []), "first_seen": r.get("first_seen"), "last_seen": r.get("last_seen"), "loaded_at": now,
            } for r in led]
            deletes.append(("badcase_ledger", "true"))
    if mining_file:
        mdir = os.path.dirname(mining_file)
        mrep = load(os.path.join(mdir, "mining_report.json")) or {}
        mkey = sha_of(mining_file)
        tgt = ((mrep.get("requirement") or {}).get("target_slice")) or None
        hx = []
        for pool, fn in (("hard", "hard_pool.jsonl"), ("random", "random_pool.jsonl")):
            for r in load_jsonl(os.path.join(mdir, fn)):
                hx.append({"mining_key": mkey, "pool": pool, "image_id": r.get("image_id"), "file_name": r.get("file_name"),
                           "strategy": r.get("strategy"), "n_gt": r.get("n_gt"), "degrade_kind": (r.get("degrade") or {}).get("kind"),
                           "target_slice": tgt, "loaded_at": now})
        if hx:
            tables["hard_examples"] = hx
            deletes.append(("hard_examples", f"mining_key = {sql_str(mkey)}"))
    if req:
        rk = sha_of(req_path)
        b = req.get("baseline") or {}
        bc = b.get("delta_ci") or [None, None]
        tables["requirements"] = [{
            "req_key": rk, "target_slice": req.get("target_slice"), "target_from": req.get("target_from"), "target_rule": req.get("target_rule"),
            "need_items": req.get("need_items"), "related_badcases": req.get("related_badcases"), "baseline_delta": b.get("delta"),
            "baseline_ci_lo": bc[0], "baseline_ci_hi": bc[1], "source_slices": req.get("source_slices"), "loaded_at": now,
        }]
        deletes.append(("requirements", f"req_key = {sql_str(rk)}"))
    if rounds_file:
        rd_all = (load(rounds_file) or {}).get("rounds") or []
        # 与 loop_rounds.py 同口径：没有 key 的是第三档前的旧记录（重复记录、旧 bootstrap CI），不入湖
        rd = [r for r in rd_all if r.get("key")]
        legacy_rounds = len(rd_all) - len(rd)
        if not rd_all:
            empty.append("rounds")
        else:
            # 全量覆盖：即使本版有效轮次为 0，也写一张空表，清掉旧口径残留
            out = []
            for r in rd:
                ev, ts, td = r.get("eval") or {}, r.get("target_slice") or {}, r.get("train_dataset") or {}
                c1, c2 = ev.get("delta_ci") or [None, None], ts.get("delta_ci") or [None, None]
                out.append({"round": r.get("round"), "round_key": r.get("key"), "train_label": td.get("label"), "train_images": td.get("images"),
                            "added": td.get("added"), "baseline_kind": (r.get("baseline") or {}).get("kind"), "delta": ev.get("delta"),
                            "ci_lo": c1[0], "ci_hi": c1[1], "target_slice": ts.get("slice"), "target_delta": ts.get("delta"),
                            "target_ci_lo": c2[0], "target_ci_hi": c2[1], "gate_passed": (r.get("gate") or {}).get("passed"),
                            "experiment_key": (r.get("experiment") or {}).get("key"), "replica_count": int(r.get("replica_count") or 0),
                            "replicas_consistent": r.get("replicas_consistent"), "loaded_at": now})
            tables["rounds"] = out
            deletes.append(("rounds", "true"))

    files, sql = [], [loop_ddl_sql()]
    # 轮次表新增实验口径列（已存在的表补列；列已存在时 Spark 报错，逐条单独执行并忽略「已存在」）
    live_cols = [c.lower() for c in table_cols_live("rounds")]
    if live_cols:  # 表已存在（旧口径）才补列；新湖仓由上面的 DDL 直接建出完整列
        missing = [f"{col} {ty}" for col, ty in (("experiment_key", "string"), ("replica_count", "int"), ("replicas_consistent", "boolean")) if col not in live_cols]
        if missing:
            print(f"  轮次表补列：{', '.join(missing)}")
            spark_sql(f"ALTER TABLE demo.marts.rounds ADD COLUMNS ({', '.join(missing)});", name="sdc_alter_rounds", timeout=300)
    for t, rows in tables.items():
        if not rows:
            continue
        local = f"/tmp/sdc_loop_{t}.jsonl"
        cols = cols_of(t)
        with open(local, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({c: r.get(c) for c in cols}, ensure_ascii=False) + "\n")
        files.append((local, local))
    for t, cond in deletes:
        if t in tables:
            sql.append(f"DELETE FROM demo.marts.{t} WHERE {cond};")
    for t in tables:
        if not tables[t]:
            continue
        sel = ", ".join(f"CAST({c} AS {ty}) AS {c}" for c, ty in zip(cols_of(t), types_of(t)))
        sql.append(f"CREATE OR REPLACE TEMPORARY VIEW sdc_loop_{t} USING json OPTIONS (path '/tmp/sdc_loop_{t}.jsonl');")
        # 显式列名：表结构演进（补列在表尾）后也不会按位置错列
        sql.append(f"INSERT INTO demo.marts.{t} ({', '.join(cols_of(t))}) SELECT {sel} FROM sdc_loop_{t};")
    print(f"写入 marts：{', '.join(f'{t}={len(r)}' for t, r in tables.items())}")
    if legacy_rounds:
        print(f"  轮次看板里有 {legacy_rounds} 条旧口径记录（无评测指纹，第三档前生成）：不入湖；重跑 loop.rounds 生成新口径轮次")
    spark_sql("\n".join(sql), files=files, name="sdc_loop")

    verify = []
    keys = {"eval_runs": f"metrics_sha1 = {sql_str(msha)}", "eval_slices": f"metrics_sha1 = {sql_str(msha)}",
            "gate_decisions": f"gate_key = {sql_str(gate_key)}"}
    # 按版本键删写的表按键回查；全量覆盖的表（台账、轮次）按全表回查
    keys.update({t: cond for t, cond in deletes if cond != "true" and t not in keys})
    for t, rows in tables.items():
        cond = keys.get(t)
        n = trino_query(f"SELECT count(*) FROM iceberg.marts.{t}" + (f" WHERE {cond}" if cond else ""))[0][0]
        total = trino_query(f"SELECT count(*) FROM iceberg.marts.{t}")[0][0]
        verify.append({"table": f"iceberg.marts.{t}", "written": len(rows), "rows": int(n), "rowsTotal": int(total), "ok": int(n) == len(rows)})
    # ── 对账（#3）：marts 里读回的关键数字 vs 报告（产物文件）里的数字，逐字段比对，不一致即失败 ──
    recon = []

    def _cmp(table, field, expect, got, tol=1e-6):
        if expect is None and got is None:
            ok = True
        elif expect is None or got is None:
            ok = False
        elif isinstance(expect, bool) or isinstance(got, bool):
            ok = bool(expect) == bool(got)
        elif isinstance(expect, (int, float)) and isinstance(got, (int, float)):
            ok = abs(float(expect) - float(got)) <= tol
        else:
            ok = str(expect) == str(got)
        recon.append({"table": table, "field": field, "report": expect, "marts": got, "ok": ok})

    er = tables["eval_runs"][0]
    got = trino_query(f"SELECT map50_ft, map50_bl, delta, ci_lo, ci_hi, images FROM iceberg.marts.eval_runs WHERE metrics_sha1 = {sql_str(msha)}")
    g = got[0] if got else [None] * 6
    for k, v in zip(["map50_ft", "map50_bl", "delta", "ci_lo", "ci_hi", "images"], g):
        _cmp("eval_runs", k, er.get(k), v)
    gd = tables["gate_decisions"][0]
    got = trino_query(f"SELECT passed, failed_rules, target_slice FROM iceberg.marts.gate_decisions WHERE gate_key = {sql_str(gate_key)}")
    g = got[0] if got else [None] * 3
    for k, v in zip(["passed", "failed_rules", "target_slice"], g):
        _cmp("gate_decisions", k, gd.get(k), v)
    if "eval_slices" in tables:
        got = {r[0]: r[1:] for r in trino_query(f"SELECT slice, delta, ci_lo, ci_hi, n_img FROM iceberg.marts.eval_slices WHERE metrics_sha1 = {sql_str(msha)}")}
        for r in tables["eval_slices"]:
            gv = got.get(r["slice"], [None] * 4)
            for k, v in zip(["delta", "ci_lo", "ci_hi", "n_img"], gv):
                _cmp("eval_slices", f"{r['slice']}.{k}", r.get(k), v)
    if "rounds" in tables and tables["rounds"]:
        last = max(tables["rounds"], key=lambda r: r.get("round") or 0)
        got = trino_query(f"SELECT delta, gate_passed, target_slice FROM iceberg.marts.rounds WHERE round = {int(last['round'])}")
        g = got[0] if got else [None] * 3
        for k, v in zip(["delta", "gate_passed", "target_slice"], g):
            _cmp("rounds", f"round{last['round']}.{k}", last.get(k), v)
    recon_bad = [x for x in recon if not x["ok"]]
    print(f"  对账：{len(recon)} 个字段，{len(recon) - len(recon_bad)} 一致，{len(recon_bad)} 不一致")
    for x in recon_bad[:10]:
        print(f"    ✗ {x['table']}.{x['field']}：报告 {x['report']} vs marts {x['marts']}")
    bad = [v for v in verify if not v["ok"]]
    report = {"task": "闭环产物入湖（marts）", "generatedAt": now, "metrics_sha1": msha, "gate_key": gate_key,
              "reconcile": {"fields": len(recon), "mismatches": recon_bad, "ok": not recon_bad},
              "inputs": {"ledger": ledger_file or None, "mining": mining_file or None, "rounds": rounds_file or None},
              "emptyInputs": empty, "legacyRoundsSkipped": legacy_rounds, "tables": verify, "elapsedMs": int((time.time() - t0) * 1000)}
    write_json_atomic(args.out, report)
    for t in empty:
        print(f"  注意：{t} 的输入文件存在但为空，本次未写该表")
    for v in verify:
        print(f"  {v['table']:34s} 写入 {v['written']:5d} · 回查 {v['rows']:5d}（全表 {v['rowsTotal']}）{'' if v['ok'] else '  ✗ 不一致'}")
    if bad:
        raise SystemExit(f"Trino 回查不一致：{', '.join(v['table'] for v in bad)}")
    if recon_bad:
        raise SystemExit(f"报告与 marts 对账不一致：{len(recon_bad)} 个字段（见上）")
    print(f"写入 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
