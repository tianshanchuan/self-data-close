#!/usr/bin/env python3
"""初始化演示表：通过 Trino 在 Iceberg warehouse 里建 demo 表并写入几条示例数据。"""
import json
import os
import sys
import urllib.request

TRINO = os.environ.get("TRINO_URL", "http://127.0.0.1:8090")
USER = os.environ.get("TRINO_USER", "admin")


def run(sql, show=False):
    req = urllib.request.Request(
        TRINO + "/v1/statement",
        data=sql.encode("utf-8"),
        headers={"X-Trino-User": USER, "Content-Type": "text/plain"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    rows = []
    cols = []
    while True:
        if data.get("columns") and not cols:
            cols = data["columns"]
        if data.get("data"):
            rows.extend(data["data"])
        if data.get("error"):
            raise SystemExit(f"查询失败：{data['error'].get('message')}")
        nxt = data.get("nextUri")
        if not nxt:
            break
        with urllib.request.urlopen(urllib.request.Request(nxt, headers={"X-Trino-User": USER}), timeout=60) as r:
            data = json.load(r)
    if show:
        print(f"SQL：{sql}")
        if cols:
            print("  列：" + " | ".join(c["name"] for c in cols))
            for row in rows[:10]:
                print("  " + " | ".join("NULL" if v is None else str(v) for v in row))
        else:
            print("  完成")
    return cols, rows


def main():
    steps = [
        "CREATE SCHEMA IF NOT EXISTS iceberg.warehouse",
        "DROP TABLE IF EXISTS iceberg.warehouse.demo",
        "CREATE TABLE iceberg.warehouse.demo (id bigint, name varchar, stage varchar)",
        "INSERT INTO iceberg.warehouse.demo VALUES "
        "(1,'采集与摄取','collect'),(2,'挖掘筛选','quality'),(3,'训练集构建','dataset'),"
        "(4,'评测与仿真','sim'),(5,'监控回流','loop')",
    ]
    for sql in steps:
        run(sql)
    cols, rows = run("SELECT * FROM iceberg.warehouse.demo ORDER BY id", show=True)
    print(f"演示表就绪：iceberg.warehouse.demo（{len(rows)} 行），可在 SQL 工作台查询。")


if __name__ == "__main__":
    main()
