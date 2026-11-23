#!/usr/bin/env python3
"""流水线总报告：一次 DolphinScheduler 工作流实例 = 一份报告（带版本，跟实例绑定）。

输入：控制台生成的实例清单（SDC_PIPELINE_MANIFEST）——实例状态、每个节点对应的作业运行（状态 / 结论 / 可信度 /
产物版本 / 输入血缘 / 代码版本），以及同一工作流上一份报告的摘要（做对比）。
输出：report.json（页面展示、入湖）、report.md（下载）、manifest.json（原始清单，可复核）。
自检：节点齐全、运行确属本实例、版本链在实例内闭合、全实例同一代码版本。
入湖：iceberg.marts.pipeline_runs / pipeline_nodes（按实例号先删后写）；湖仓不可用时报告照出，标注未入湖。
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic  # noqa: E402

OK_STATES = {"SUCCESS"}
FAIL_STATES = {"FAILURE", "KILL", "STOP", "NEED_FAULT_TOLERANCE"}
STATE_ZH = {"SUCCESS": "成功", "FAILURE": "失败", "KILL": "已终止", "STOP": "已停止", "RUNNING_EXECUTION": "运行中",
            "SUBMITTED_SUCCESS": "已提交", "NEED_FAULT_TOLERANCE": "需容错", "DELAY_EXECUTION": "延迟", "READY_STOP": "停止中"}
VERDICT_ZH = {"pass": "通过", "warn": "关注", "fail": "不通过", "done": "仅执行", "insufficient": "数据不足", "pending": "结论中", None: "—"}
TRUST_ZH = {"trusted": "可信", "partial": "部分可信", "untrusted": "不可作结论", "none": "无数据结论", None: "—"}


RULE_ZH = {"overall-non-inferiority": "整体非劣性", "target-slice": "目标切片提升", "other-slices": "其它切片不退化", "shift": "域偏移不退化"}


def load(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def zh(x):
    if isinstance(x, dict):
        return x.get("zh") or x.get("en") or ""
    return "" if x is None else str(x)


def metric(node, label):
    for m in (node.get("metrics") or []):
        if zh(m.get("label")) == label:
            return m
    return None


def dur(a, b):
    try:
        t = lambda s: time.mktime(time.strptime(str(s)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S"))
        return int(t(b) - t(a))
    except Exception:  # noqa: BLE001
        return None


def fmt_s(s):
    if s is None:
        return "—"
    return f"{s // 60} 分 {s % 60:02d} 秒" if s >= 60 else f"{s} 秒"


def key_chain(nodes, assets_root):
    by_job = {}
    for n in nodes:
        by_job.setdefault(n.get("jobId"), []).append(n)
    first = lambda j: (by_job.get(j) or [None])[0]
    last = lambda j: (by_job.get(j) or [None])[-1]
    k = {}
    ev = first("eval.coco-map")
    if ev:
        d = metric(ev, "ΔmAP50")
        ci = metric(ev, "Δ 95% CI")
        k["delta"] = d and d.get("value")
        if ci and isinstance(ci.get("value"), str) and ".." in ci["value"]:
            lo, hi = [float(x) for x in ci["value"].split("..")]
            k["ci"] = [lo, hi]
        ft, pt = metric(ev, "微调 mAP50"), metric(ev, "预训练 mAP50")
        k["map50_ft"], k["map50_bl"] = ft and ft.get("value"), pt and pt.get("value")
    g = first("eval.regression")
    if g:
        k["gate_verdict"] = g.get("verdict")
        k["gate_passed"] = g.get("verdict") == "pass"
        k["gate_headline"] = g.get("headline")
        for a in g.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "regression.json")) if a.get("path") else None
            if j and j.get("rules"):
                k["gate_rules"] = [{"rule": x.get("rule"), "passed": x.get("passed"), "skipped": x.get("skipped"), "detail": x.get("detail")} for x in j["rules"]]
                fails = [x for x in j["rules"] if not x.get("passed") and not x.get("skipped")]
                if fails:
                    k["gate_headline"] = f"发布门禁未通过：{len(fails)} 条规则失败——" + "；".join(f"{RULE_ZH.get(x.get('rule'), x.get('rule'))}（{x.get('detail')}）" for x in fails)
                break
    for job, lab in (("eval.slices", "slices"), ("eval.shift", "shift"), ("loop.badcase-ledger", "ledger"), ("loop.requirement", "requirement")):
        n = first(job)
        if n:
            k[lab + "_headline"] = n.get("headline")
    rd = first("loop.rounds")
    if rd:
        for a in rd.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "rounds.json")) if a.get("path") else None
            if j and j.get("latest"):
                lt = j["latest"]
                k["round"] = lt.get("round")
                k["replica"] = bool(lt.get("replica"))
                k["experiment_key"] = lt.get("experiment")
                k["round_action"] = lt.get("action")
                k["experiments"] = j.get("experiments")
                break
    for job, lab in (("quality.dbt", "dbt"), ("train.yolo-ft", "train"), ("lakehouse.ingest", "ingest"), ("lakehouse.loop", "marts")):
        n = first(job) if job != "quality.dbt" else first(job)
        if n:
            k[lab + "_headline"] = n.get("headline")
    dm = last("quality.dbt")
    if dm and dm is not first("quality.dbt"):
        k["dbt_marts_headline"] = dm.get("headline")
    return k


def self_checks(man, nodes):
    checks = []
    defined = man.get("tasks") or []
    ran = [n for n in nodes if n.get("runId")]
    missing = [n["name"] for n in nodes if not n.get("runId")]
    checks.append({"id": "complete", "label": "节点齐全", "status": "ok" if not missing else ("fail" if man.get("terminal") else "warn"),
                   "detail": f"{len(ran)}/{len(defined)} 个节点有运行记录" + (f"；未执行：{'、'.join(missing)}" if missing else "")})
    inst = str(man.get("instance", {}).get("id"))
    wrong = [n["name"] for n in ran if n.get("orchInstance") and str(n["orchInstance"]) != inst]
    untagged = [n["name"] for n in ran if not n.get("orchInstance")]
    checks.append({"id": "binding", "label": "运行属于本实例", "status": "fail" if wrong else ("warn" if untagged else "ok"),
                   "detail": (f"不属于实例 #{inst}：{'、'.join(wrong)}" if wrong else
                              f"全部 {len(ran)} 个节点的运行都带实例号 #{inst}" if not untagged else
                              f"{len(untagged)} 个节点的运行没有实例标记（按调度器日志里的运行号对应，旧版节点脚本）")})
    # 版本链：节点的输入若由本流水线里的另一作业产出，必须是本实例里那次运行的产物
    run_of_job = {}
    for n in ran:
        run_of_job.setdefault(n["jobId"], set()).add(n["runId"])
    broken = []
    for n in ran:
        for i in n.get("inputs") or []:
            pj, rid = i.get("producedBy"), i.get("runId")
            if not pj or not rid or pj == n["jobId"] or i.get("role") == "prev" or pj not in run_of_job:
                continue
            if rid not in run_of_job[pj]:
                broken.append(f"{n['name']}.{i.get('key')}←{pj}（用了运行 {rid}，不是本实例的）")
    checks.append({"id": "chain", "label": "版本链在实例内闭合", "status": "fail" if broken else "ok",
                   "detail": "；".join(broken[:6]) if broken else "上游节点的产物都被下游按本实例版本使用"})
    commits = sorted({(n.get("codeVersion") or {}).get("commit") for n in ran if (n.get("codeVersion") or {}).get("commit")})
    dirty = [n["name"] for n in ran if (n.get("codeVersion") or {}).get("dirty")]
    checks.append({"id": "code", "label": "全实例同一代码版本", "status": "warn" if (len(commits) > 1 or dirty) else ("ok" if commits else "warn"),
                   "detail": (f"代码版本 {commits[0][:7]}" if len(commits) == 1 else f"实例运行期间代码变了：{'、'.join(c[:7] for c in commits)}" if commits else "运行没有代码版本记录")
                   + (f"；带未提交改动：{'、'.join(dirty)}" if dirty else "")})
    return checks


def warnings_of(nodes):
    agg = {}
    for n in nodes:
        for c in ((n.get("trust") or {}).get("checks") or []):
            if c.get("status") in ("warn", "fail"):
                a = agg.setdefault(c.get("id") or c.get("label"), {"label": c.get("label"), "status": c["status"], "nodes": [], "sample": c.get("detail")})
                if c["status"] == "fail":
                    a["status"] = "fail"
                a["nodes"].append(n["name"])
                a.setdefault("details", {})[n["name"]] = c.get("detail")
    out = sorted(agg.values(), key=lambda a: (a["status"] != "fail", -len(a["nodes"])))
    for a in out:
        a["count"] = len(a["nodes"])
    return out


def compare(cur, prev):
    if not prev:
        return None
    pk, ck = prev.get("key") or {}, cur["key"]
    rows = []
    for f, lab in (("delta", "整体 ΔmAP50"), ("map50_ft", "微调 mAP50"), ("map50_bl", "基线 mAP50")):
        a, b = pk.get(f), ck.get(f)
        rows.append({"field": lab, "prev": a, "cur": b, "change": (round(b - a, 4) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None)})
    rows.append({"field": "门禁", "prev": "通过" if pk.get("gate_passed") else "不通过" if "gate_passed" in pk else "—",
                 "cur": "通过" if ck.get("gate_passed") else "不通过" if "gate_passed" in ck else "—", "change": None})
    pw = {w["label"] for w in prev.get("warnings") or []}
    cw = {w["label"] for w in cur["warnings"]}
    same_exp = bool(ck.get("experiment_key") and ck.get("experiment_key") == pk.get("experiment_key"))
    return {"prev_instance": prev.get("instance"), "prev_run": prev.get("run"), "prev_generated": prev.get("generatedAt"), "rows": rows,
            "new_warnings": sorted(cw - pw), "cleared_warnings": sorted(pw - cw), "same_experiment": same_exp,
            "note": ("与上一次是同一组实验（同训练集、同配方、同基线）的复现：指标差异只反映训练/评测的随机性" if same_exp else
                     "与上一次是不同实验：指标差异反映数据或配方的变化" if ck.get("experiment_key") and pk.get("experiment_key") else "")}


def findings(r):
    """把各节点结论汇成「本次结论 + 下一步」：只用节点事实，不另做推断。"""
    k, out, nxt = r["key"], [], []
    if r.get("blocker"):
        out.append(f"流水线没有跑完：停在「{r['blocker']['name']}」，其后的节点没有执行，本次没有完整结论。")
        nxt.append(f"先看「{r['blocker']['name']}」的节点报告排除故障，再重跑整条工作流。")
        return {"points": out, "next": nxt}
    if k.get("delta") is not None:
        ci = k.get("ci") or [None, None]
        sig = "显著变差" if ci[1] is not None and ci[1] < 0 else "显著变好" if ci[0] is not None and ci[0] > 0 else "差异不显著"
        out.append(f"模型：微调后 mAP50 {k.get('map50_ft')}，预训练基线 {k.get('map50_bl')}，Δ={k['delta']}（95% CI [{ci[0]}, {ci[1]}]），{sig}。")
    if k.get("slices_headline"):
        out.append(f"切片：{k['slices_headline']}。")
    if k.get("shift_headline"):
        out.append(f"域偏移：{k['shift_headline']}。")
    if "gate_passed" in k:
        out.append(("门禁：通过，可进入发布。" if k["gate_passed"] else f"门禁：{k.get('gate_headline')}。不能发布。"))
    if k.get("round"):
        out.append(f"轮次：第 {k['round']} 轮，{k.get('round_action') or ''}" + ("——与已有实验结果相同，重复跑同一配方不会改变结论。" if k.get("replica") else "。"))
    if k.get("requirement_headline"):
        out.append(f"下一轮数据需求：{k['requirement_headline']}。")
    c = r["counts"]
    out.append(f"可信度：{c['trusted']} 个节点可信、{c['partial']} 个部分可信、{c['untrusted']} 个不可作结论；"
               + ("没有需要处理的可信度问题。" if not r["warnings"] else "问题集中在：" + "、".join(f"{w['label']}（{w['count']} 个节点）" for w in r["warnings"][:3]) + "。"))
    if k.get("gate_passed") is False:
        if k.get("replica"):
            nxt.append("本次是已有实验的复现，换训练配方（冻结层数 / 学习率 / 优化器）或换数据后再跑，否则结果不会变。")
        nxt.append("按需求单补数据（目标切片优先），用扩展集重跑整条流水线。")
    for w in r["warnings"]:
        if w["label"] == "方法与数据真实性":
            nxt.append("难例挖掘用了 COCO 真值：接入真实回流 + 人工标注后才能消除这条警告。")
        elif w["label"] == "代码可追溯":
            nxt.append("有节点的上游运行带未提交改动：提交代码后重跑相关上游节点。")
        elif w["label"] == "训练与评测同一数据集版本":
            nxt.append("部分上游旧评测没有核对数据集版本：重跑这些评测或从链路里换掉。")
    return {"points": out, "next": list(dict.fromkeys(nxt))}


def to_md(r):
    L = []
    inst = r["instance"]
    L.append(f"# 流水线总报告 · {r['workflow']} · 实例 #{inst.get('id')}")
    L.append("")
    L.append(f"- 生成时间：{r['generatedAt']}　报告运行：{r['run']}")
    L.append(f"- 实例：{STATE_ZH.get(inst.get('state'), inst.get('state'))}　{inst.get('startTime') or '—'} → {inst.get('endTime') or '—'}（{fmt_s(r['duration_s'])}）")
    L.append("")
    L.append("## 一、总判定")
    L.append("")
    L.append(f"**{r['verdict_zh']}** —— {r['headline']}")
    L.append("")
    c = r["counts"]
    L.append(f"节点 {c['total']} 个：成功 {c['ok']} · 失败 {c['failed']} · 未执行 {c['missing']}；可信 {c['trusted']} · 部分可信 {c['partial']} · 不可作结论 {c['untrusted']}")
    if r.get("blocker"):
        L.append("")
        L.append(f"卡点：**{r['blocker']['name']}**（{r['blocker']['jobId']}）—— {r['blocker'].get('headline') or r['blocker'].get('state')}")
    if inst.get("note"):
        L.append("")
        L.append(f"> {inst['note']}（调度器生成时状态：{STATE_ZH.get(inst.get('dsState'), inst.get('dsState'))}）")
    f = r.get("findings") or {}
    if f.get("points"):
        L.append("")
        L.append("### 本次结论")
        L.append("")
        for x in f["points"]:
            L.append(f"- {x}")
    if f.get("next"):
        L.append("")
        L.append("### 下一步")
        L.append("")
        for x in f["next"]:
            L.append(f"- {x}")
    L.append("")
    L.append("## 二、节点逐项")
    L.append("")
    L.append("| # | 节点 | 作业 | 状态 | 耗时 | 判定 | 可信度 | 关键结论 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for k, n in enumerate(r["nodes"], 1):
        L.append(f"| {k} | {n['name']} | {n['jobId']} | {STATE_ZH.get(n.get('state'), n.get('state') or '未执行')} | {fmt_s(n.get('duration_s'))} | "
                 f"{VERDICT_ZH.get(n.get('verdict'), n.get('verdict'))} | {TRUST_ZH.get(n.get('trustLevel'), n.get('trustLevel'))} | {(n.get('headline') or '—').replace('|', '/')} |")
    L.append("")
    L.append("## 三、关键指标链")
    L.append("")
    k = r["key"]
    for lab, v in (("入湖", k.get("ingest_headline")), ("dbt（数据集）", k.get("dbt_headline")), ("训练", k.get("train_headline")),
                   ("评测", f"微调 {k.get('map50_ft')} vs 基线 {k.get('map50_bl')}，Δ={k.get('delta')}，95% CI {k.get('ci')}" if k.get("delta") is not None else None),
                   ("切片", k.get("slices_headline")), ("域偏移", k.get("shift_headline")),
                   ("门禁", k.get("gate_headline")),
                   ("坏例台账", k.get("ledger_headline")), ("需求单", k.get("requirement_headline")),
                   ("轮次", (f"第 {k.get('round')} 轮 · {k.get('round_action')}" if k.get("round") else None)),
                   ("marts", k.get("marts_headline")), ("dbt（marts）", k.get("dbt_marts_headline"))):
        if v:
            L.append(f"- **{lab}**：{v}")
    L.append("")
    L.append("## 四、可信度问题汇总")
    L.append("")
    L.append("报告自检：")
    for s in r["self_checks"]:
        L.append(f"- [{ {'ok': '✓', 'warn': '!', 'fail': '✗'}[s['status']] }] {s['label']}：{s['detail']}")
    L.append("")
    if r["warnings"]:
        L.append("节点可信度问题（去重合并）：")
        L.append("")
        L.append("| 问题 | 级别 | 涉及节点 | 示例 |")
        L.append("|---|---|---|---|")
        for w in r["warnings"]:
            L.append(f"| {w['label']} | {'失败' if w['status'] == 'fail' else '警告'} | {w['count']} 个：{'、'.join(w['nodes'])} | {(w.get('sample') or '').replace('|', '/')} |")
    else:
        L.append("各节点可信度检查没有警告。")
    L.append("")
    L.append("## 五、与上一次运行对比")
    L.append("")
    cmp = r.get("compare")
    if not cmp:
        L.append("这是该工作流的第一份报告，没有可对比的上一次运行。")
    else:
        L.append(f"上一次：实例 #{cmp.get('prev_instance')}（报告 {cmp.get('prev_generated') or '—'}）")
        L.append("")
        L.append("| 指标 | 上一次 | 本次 | 变化 |")
        L.append("|---|---|---|---|")
        for row in cmp["rows"]:
            L.append(f"| {row['field']} | {row['prev'] if row['prev'] is not None else '—'} | {row['cur'] if row['cur'] is not None else '—'} | {row['change'] if row['change'] is not None else ''} |")
        L.append("")
        if cmp.get("note"):
            L.append(cmp["note"] + "。")
        L.append(f"新出现的警告：{'、'.join(cmp['new_warnings']) or '无'}；已消除的警告：{'、'.join(cmp['cleared_warnings']) or '无'}。")
    L.append("")
    L.append(f"入湖：{r['lake']['note']}")
    return "\n".join(L) + "\n"


PIPE_DDL = {
    "pipeline_runs": "instance_id string, workflow string, report_run string, state string, started_at string, ended_at string, duration_s int, "
                     "verdict string, nodes_total int, nodes_ok int, nodes_failed int, nodes_missing int, nodes_partial int, gate_passed boolean, "
                     "delta double, ci_lo double, ci_hi double, experiment_key string, replica boolean, self_fail int, warnings int, generated_at string",
    "pipeline_nodes": "instance_id string, report_run string, seq int, node string, job_id string, state string, run_id string, "
                      "verdict string, trust string, duration_s int, headline string",
}


def write_lake(r):
    try:
        from _lake import spark_sql, trino_query, sql_str  # noqa: E402
    except BaseException as e:  # noqa: BLE001
        return {"ok": False, "note": f"未入湖（湖仓模块不可用：{e}）"}
    inst = str(r["instance"].get("id"))
    k, c = r["key"], r["counts"]
    ci = k.get("ci") or [None, None]
    rows = {"pipeline_runs": [{
        "instance_id": inst, "workflow": r["workflow"], "report_run": r["run"], "state": r["instance"].get("state"),
        "started_at": r["instance"].get("startTime"), "ended_at": r["instance"].get("endTime"), "duration_s": r["duration_s"],
        "verdict": r["verdict"], "nodes_total": c["total"], "nodes_ok": c["ok"], "nodes_failed": c["failed"], "nodes_missing": c["missing"],
        "nodes_partial": c["partial"], "gate_passed": k.get("gate_passed"), "delta": k.get("delta"), "ci_lo": ci[0], "ci_hi": ci[1],
        "experiment_key": k.get("experiment_key"), "replica": k.get("replica"),
        "self_fail": sum(1 for s in r["self_checks"] if s["status"] == "fail"), "warnings": len(r["warnings"]), "generated_at": r["generatedAt"]}],
        "pipeline_nodes": [{"instance_id": inst, "report_run": r["run"], "seq": i, "node": n["name"], "job_id": n["jobId"], "state": n.get("state"),
                            "run_id": n.get("runId"), "verdict": n.get("verdict"), "trust": n.get("trustLevel"), "duration_s": n.get("duration_s"),
                            "headline": (n.get("headline") or "")[:300]} for i, n in enumerate(r["nodes"], 1)]}
    sql, files = ["CREATE SCHEMA IF NOT EXISTS demo.marts;"], []
    for t, cols in PIPE_DDL.items():
        names = [x.strip().split(" ")[0] for x in cols.split(",")]
        types = [x.strip().split(" ")[1] for x in cols.split(",")]
        local = f"/tmp/sdc_pipe_{t}_{os.getpid()}.jsonl"
        with open(local, "w", encoding="utf-8") as f:
            for row in rows[t]:
                f.write(json.dumps({n: row.get(n) for n in names}, ensure_ascii=False) + "\n")
        files.append((local, f"/tmp/sdc_pipe_{t}.jsonl"))
        sel = ", ".join(f"CAST({n} AS {ty}) AS {n}" for n, ty in zip(names, types))
        sql += [f"CREATE TABLE IF NOT EXISTS demo.marts.{t} ({cols}) USING iceberg TBLPROPERTIES ('format-version'='2');",
                f"DELETE FROM demo.marts.{t} WHERE instance_id = {sql_str(inst)};",
                f"CREATE OR REPLACE TEMPORARY VIEW sdc_pipe_{t} USING json OPTIONS (path '/tmp/sdc_pipe_{t}.jsonl');",
                f"INSERT INTO demo.marts.{t} ({', '.join(names)}) SELECT {sel} FROM sdc_pipe_{t};"]
    try:
        spark_sql("\n".join(sql), files=files, name="sdc_pipe", timeout=600)
        n1 = trino_query(f"SELECT count(*) FROM iceberg.marts.pipeline_runs WHERE instance_id = {sql_str(inst)}")[0][0]
        n2 = trino_query(f"SELECT count(*) FROM iceberg.marts.pipeline_nodes WHERE instance_id = {sql_str(inst)}")[0][0]
        ok = int(n1) == 1 and int(n2) == len(rows["pipeline_nodes"])
        return {"ok": ok, "rows": {"pipeline_runs": int(n1), "pipeline_nodes": int(n2)},
                "note": (f"已写入 iceberg.marts.pipeline_runs（1 行）与 pipeline_nodes（{n2} 行），Trino 回查一致" if ok else f"回查行数不一致：runs={n1} nodes={n2}")}
    except BaseException as e:  # noqa: BLE001  spark_sql 失败抛 SystemExit
        return {"ok": False, "note": f"未入湖：{str(e)[-300:]}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--no-lake", action="store_true")
    a = ap.parse_args()
    man = load(a.manifest)
    if not man:
        raise SystemExit(f"读不到实例清单：{a.manifest}")
    os.makedirs(a.out_dir, exist_ok=True)
    for f in ("report.json", "report.md", "manifest.json"):
        try:
            os.remove(os.path.join(a.out_dir, f))
        except OSError:
            pass
    write_json_atomic(os.path.join(a.out_dir, "manifest.json"), man)
    inst = dict(man["instance"])
    # 报告节点本身在实例里执行：生成时实例必然还是「运行中」。其余节点都已结束时，按节点结果给出实例的有效状态与结束时间，
    # 并注明这是报告节点执行时的快照（调度器里的最终状态在报告节点结束后才落定）
    if man.get("terminal") and not inst.get("endTime"):
        ends = [t.get("endTime") for t in man["tasks"] if t.get("endTime")]
        inst["dsState"] = inst.get("state")
        inst["state"] = "FAILURE" if any(t.get("state") in FAIL_STATES for t in man["tasks"]) else "SUCCESS"
        inst["endTime"] = max(ends) if ends else None
        inst["note"] = "报告由实例内的报告节点生成：状态与结束时间取自前序节点（不含报告节点自身）"
    nodes = []
    for t in man["tasks"]:
        n = dict(t)
        n["duration_s"] = dur(t.get("startTime"), t.get("endTime")) if t.get("endTime") else None
        nodes.append(n)
    total = len(nodes)
    failed = [n for n in nodes if (n.get("state") in FAIL_STATES) or n.get("runStatus") == "error" or n.get("verdict") == "fail" and n.get("critical")]
    missing = [n for n in nodes if not n.get("runId")]
    okn = [n for n in nodes if n.get("state") in OK_STATES]
    counts = {"total": total, "ok": len(okn), "failed": len(failed), "missing": len(missing),
              "trusted": sum(1 for n in nodes if n.get("trustLevel") == "trusted"),
              "partial": sum(1 for n in nodes if n.get("trustLevel") == "partial"),
              "untrusted": sum(1 for n in nodes if n.get("trustLevel") in ("untrusted",))}
    checks = self_checks(man, nodes)
    warns = warnings_of(nodes)
    key = key_chain(nodes, man.get("root") or "")
    blocker = next((n for n in nodes if n in failed), None) or (missing[0] if missing and man.get("terminal") else None)
    self_fail = [s for s in checks if s["status"] == "fail"]
    if failed or self_fail or (missing and man.get("terminal")):
        verdict = "fail"
    elif key.get("gate_passed") is False or counts["partial"] or counts["untrusted"] or any(s["status"] == "warn" for s in checks):
        verdict = "warn"
    else:
        verdict = "pass"
    vz = {"pass": "通过", "warn": "完成·需关注", "fail": "失败"}[verdict]
    if blocker:
        head = f"流水线停在「{blocker['name']}」：{len(okn)}/{total} 个节点成功"
    else:
        head = f"{len(okn)}/{total} 个节点成功"
    if key.get("delta") is not None:
        head += f"；整体 Δ={key['delta']}" + (f"（CI [{key['ci'][0]}, {key['ci'][1]}]）" if key.get("ci") else "")
    if "gate_passed" in key:
        head += f"；门禁{'通过' if key['gate_passed'] else '不通过'}"
    if key.get("round"):
        head += f"；轮次第 {key['round']} 轮{'（复现）' if key.get('replica') else ''}"
    if self_fail:
        head += f"；报告自检 {len(self_fail)} 项失败"
    r = {
        "task": "流水线总报告", "schema": 1, "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "run": os.environ.get("SDC_RUN_ID", ""),
        "projectId": man.get("projectId"), "workflow": man.get("workflow", {}).get("name"), "workflowCode": man.get("workflow", {}).get("code"),
        "instance": inst, "terminal": man.get("terminal"), "duration_s": dur(inst.get("startTime"), inst.get("endTime") or time.strftime("%Y-%m-%d %H:%M:%S")),
        "verdict": verdict, "verdict_zh": vz, "headline": head, "counts": counts,
        "blocker": ({k2: blocker.get(k2) for k2 in ("name", "jobId", "state", "headline", "runId")} if blocker else None),
        "nodes": [{k2: n.get(k2) for k2 in ("name", "code", "jobId", "state", "startTime", "endTime", "duration_s", "retries", "runId", "runStatus",
                                             "verdict", "trustLevel", "headline", "assets")} for n in nodes],
        "key": key, "self_checks": checks, "warnings": warns,
    }
    r["compare"] = compare(r, man.get("previous"))
    r["findings"] = findings(r)
    r["lake"] = {"ok": False, "note": "未入湖（--no-lake）"} if a.no_lake else write_lake(r)
    write_json_atomic(os.path.join(a.out_dir, "report.json"), r)
    open(os.path.join(a.out_dir, "report.md"), "w", encoding="utf-8").write(to_md(r))
    print(f"实例 #{inst.get('id')}（{r['workflow']}）：{vz} —— {head}")
    for s in checks:
        print(f"  自检 [{s['status']}] {s['label']}：{s['detail']}")
    print(f"  可信度问题 {len(warns)} 类：" + "；".join(f"{w['label']}×{w['count']}" for w in warns))
    print(f"  {r['lake']['note']}")
    if r["compare"]:
        print(f"  对比实例 #{r['compare']['prev_instance']}：{r['compare'].get('note') or '—'}")


if __name__ == "__main__":
    main()
