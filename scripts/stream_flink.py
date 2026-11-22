#!/usr/bin/env python3
"""Apache Flink 聚合作业：通过 docker compose 起 Flink 集群，用 sql-client 非交互提交 Flink SQL。

Flink SQL 程序在 streaming/flink/jobs/jobs.sql（可在线编辑），事件条数由本脚本注入
（要求 SQL 里保留 `'number-of-rows' = 'N'` 这一行，渲染失败会直接报错而不是静默跑默认值）。
首次运行会拉取 apache/flink 镜像；集群常驻，停止用 `docker compose -f streaming/flink/docker-compose.yml down`。
"""
import argparse
import json
import os
import re
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE = os.path.join(ROOT, "streaming", "flink", "docker-compose.yml")
JOBS_DIR = os.path.join(ROOT, "streaming", "flink", "jobs")
SQL_SRC = os.path.join(JOBS_DIR, "jobs.sql")
SQL_RENDERED = os.path.join(JOBS_DIR, "jobs_rendered.sql")
CONTAINER = "sdc-flink-jobmanager"


def run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"命令超时（{timeout}s）：{' '.join(cmd[:4])} …")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="flink_report.json")
    ap.add_argument("--rows", type=int, default=400)
    args = ap.parse_args()

    t0 = time.time()
    r = run(["docker", "info"], timeout=30)
    if r.returncode != 0:
        raise SystemExit("Docker 不可用：请先启动 Docker/Colima（dataclose start.sh）后重试。")

    # 渲染 SQL：只替换滚动窗口秒数
    with open(SQL_SRC, encoding="utf-8") as f:
        sql = f.read()
    sql = re.sub(r"'number-of-rows' = '\d+'", f"'number-of-rows' = '{args.rows}'", sql, count=1)
    if f"'number-of-rows' = '{args.rows}'" not in sql:
        raise SystemExit(
            "jobs.sql 里没有可注入的 `'number-of-rows' = 'N'` 行（别删掉它或改写法，"
            "否则事件条数参数无效）。请先在「作业代码」页恢复或修正 jobs.sql。"
        )
    with open(SQL_RENDERED, "w", encoding="utf-8") as f:
        f.write(sql)
    print(f"Flink SQL 已渲染：{args.rows} 条事件 → {SQL_RENDERED}")

    # 起集群（首次会拉镜像，可能数分钟）
    print("docker compose up -d …")
    up = run(["docker", "compose", "-f", COMPOSE, "up", "-d"], timeout=900)
    if up.returncode != 0:
        raise SystemExit(f"Flink 集群启动失败：\n{(up.stderr or up.stdout)[-2000:]}")

    # 等 JobManager REST 就绪（比 flink --version 更能说明集群可用）
    ready = False
    for _ in range(90):
        chk = run(["docker", "exec", CONTAINER, "bash", "-lc", "curl -sf http://localhost:8081/overview"], timeout=30)
        if chk.returncode == 0 and '"taskmanagers"' in (chk.stdout or ""):
            ready = True
            break
        time.sleep(2)
    if not ready:
        raise SystemExit("Flink JobManager 未就绪（镜像拉取失败或集群启动超时）。")

    # 清掉上一次的结果目录，保证输出就是本次作业的（删不掉就警告，不阻塞）
    rm = run(["docker", "exec", CONTAINER, "bash", "-lc", "rm -rf /opt/flink/jobs/out/sensor_counts"], timeout=30)
    if rm.returncode != 0:
        print(f"[warn] 清理旧结果失败：{(rm.stderr or '')[-200:]}")

    # 非交互提交 SQL
    print("提交 Flink SQL（sql-client -f）…")
    submit = run(["docker", "exec", CONTAINER, "./bin/sql-client.sh", "-f", "/opt/flink/jobs/jobs_rendered.sql"], timeout=600)
    out = (submit.stdout or "") + (submit.stderr or "")
    # sql-client -f 对语句级错误仍返回 0，必须解析输出判断
    sql_error = "[ERROR]" in out or "Could not execute SQL statement" in out
    ok = submit.returncode == 0 and not sql_error
    print(out[-3000:])

    # 等 filesystem sink 落盘（批作业需要几秒；最多等 60s）
    for _ in range(60):
        ls = run(["docker", "exec", CONTAINER, "bash", "-lc", "ls /opt/flink/jobs/out/sensor_counts 2>/dev/null | head -1"], timeout=30)
        if ls.stdout.strip():
            break
        time.sleep(1)

    # 把窗口结果复制回宿主机，便于预览
    out_dir = os.path.join(os.path.dirname(os.path.abspath(args.out)), "sensor_counts")
    import shutil

    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    cp = run(["docker", "cp", f"{CONTAINER}:/opt/flink/jobs/out/sensor_counts/.", out_dir], timeout=120)
    copied = sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []

    report = {
        "task": "Apache Flink 流式窗口聚合（Flink SQL）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ok": ok,
        "rows": args.rows,
        "sqlFile": os.path.relpath(SQL_RENDERED, ROOT),
        "resultFiles": copied[:20],
        "resultCopied": cp.returncode == 0,
        "outputTail": out[-3000:],
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"报告已写入 {args.out}（{report['elapsedMs']}ms，resultCopied={report['resultCopied']}）")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
