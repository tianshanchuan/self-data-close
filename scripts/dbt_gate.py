#!/usr/bin/env python3
"""数据质量门禁：对 Iceberg 表跑 dbt tests，解析结果写门禁报告。

通过条件（B2）：dbt 退出码 0、解析到 Done 汇总、实际执行断言数 > 0、ERROR=0。
任何一条不满足都判失败——「一条断言都没跑」不能算通过。
报告同时记录门禁时刻湖里有哪些数据集版本（门禁对象是整个湖仓）。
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


def lake_versions():
    try:
        from _lake import trino_query
        rows = trino_query("SELECT dataset_node, dataset_version, count(*) FROM iceberg.raw.dataset_images GROUP BY 1, 2 ORDER BY 1, 2")
        return [{"node": r[0], "version": int(r[1]), "images": int(r[2])} for r in rows]
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scope", choices=["version", "all"], default="version", help="version=只断言所选数据集版本（数据集表）+ 全部 marts；all=整个湖仓")
    ap.add_argument("--dataset-dir", default="", help="scope=version 时：要断言的数据集版本目录（由平台的输入解析给出）")
    args = ap.parse_args()

    t0 = time.time()
    cmd = ["dbt", "test", "--project-dir", args.project_dir, "--profiles-dir", args.project_dir, "--no-version-check"]
    scope = {"mode": "all"}
    if args.scope == "version":
        node, ver = None, None
        if args.dataset_dir:
            from _lake import dataset_identity

            node, ver = dataset_identity(args.dataset_dir)
        if node and node != "live" and ver:
            cmd += ["--vars", json.dumps({"ds_node": node, "ds_version": int(ver)})]
            scope = {"mode": "version", "node": node, "version": int(ver)}
            print(f"门禁作用域：数据集表只断言 {node} v{ver}；marts 闭环表断言全部")
        else:
            print("门禁作用域：没有给出数据集版本，按整个湖仓断言")
    print("运行：", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    tail = "\n".join([l for l in out.strip().splitlines() if l.strip()][-12:])
    print(tail)

    m = re.search(r"Done\.\s*PASS=(\d+)\s+WARN=(\d+)\s+ERROR=(\d+)(?:\s+SKIP=(\d+))?", out)
    reasons = []
    if m:
        passed, warn, err = int(m.group(1)), int(m.group(2)), int(m.group(3))
        skip = int(m.group(4) or 0)
    else:
        passed = warn = skip = 0
        err = 1
        reasons.append("没有解析到 dbt 的 Done 汇总行（dbt 未正常执行）")
    total = passed + warn + err
    if proc.returncode != 0:
        reasons.append(f"dbt 退出码 {proc.returncode}")
    if total == 0:
        reasons.append("实际执行的断言数为 0（表不存在、模型被跳过或选择器为空）")
    if err:
        reasons.append(f"{err} 条断言错误")
    if skip:
        reasons.append(f"{skip} 条断言被跳过（SKIP 等于没检查，门禁不放行）")
    ok = proc.returncode == 0 and bool(m) and total > 0 and err == 0 and skip == 0
    report = {
        "task": "数据质量门禁（dbt tests）",
        "passed": ok,
        "pass": passed,
        "warn": warn,
        "error": err,
        "skip": skip,
        "assertions": total,
        "failReasons": reasons,
        "exitCode": proc.returncode,
        "scope": scope,
        "lakeVersions": lake_versions(),
        "elapsedMs": int((time.time() - t0) * 1000),
        "detail": tail,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"门禁：{'通过' if ok else '失败'}（断言 {total}：PASS={passed} WARN={warn} ERROR={err} SKIP={skip}）" + ("" if ok else "；原因：" + "；".join(reasons)))
    print(f"写入 {args.out}（{report['elapsedMs']}ms）")
    if not ok:
        # C1：与发布门禁同一约定——退出码 3 = 运行本身成功、判定不通过（结果照常入账）；dbt 没跑起来才是 1
        sys.exit(3 if m else 1)


if __name__ == "__main__":
    main()
