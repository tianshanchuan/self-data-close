#!/usr/bin/env python3
"""DuckDB 查询助手：对本地文件（parquet / jsonl / json / csv）执行 SQL，返回 JSON。
用法：db_query.py --sql "SELECT ..."   或   db_query.py --file <path> [--limit 50]
"""
import argparse
import datetime
import decimal
import json
import os
import sys


def serialize(v):
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} bytes>"
    return v


def default_query(path, limit):
    ext = os.path.splitext(path)[1].lower()
    q = f"'{path}'"
    if ext == ".parquet":
        return f"SELECT * FROM read_parquet({q}) LIMIT {limit}"
    if ext in (".json", ".jsonl"):
        return f"SELECT * FROM read_json_auto({q}) LIMIT {limit}"
    if ext == ".csv":
        return f"SELECT * FROM read_csv_auto({q}) LIMIT {limit}"
    raise SystemExit(f"不支持的文件类型：{ext or '无扩展名'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sql")
    ap.add_argument("--file")
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args()

    sql = args.sql
    if not sql:
        if not args.file:
            raise SystemExit("需要 --sql 或 --file")
        sql = default_query(os.path.abspath(args.file), args.limit)

    import duckdb

    con = duckdb.connect()
    try:
        cur = con.execute(sql)
        columns = [{"name": d[0], "type": str(d[1])} for d in cur.description] if cur.description else []
        rows = cur.fetchmany(5000) if cur.description else []
        rows = [[serialize(v) for v in row] for row in rows]
        print(json.dumps({"ok": True, "columns": columns, "rows": rows}, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
