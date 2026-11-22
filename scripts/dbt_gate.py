#!/usr/bin/env python3
"""数据质量门禁：对 Iceberg 表跑 dbt tests（not_null / unique），解析结果写门禁报告。"""
import argparse
import json
import sys
import os
import re
import subprocess
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    t0 = time.time()
    cmd = ["dbt", "test", "--project-dir", args.project_dir, "--profiles-dir", args.project_dir, "--no-version-check"]
    print("运行：", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    tail = "\n".join([l for l in out.strip().splitlines() if l.strip()][-12:])
    print(tail)

    m = re.search(r"Done\.\s*PASS=(\d+)\s+WARN=(\d+)\s+ERROR=(\d+)", out)
    if m:
        passed, warn, err = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        passed = len(re.findall(r"\bPASS\b", out))
        err = len(re.findall(r"\bERROR\b", out)) + (0 if proc.returncode == 0 else 1)
        warn = len(re.findall(r"\bWARN\b", out))
    report = {
        "task": "数据质量门禁（dbt tests）",
        "passed": err == 0,
        "pass": passed,
        "warn": warn,
        "error": err,
        "exitCode": proc.returncode,
        "elapsedMs": int((time.time() - t0) * 1000),
        "detail": tail,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"门禁：{'通过' if report['passed'] else '失败'}（PASS={passed} WARN={warn} ERROR={err}）")
    print(f"写入 {args.out}（{report['elapsedMs']}ms）")
    if not report["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
