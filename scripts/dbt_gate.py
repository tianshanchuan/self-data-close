#!/usr/bin/env python3
"""数据质量门禁：对 Iceberg 表跑 dbt tests，按用例解析结果写门禁报告。

两种模式：
- 门禁（默认）：跑全部启用的用例；通过条件（B2）：dbt 退出码 0、实际执行断言数 > 0、ERROR=0、SKIP=0；
- 单条（--select <用例>）：只跑指定用例，用于用例管理页的「单独执行」与新增用例的试跑；不作为门禁。

每次运行用独立的 target 目录（--target-path，按运行号），不再共用 dbt/target，避免并发覆盖 run_results.json。
报告记录：每条用例的结果与失败样本、用例集版本（suite_version）、停用清单、门禁作用域、湖内数据集版本。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402,F401  加载 .env（dbt profiles 读 TRINO_*）
import _dbt_cases as cases_lib  # noqa: E402


def lake_versions():
    try:
        from _lake import trino_query
        rows = trino_query("SELECT dataset_node, dataset_version, count(*) FROM iceberg.raw.dataset_images GROUP BY 1, 2 ORDER BY 1, 2")
        return [{"node": r[0], "version": int(r[1]), "images": int(r[2])} for r in rows]
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def sample_failures(compiled, limit):
    """失败样本：在 Trino 上直接执行编译后的断言 SQL（断言 SQL 返回的行 = 违规行），取前 limit 行。"""
    if not compiled or limit <= 0:
        return None
    try:
        from _lake import trino_query
        sql = compiled.strip().rstrip(";")
        return trino_query(f"SELECT * FROM ({sql}) AS t LIMIT {int(limit)}")
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scope", choices=["version", "all"], default="version", help="version=只断言所选数据集版本（数据集表）+ 全部 marts；all=整个湖仓")
    ap.add_argument("--dataset-dir", default="", help="scope=version 时：要断言的数据集版本目录（由平台的输入解析给出）")
    ap.add_argument("--select", default="", help="单条模式：只跑这个用例（用例名）")
    ap.add_argument("--target-path", default="", help="dbt 编译与结果目录（默认按 SDC_RUN_ID 隔离）")
    ap.add_argument("--samples", type=int, default=20, help="失败用例取的违规样本行数")
    args = ap.parse_args()

    t0 = time.time()
    run_id = os.environ.get("SDC_RUN_ID", "") or f"local-{int(t0)}"
    target = args.target_path or os.path.join(cases_lib.ROOT, "data", "runs", run_id, "dbt")
    os.makedirs(target, exist_ok=True)
    cmd = ["dbt", "test", "--project-dir", args.project_dir, "--profiles-dir", args.project_dir, "--no-version-check", "--target-path", target]
    scope = {"mode": "all"}
    if args.scope == "version":
        node, ver = None, None
        if args.dataset_dir:
            from _lake import dataset_identity

            node, ver = dataset_identity(args.dataset_dir)
        if node and node != "live" and ver:
            cmd += ["--vars", json.dumps({"ds_node": node, "ds_version": int(ver)})]
            scope = {"mode": "version", "node": node, "version": int(ver)}
            print(f"门禁作用域：数据集表（含列级断言）只断言 {node} v{ver}；marts 闭环表断言全部")
        else:
            print("门禁作用域：没有给出数据集版本，按整个湖仓断言")

    catalog = cases_lib.all_cases()
    excluded, illegal = cases_lib.exclude_args(catalog)
    mode = "single" if args.select else "gate"
    if args.select:
        if not cases_lib.NAME_RE.match(args.select) and not re.match(r"^[\w.]+$", args.select):
            raise SystemExit(f"用例名不合法：{args.select}")
        cmd += ["--select", args.select]
        print(f"单条执行：{args.select}")
    elif excluded:
        cmd += ["--exclude", *excluded]
        print(f"停用的用例（不参与本次门禁）：{'、'.join(excluded)}")
    if illegal:
        print(f"⚠ 停用清单里有内置用例（不允许停用，已忽略，照常执行）：{'、'.join(illegal)}")

    print("运行：", " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise SystemExit("找不到 dbt 命令：当前环境的 PATH 里没有 dbt。控制台运行作业时会先加载 dataclose/env.sh；"
                         "在终端手动运行时请先执行 source <dataclose>/env.sh")
    out = proc.stdout + proc.stderr
    tail = "\n".join([l for l in out.strip().splitlines() if l.strip()][-12:])
    print(tail)

    def load(name):
        try:
            return json.load(open(os.path.join(target, name), encoding="utf-8"))
        except (OSError, ValueError):
            return None

    manifest = load("manifest.json")
    rr = load("run_results.json")
    results = cases_lib.parse_results(rr, manifest)
    # 用例版本以 manifest 为准（含 generic 用例），回填到每条结果
    catalog = cases_lib.all_cases(manifest)
    by_id = {c["id"]: c for c in catalog}
    for r in results:
        c = by_id.get(r["id"]) or {}
        r["version"] = c.get("version")
        r["origin"] = c.get("origin")
        r["kind"] = c.get("kind")
        r["targets"] = c.get("targets")
        if r["status"] in ("fail", "error", "warn"):
            r["samples"] = sample_failures(r.get("compiled"), args.samples)

    m = re.search(r"Done\.\s*PASS=(\d+)\s+WARN=(\d+)\s+ERROR=(\d+)(?:\s+SKIP=(\d+))?", out)
    cnt = {k: sum(1 for r in results if r["status"] == k) for k in ("pass", "warn", "fail", "error", "skipped")}
    reasons = []
    if results:
        passed, warn, err, skip = cnt["pass"], cnt["warn"], cnt["fail"] + cnt["error"], cnt["skipped"]
    elif m:
        passed, warn, err, skip = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0)
    else:
        passed = warn = skip = 0
        err = 1
        reasons.append("没有解析到 dbt 结果（run_results.json 缺失、也没有 Done 汇总行：dbt 未正常执行）")
    total = passed + warn + err
    if proc.returncode != 0:
        reasons.append(f"dbt 退出码 {proc.returncode}")
    if total == 0:
        reasons.append("实际执行的断言数为 0（表不存在、模型被跳过或选择器为空）")
    if err:
        bad = [r["id"] for r in results if r["status"] in ("fail", "error")]
        reasons.append(f"{err} 条断言错误" + (f"：{'、'.join(bad[:8])}" if bad else ""))
    if skip:
        reasons.append(f"{skip} 条断言被跳过（SKIP 等于没检查，门禁不放行）")
    ok = proc.returncode == 0 and (bool(results) or bool(m)) and total > 0 and err == 0 and skip == 0
    report = {
        "task": "数据质量门禁（dbt tests）" if mode == "gate" else f"dbt 单条用例：{args.select}",
        "mode": mode,
        "select": args.select or None,
        "passed": ok,
        "pass": passed,
        "warn": warn,
        "error": err,
        "skip": skip,
        "assertions": total,
        "failReasons": reasons,
        "exitCode": proc.returncode,
        "scope": scope,
        "suiteVersion": cases_lib.suite_version(catalog),
        "cases": results,
        "disabled": [{"id": c["id"], **(c.get("disabled") or {})} for c in catalog if not c.get("enabled", True) and c["origin"] == "custom"],
        "illegalDisabled": illegal,
        "lakeVersions": lake_versions(),
        "elapsedMs": int((time.time() - t0) * 1000),
        "targetPath": os.path.relpath(target, cases_lib.ROOT),
        "detail": tail,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"{'门禁' if mode == 'gate' else '单条'}：{'通过' if ok else '失败'}（断言 {total}：PASS={passed} WARN={warn} ERROR={err} SKIP={skip}；用例集版本 {report['suiteVersion']}）"
          + ("" if ok else "；原因：" + "；".join(reasons)))
    print(f"写入 {args.out}（{report['elapsedMs']}ms）")
    if not ok:
        # C1：与发布门禁同一约定——退出码 3 = 运行本身成功、判定不通过（结果照常入账）；dbt 没跑起来才是 1
        sys.exit(3 if (results or m) else 1)


if __name__ == "__main__":
    main()
