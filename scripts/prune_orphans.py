#!/usr/bin/env python3
"""清理孤儿记录：作业定义已删除（不在 jobs.js 里）的运行记录与数据资产。

为什么要停服务：server.js 把运行状态放在内存里，运行中修改 state.json 会在下一次保存时被覆盖。
用法（先 Ctrl+C 停掉 node server.js）：
    python3 scripts/prune_orphans.py            # 只列出，不改
    python3 scripts/prune_orphans.py --apply    # 备份后删除记录（资产文件移到备份目录，不直接删）
"""
import argparse
import glob
import json
import os
import re
import shutil
import socket
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")


def server_running(port=8400):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    job_ids = set(re.findall(r'^\s*id:\s*"([\w.\-]+)"', open(os.path.join(ROOT, "jobs.js"), encoding="utf-8").read(), re.M))
    if len(job_ids) < 10:
        raise SystemExit(f"只从 jobs.js 解析到 {len(job_ids)} 个作业，疑似解析失败，停止")
    state_p = os.path.join(DATA, "state.json")
    db = os.path.join(DATA, "state.db")
    if os.path.isfile(db):
        import sqlite3

        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        state = {"runs": [json.loads(r[0]) for r in con.execute("SELECT doc FROM runs ORDER BY seq")]}
        con.close()
    else:
        state = json.load(open(state_p, encoding="utf-8"))
    orphan_runs = [r for r in state.get("runs", []) if r.get("jobId") not in job_ids]
    asset_files = sorted(glob.glob(os.path.join(DATA, "projects", "*", "assets.json")))
    orphan_assets = {}
    for p in asset_files:
        doc = json.load(open(p, encoding="utf-8"))
        orphan_assets[p] = [a for a in doc.get("assets", []) if a.get("node") not in job_ids]

    print(f"作业定义 {len(job_ids)} 个")
    print(f"孤儿运行 {len(orphan_runs)} 条：" + ", ".join(f"{r['jobId']}/{r['runId']}" for r in orphan_runs))
    for p, lst in orphan_assets.items():
        if lst:
            print(f"孤儿资产 {os.path.relpath(p, ROOT)}：" + ", ".join(f"{a['node']} v{a.get('version')}" for a in lst))
    if not args.apply:
        print("（只列出；加 --apply 执行）")
        return
    if server_running():
        raise SystemExit("服务还在运行（127.0.0.1:8400 有监听）：先 Ctrl+C 停掉 node server.js，再执行 --apply")

    bk = os.path.join(DATA, "code-backups", "prune-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(bk, exist_ok=True)
    shutil.copy2(state_p, os.path.join(bk, "state.json"))
    state["runs"] = [r for r in state["runs"] if r.get("jobId") in job_ids]
    json.dump(state, open(state_p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    db = os.path.join(DATA, "state.db")
    if os.path.isfile(db):  # SQLite 主存储同步删除
        import sqlite3

        shutil.copy2(db, os.path.join(bk, "state.db"))
        con = sqlite3.connect(db)
        con.executemany("DELETE FROM runs WHERE run_id = ?", [(r["runId"],) for r in orphan_runs])
        con.commit()
        con.close()
    for p, lst in orphan_assets.items():
        if not lst:
            continue
        proj = os.path.basename(os.path.dirname(p))
        shutil.copy2(p, os.path.join(bk, f"{proj}-assets.json"))
        doc = json.load(open(p, encoding="utf-8"))
        doc["assets"] = [a for a in doc.get("assets", []) if a.get("node") in job_ids]
        json.dump(doc, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        for a in lst:
            src = os.path.join(ROOT, a.get("path", ""))
            vdir = os.path.dirname(src) if os.path.isfile(src) else src
            if a.get("path") and os.path.exists(vdir):
                dst = os.path.join(bk, "assets", os.path.relpath(vdir, DATA))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if not os.path.exists(dst):
                    shutil.move(vdir, dst)
    for r in orphan_runs:
        for ext in (".log", ".patch", ".lineage.json"):
            f = os.path.join(DATA, "runs", r["runId"] + ext)
            if os.path.isfile(f):
                os.makedirs(os.path.join(bk, "runs"), exist_ok=True)
                shutil.move(f, os.path.join(bk, "runs", os.path.basename(f)))
    print(f"已清理；备份在 {os.path.relpath(bk, ROOT)}（要恢复就把文件拷回去）")


if __name__ == "__main__":
    main()
