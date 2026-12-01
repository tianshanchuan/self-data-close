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
    by_name = {n.get("name"): n for n in nodes}
    ev = by_name.get("eval") or first("eval.coco-map")
    if ev:
        d = metric(ev, "ΔmAP50")
        ci = metric(ev, "Δ 95% CI")
        k["delta"] = d and d.get("value")
        if ci and isinstance(ci.get("value"), str) and ".." in ci["value"]:
            lo, hi = [float(x) for x in ci["value"].split("..")]
            k["ci"] = [lo, hi]
        ft, pt = metric(ev, "微调 mAP50"), metric(ev, "预训练 mAP50")
        k["map50_ft"], k["map50_bl"] = ft and ft.get("value"), pt and pt.get("value")
    g = by_name.get("gate") or first("eval.regression")
    if g:
        k["gate_verdict"] = g.get("verdict")
        k["gate_passed"] = None if g.get("verdict") in (None, "pending", "insufficient") or not g.get("runId") else g.get("verdict") == "pass"
        k["gate_headline"] = g.get("headline")
        for a in g.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "regression.json")) if a.get("path") else None
            if j and j.get("rules"):
                k["gate_rules"] = [{"rule": x.get("rule"), "passed": x.get("passed"), "skipped": x.get("skipped"), "detail": x.get("detail")} for x in j["rules"]]
                fails = [x for x in j["rules"] if not x.get("passed") and not x.get("skipped")]
                if fails:
                    k["gate_headline"] = f"发布门禁未通过：{len(fails)} 条规则失败——" + "；".join(f"{RULE_ZH.get(x.get('rule'), x.get('rule'))}（{x.get('detail')}）" for x in fails)
                break
    sl = by_name.get("slices") or first("eval.slices")
    if sl:
        for a in sl.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "slices.json")) if a.get("path") else None
            if j and j.get("slices"):
                rows = [x for x in j["slices"] if x.get("slice") != "all" and not x.get("insufficient") and x.get("delta") is not None]
                k["slice_rows"] = [{"name": x["slice"], "v": x["delta"], "ci": x.get("delta_ci")} for x in rows]
                if rows:
                    w = min(rows, key=lambda x: x["delta"])
                    k["target"] = {"slice": w["slice"], "delta": w["delta"], "ci": w.get("delta_ci")}
                break
    sh = by_name.get("shift") or first("eval.shift")
    if sh:
        for a in sh.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "shift.json")) if a.get("path") else None
            if j and j.get("slices"):
                zhk = {"fog": "雾", "low_light": "低光", "lowlight": "低光", "motion_blur": "运动模糊", "jpeg": "压缩", "compress": "压缩"}
                k["shift_rows"] = [{"name": zhk.get(x.get("kind"), x.get("kind")), "v": x["delta"], "ci": x.get("delta_ci")} for x in j["slices"] if x.get("delta") is not None]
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
    # 闭环第二段：扩展集重训后的评测 / 切片 / 门禁
    e2n, g2n, s2n = by_name.get("eval-ext"), by_name.get("gate-ext"), by_name.get("slices-ext")
    if e2n and e2n.get("runId"):
        e2 = {}
        d2, c2 = metric(e2n, "ΔmAP50"), metric(e2n, "Δ 95% CI")
        e2["delta"] = d2 and d2.get("value")
        if c2 and isinstance(c2.get("value"), str) and ".." in c2["value"]:
            e2["ci"] = [float(x) for x in c2["value"].split("..")]
        if s2n:
            for a in s2n.get("assets") or []:
                j = load(os.path.join(assets_root, a["path"], "slices.json")) if a.get("path") else None
                if j and j.get("slices"):
                    tgt = (k.get("target") or {}).get("slice")
                    row = next((x for x in j["slices"] if x.get("slice") == tgt), None)
                    if row:
                        e2["target"] = {"slice": tgt, "delta": row.get("delta"), "ci": row.get("delta_ci")}
                    break
        if g2n:
            e2["gate_passed_ext"] = None if not g2n.get("runId") or g2n.get("verdict") in (None, "pending", "insufficient") else g2n.get("verdict") == "pass"
            e2["gate_headline"] = g2n.get("headline")
        k["ext"] = e2
        if e2.get("delta") is not None and k.get("delta") is not None:
            k["base_vs_ext"] = round(e2["delta"] - k["delta"], 4)
    # 对照组比较
    ca = by_name.get("compare-arms") or first("eval.arm-compare")
    if ca:
        for a in ca.get("assets") or []:
            j = load(os.path.join(assets_root, a["path"], "compare.json")) if a.get("path") else None
            if j:
                k["compare_arms"] = {
                    "target_slice": j.get("target_slice"),
                    "verdict_target": j.get("verdict_target"),
                    "verdict_overall": j.get("verdict_overall"),
                    "target": j.get("target"),
                    "overall": j.get("overall"),
                    "conclusion": j.get("conclusion"),
                }
                break
    
    rl = by_name.get("release")
    if rl:
        k["released"] = bool(rl.get("runId") and rl.get("runStatus") == "success")
    dm = by_name.get("dbt-marts") or last("quality.dbt")
    if dm and dm is not first("quality.dbt"):
        k["dbt_marts_headline"] = dm.get("headline")
    gt = by_name.get("grok-train") or first("grok.train")
    if gt and gt.get("runId"):
        step = metric(gt, "顿悟 step")
        k["grok_verdict"] = gt.get("verdict")
        k["grok_headline"] = gt.get("headline")
        k["grok_step"] = step.get("value") if step and isinstance(step.get("value"), (int, float)) else None
        acc = metric(gt, "最终验证准确率")
        k["grok_val_acc"] = acc.get("value") if acc and isinstance(acc.get("value"), (int, float)) else None
    gs = by_name.get("grok-sweep") or first("grok.sweep")
    if gs and gs.get("runId"):
        k["sweep_verdict"] = gs.get("verdict")
        k["sweep_headline"] = gs.get("headline")
    return k


def self_checks(man, nodes):
    checks = []
    defined = man.get("tasks") or []
    ran = [n for n in nodes if n.get("runId")]
    missing = [n["name"] for n in nodes if not n.get("runId") and not n.get("skipped")]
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
    gz = lambda v: "—" if v is None else "通过" if v else "不通过"  # None = 没跑门禁 / 无结论，不能显示成「不通过」
    rows.append({"field": "门禁", "prev": gz(pk.get("gate_passed")), "cur": gz(ck.get("gate_passed")), "change": None})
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
    strip = lambda h, *pre: next((h[len(p) + 1:] for p in pre if h.startswith(p + "：")), h)
    if k.get("slices_headline"):
        out.append(f"切片：{strip(k['slices_headline'], '切片评测')}。")
    if k.get("shift_headline"):
        out.append(f"域偏移：{strip(k['shift_headline'], '域偏移')}。")
    if "gate_passed" in k:
        out.append(("门禁：通过，可进入发布。" if k["gate_passed"] else f"门禁：{strip(k.get('gate_headline') or '', '发布门禁未通过')}——未通过，不能发布。"))
    if k.get("round"):
        out.append(f"轮次：第 {k['round']} 轮，{k.get('round_action') or ''}" + ("——与已有实验结果相同，重复跑同一配方不会改变结论。" if k.get("replica") else "。"))
    if k.get("requirement_headline"):
        out.append(f"下一轮数据需求：{strip(k['requirement_headline'], '数据需求单')}。")
    # 对照结论
    if k.get("compare_arms"):
        ca = k["compare_arms"]
        if ca.get("conclusion"):
            out.append(f"对照：{ca['conclusion']}")
        for lab, x in (("目标切片 " + str(ca.get("target_slice") or "—"), ca.get("target")), ("整体", ca.get("overall"))):
            if x and x.get("ci"):
                out.append(f"对照（{lab}）：定向−随机 {x['diff']:+.4f}，95% CI [{x['ci'][0]:+.4f}, {x['ci'][1]:+.4f}]。")
    if k.get("grok_headline"):
        out.append(f"Grokking：{k['grok_headline']}。")
    if k.get("sweep_headline"):
        out.append(f"扫描：{k['sweep_headline']}。")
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


STAGES = [
    ("data", "数据准备", ["ingest", "dbt-dataset", "export"]),
    ("train", "训练", ["train"]),
    ("eval", "评测", ["eval", "slices", "shift"]),
    ("decide", "决策", ["ledger", "requirement", "gate"]),
    ("loop", "闭环：定向补数与重训", ["mine", "extend", "ingest-ext", "dbt-ext", "export-ext", "train-ext"]),
    ("loop-eval", "闭环：定向组再评测与门禁", ["eval-ext", "slices-ext", "shift-ext", "gate-ext"]),
    ("control", "对照组：随机补数与重训", ["extend-rand", "ingest-rand", "dbt-rand", "export-rand", "train-rand", "eval-rand", "slices-rand"]),
    ("compare", "定向 vs 随机比较", ["compare-arms"]),
    ("release", "轮次与发布", ["rounds", "release"]),
    ("store", "入湖与质量", ["marts", "dbt-marts"]),
    # 环视闭环（surround）阶段
    ("surround-base", "多传感器底座", ["sync", "tags"]),
    ("surround-data", "3D→2D 建集与入湖", ["build", "ingest", "dbt-dataset", "export"]),
    ("surround-eval", "训练与评测", ["train", "eval", "slices"]),
    ("surround-plan", "开环规划", ["planning"]),
    ("grok", "Grokking", ["grok-gen", "grok-train", "grok-curve", "grok-sweep"]),
]
TRUST_COLS = [("pinned", "输入版本绑定"), ("code", "代码可追溯"), ("quality", "数据质量门禁"), ("leakage", "训练/测试泄漏"), ("dsver", "同一数据集版本"),
              ("method", "方法与数据真实性"), ("files", "输入文件仍在"), ("snapshot", "快照可复核"), ("lake", "湖仓实体仍在"), ("rule", "结论规则"), ("recon", "报告与 marts 对账")]
# verdict 权重：done（仅执行，无数据结论）不再与 pass 同权重——只有执行、没校验数据合格性的阶段
# 不能顶替「通过」，整段全是 done 时判 insufficient（数据不足），如实反映「跑完了但没证明」
VSCORE = {"fail": 3, "warn": 2, "insufficient": 2, "尚未顿悟": 2, "训练不足": 2, "pass": 1, "已顿悟": 1, "done": 0}


def sentences(txt, n=2):
    parts = re.split(r"(?<=[。；！？])", txt or "")
    parts = [p for p in parts if p.strip()]
    return "".join(parts[:n]).strip()


def stage_of(nodes):
    """按作业把节点归入阶段（quality.dbt 出现两次：第一个归数据准备，第二个归入湖与质量）。"""
    seen, out = {}, []
    by_name = {n.get("name"): n for n in nodes}
    for sid, title, names in STAGES:
        mem = [by_name[x] for x in names if x in by_name]
        if mem:
            out.append((sid, title, mem))
            for m in mem:
                seen[id(m)] = sid
    # 配方对照工作流：train-a/eval-a … 每组一个阶段
    for tag in sorted({n["name"].split("-", 1)[1] for n in nodes if re.match(r"^(train|eval)-[a-z]$", n.get("name") or "")}):
        mem = [n for n in nodes if n.get("name") in (f"train-{tag}", f"eval-{tag}")]
        if mem:
            out.append((f"recipe-{tag}", f"配方 {tag.upper()}", mem))
            for m in mem:
                seen[id(m)] = f"recipe-{tag}"
    rest = [n for n in nodes if id(n) not in seen]
    if rest:
        out.append(("other", "其它", rest))
    return out


def stage_summary(sid, mem, k):
    v = max((VSCORE.get(n.get("verdict"), 0) for n in mem), default=0)
    verdict = {3: "fail", 2: "warn", 1: "pass"}.get(v, "insufficient")
    if any(not n.get("runId") for n in mem):
        verdict = "fail" if any(n.get("state") in FAIL_STATES for n in mem) else verdict
    get = lambda job: next((n for n in mem if n.get("jobId") == job), None)
    if sid == "data":
        ing, rd = get("lakehouse.ingest"), get("lakehouse.read")
        txt = "；".join(x for x in [k.get("ingest_headline"), k.get("dbt_headline") and "dbt " + k["dbt_headline"].split("：", 1)[-1], rd and rd.get("headline")] if x)
        txt = (txt + "。数据入湖、质量门禁、按版本导出三步都通过，训练用的是经过 dbt 校验的同一版本数据。") if verdict == "pass" else txt
    elif sid == "train":
        t = get("train.yolo-ft")
        txt = (t.get("headline") or "") + "。" + sentences(t.get("interpretation"), 2) if t else ""
    elif sid == "eval":
        ci = k.get("ci") or [None, None]
        sig = "显著变差" if ci[1] is not None and ci[1] < 0 else "显著变好" if ci[0] is not None and ci[0] > 0 else "无显著差异"
        txt = f"微调模型相对预训练基线整体 Δ={k.get('delta')}（95% CI [{ci[0]}, {ci[1]}]），{sig}"
        tg = k.get("target") or {}
        if tg.get("slice"):
            txt += f"；最弱切片 {tg['slice']} Δ={tg.get('delta')}"
        sh = k.get("shift_rows") or []
        bad = [r for r in sh if r.get("ci") and r["ci"][1] < 0]
        if sh:
            txt += f"；{len(sh)} 种域偏移里 {len(bad)} 种显著更差" + (f"（{'、'.join(r['name'] for r in bad)}）" if bad else "")
        txt += "。"
    elif sid == "decide":
        bits = []
        if k.get("ledger_headline"):
            bits.append(k["ledger_headline"])
        if k.get("requirement_headline"):
            bits.append(k["requirement_headline"].split("：", 1)[-1])
        if "gate_passed" in k:
            fails = [x for x in (k.get("gate_rules") or []) if not x.get("passed") and not x.get("skipped")]
            bits.append("门禁" + ("通过" if k["gate_passed"] else f"未通过（{'、'.join(RULE_ZH.get(x['rule'], x['rule']) for x in fails)}）"))
        if k.get("round"):
            bits.append(f"轮次第 {k['round']} 轮" + ("，是已有实验的复现" if k.get("replica") else ""))
        txt = "；".join(bits) + "。"
    elif sid == "loop":
        names = {n["name"]: n for n in mem}
        bits = [(names[x].get("headline") or "") for x in ("mine", "extend", "train-ext") if x in names and names[x].get("headline")]
        txt = "；".join(bits) + "。" if bits else "闭环段没有执行。"
    elif sid == "loop-eval":
        e2 = k.get("ext") or {}
        ci = e2.get("ci") or [None, None]
        txt = f"扩展集重训后相对第一轮模型整体 Δ={e2.get('delta')}（95% CI [{ci[0]}, {ci[1]}]）"
        if e2.get("target"):
            txt += f"；目标切片 {e2['target'].get('slice')} Δ={e2['target'].get('delta')}"
        if k.get("base_vs_ext") is not None:
            txt += f"；相对基础轮 {'+' if k['base_vs_ext'] >= 0 else ''}{k['base_vs_ext']}"
        if "gate_passed_ext" in e2:
            txt += "；门禁" + ("通过" if e2["gate_passed_ext"] else "未通过" if e2["gate_passed_ext"] is False else "无结论")
        txt += "。"
    elif sid == "release":
        names = {n["name"]: n for n in mem}
        bits = [(names[x].get("headline") or "") for x in ("rounds", "release") if x in names and names[x].get("headline")]
        if "release" in names and not names["release"].get("runId"):
            bits.append("发布节点跳过（门禁未通过或结论不是生产级）")
        txt = "；".join(bits) + "。"
    elif sid == "grok":
        txt = "；".join(f"{n.get('name')}：{n.get('headline') or n.get('verdict') or '—'}" for n in mem) + "。"
    elif sid.startswith("recipe-"):
        t = next((n for n in mem if n["name"].startswith("train-")), None)
        e = next((n for n in mem if n["name"].startswith("eval-")), None)
        txt = "；".join(x for x in [t and t.get("headline"), e and e.get("headline")] if x) + "。"
    elif sid == "store":
        txt = "；".join(x for x in [k.get("marts_headline"), k.get("dbt_marts_headline") and "marts 写入后 dbt " + k["dbt_marts_headline"].split("：", 1)[-1]] if x) + "。"
    else:
        txt = "；".join(n.get("headline") or "" for n in mem)
    return verdict, txt


def build_stages(r):
    out = []
    for sid, title, mem in stage_of(r["nodes_full"]):
        verdict, txt = stage_summary(sid, mem, r["key"])
        cards = []
        for n in mem:
            cards.append({
                "name": n["name"], "jobId": n["jobId"], "jobTitle": n.get("jobTitle") or n["jobId"], "runId": n.get("runId"), "state": n.get("state"),
                "verdict": n.get("verdict"), "trustLevel": n.get("trustLevel"), "duration_s": n.get("duration_s"), "headline": n.get("headline"),
                "grade": (n.get("grade") or {}).get("label"), "grade_reasons": (n.get("grade") or {}).get("reasons") or [],
                "metrics": [{"label": zh(m.get("label")), "display": m.get("display") if m.get("display") is not None else m.get("value"), "good": m.get("good")}
                            for m in (n.get("metrics") or [])[:4]],
                "summary": sentences(n.get("interpretation"), 2), "interpretation": n.get("interpretation") or "",
                "caveats": [c for c in (n.get("caveats") or []) if c][:3],
                "charts": [c for c in (n.get("charts") or []) if isinstance(c, dict) and c.get("kind")],
                "trust_issues": [c.get("label") for c in ((n.get("trust") or {}).get("checks") or []) if c.get("status") in ("warn", "fail")],
            })
        out.append({"id": sid, "title": title, "verdict": verdict, "summary": txt, "nodes": cards,
                    "duration_s": sum(n.get("duration_s") or 0 for n in mem)})
    return out


def overview_charts(r):
    """跨节点汇总图（节点报告里没有）：执行时间轴、Δ 分解、可信度矩阵、历次运行趋势、与上一次对比。"""
    ch = {}
    nodes = r["nodes_full"]
    from datetime import datetime
    def ts(x):
        try:
            return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError):
            try:
                return time.mktime(time.strptime(str(x)[:19], "%Y-%m-%d %H:%M:%S"))
            except (TypeError, ValueError):
                return None
    t0s = [ts(n.get("runStartedAt") or n.get("startTime")) for n in nodes]
    t0 = min([t for t in t0s if t] or [0])
    tasks = []
    for n, st in zip(nodes, t0s):
        status = "skip" if not n.get("runId") else ("fail" if n.get("state") in FAIL_STATES or n.get("runStatus") == "error" else
                                                     "warn" if n.get("verdict") in ("warn", "fail") else "ok")
        note = (VERDICT_ZH.get(n.get("verdict")) if n.get("verdict") in ("warn", "fail") else "") + (f" 重跑{n['retries']}" if n.get("retries") else "")
        tasks.append({"name": n["name"], "start": (st - t0) if st else 0, "dur": n.get("duration_s") or 0, "status": status, "note": note.strip()})
    ch["timeline"] = {"id": "timeline", "kind": "gantt", "title": "执行时间轴（各节点实际作业耗时，颜色 = 判定）", "tasks": tasks}
    k = r["key"]
    rows = []
    if k.get("delta") is not None:
        rows.append({"name": "整体 ΔmAP50", "v": k["delta"], "ci": k.get("ci"), "group": "整体"})
    for x in k.get("slice_rows") or []:
        rows.append(dict(x, group="切片"))
    for x in k.get("shift_rows") or []:
        rows.append(dict(x, group="域偏移"))
    e2 = k.get("ext") or {}
    if e2.get("delta") is not None:
        rows.append({"name": "整体 Δ（闭环重训）", "v": e2["delta"], "ci": e2.get("ci"), "group": "闭环"})
        if e2.get("target"):
            rows.append({"name": f"{e2['target']['slice']}（闭环重训）", "v": e2["target"]["delta"], "ci": e2["target"].get("ci"), "group": "闭环"})
    if rows:
        ch["delta"] = {"id": "delta", "kind": "forest", "title": "Δ 分解：整体 / 切片 / 域偏移（点 = Δ，横线 = 95% CI，红 = 显著变差）",
                       "rows": rows, "ref": 0, "band": [-0.01, 0] if k.get("gate_rules") else None}
    names = [n["name"] for n in nodes if n.get("runId")]
    cells, details = [], []
    for n in nodes:
        if not n.get("runId"):
            continue
        by = {c.get("id"): c for c in ((n.get("trust") or {}).get("checks") or [])}
        cells.append([(by[c]["status"] if c in by and by[c].get("status") in ("ok", "warn", "fail") else "na") for c, _ in TRUST_COLS])
        details.append([(by[c].get("detail") if c in by else "不适用") for c, _ in TRUST_COLS])
    used = [j for j in range(len(TRUST_COLS)) if any(row[j] != "na" for row in cells)]
    ch["trust"] = {"id": "trust", "kind": "status-grid", "title": "可信度矩阵（行 = 节点，列 = 检查项；✓ 通过 ! 警告 ✗ 失败）",
                   "rows": names, "cols": [TRUST_COLS[j][1] for j in used], "cells": [[row[j] for j in used] for row in cells],
                   "details": [[row[j] for j in used] for row in details]}
    hist = [h for h in (r.get("history") or []) if h.get("delta") is not None] + ([{"instance": r["instance"].get("id"), "delta": k.get("delta"),
            "target": k.get("target"), "gatePassed": k.get("gate_passed"), "replica": k.get("replica")}] if k.get("delta") is not None else [])
    if len(hist) >= 2:
        ch["trend"] = {"id": "trend", "kind": "line", "title": "历次运行：整体 Δ 与目标切片 Δ（横轴 = 实例号）",
                       "x": list(range(len(hist))), "xTicks": [f"#{h['instance']}{'·复现' if h.get('replica') else ''}{'·门禁✓' if h.get('gatePassed') else ''}" for h in hist],
                       "series": [{"name": "整体 Δ", "values": [h["delta"] for h in hist]},
                                  {"name": "目标切片 Δ", "values": [(h.get("target") or {}).get("delta") for h in hist], "color": "var(--chart-2)"}],
                       "digits": 4}
    # 配方对照工作流：三组配方的 Δ（含 CI）并排 + 配方参数表
    recs = []
    for n in nodes:
        m_ = re.match(r"^eval-([a-z])$", n.get("name") or "")
        if not m_ or not n.get("runId"):
            continue
        d_, c_ = metric(n, "ΔmAP50"), metric(n, "Δ 95% CI")
        ci_ = [float(x) for x in c_["value"].split("..")] if c_ and isinstance(c_.get("value"), str) and ".." in c_["value"] else None
        tn = next((x for x in nodes if x.get("name") == f"train-{m_.group(1)}"), {})
        recs.append({"tag": m_.group(1).upper(), "delta": d_ and d_.get("value"), "ci": ci_, "train": tn.get("headline"), "params": tn.get("params") or {}})
    if recs:
        r["recipes"] = recs
        ch["recipes"] = {"id": "recipes", "kind": "forest", "title": "配方对照：各配方整体 ΔmAP50（相对预训练基线，含 95% CI）", "ref": 0,
                         "rows": [{"name": f"配方 {x['tag']}", "v": x["delta"], "ci": x["ci"], "group": "配方"} for x in recs if x["delta"] is not None]}
    cmp = r.get("compare")
    if cmp:
        pairs = [x for x in cmp["rows"] if isinstance(x.get("prev"), (int, float)) and isinstance(x.get("cur"), (int, float))]
        if pairs:
            ch["compare"] = {"id": "compare", "kind": "grouped-bar", "title": f"与上一次（实例 #{cmp.get('prev_instance')}）对比",
                             "categories": [x["field"] for x in pairs],
                             "series": [{"name": f"#{cmp.get('prev_instance')}", "values": [x["prev"] for x in pairs]},
                                        {"name": f"#{r['instance'].get('id')}", "values": [x["cur"] for x in pairs], "color": "var(--chart-2)"}],
                             "digits": 4}
    return ch


def dbt_state(r):
    """dbt 门禁结果取节点结构化判定（不依赖结论文案）。"""
    n = next((x for x in r["nodes_full"] if x.get("jobId") == "quality.dbt"), None)
    if not n or not n.get("runId"):
        return "未执行"
    return {"pass": "通过", "warn": "有警告", "fail": "未通过"}.get(n.get("verdict"), "结论缺失")


def summary_text(r):
    """执行摘要：4–6 句，每句标注来源节点。"""
    k, out = r["key"], []
    nm = lambda job: next((n["name"] for n in r["nodes_full"] if n.get("jobId") == job), job)
    if k.get("grok_headline"):
        out.append({"text": f"Grokking：{k['grok_headline']}。", "refs": ["grok-train", "grok-curve"]})
    if k.get("sweep_headline"):
        out.append({"text": f"扫描：{k['sweep_headline']}。", "refs": ["grok-sweep"]})
    if k.get("ingest_headline"):
        out.append({"text": f"数据：{k['ingest_headline'].split('：')[0]}，dbt 质量门禁{dbt_state(r)}，按版本导出后用于训练。",
                    "refs": [nm("lakehouse.ingest"), nm("quality.dbt"), nm("lakehouse.read")]})
    if k.get("train_headline"):
        out.append({"text": f"训练：{k['train_headline']}。", "refs": [nm("train.yolo-ft")]})
    if k.get("delta") is not None:
        ci = k.get("ci") or [None, None]
        sig = "显著变差" if ci[1] is not None and ci[1] < 0 else "显著变好" if ci[0] is not None and ci[0] > 0 else "无显著差异"
        tg = k.get("target") or {}
        out.append({"text": f"评测：微调 {k.get('map50_ft')} vs 基线 {k.get('map50_bl')}，Δ={k['delta']}（{sig}）" + (f"，最弱切片 {tg.get('slice')}（Δ={tg.get('delta')}）" if tg.get("slice") else "") + "。",
                    "refs": [nm("eval.coco-map"), nm("eval.slices"), nm("eval.shift")]})
    if "gate_passed" in k:
        fails = [RULE_ZH.get(x["rule"], x["rule"]) for x in (k.get("gate_rules") or []) if not x.get("passed") and not x.get("skipped")]
        g = k["gate_passed"]
        out.append({"text": "门禁（基础轮）：" + ("—，没有结论。" if g is None else "通过。" if g else f"未通过（{'、'.join(fails)}）。"), "refs": ["gate"]})
    e2 = k.get("ext") or {}
    if e2.get("delta") is not None:
        tg = e2.get("target") or {}
        g2 = e2.get("gate_passed_ext")
        out.append({"text": f"闭环：按需求单补数据后重训，整体 Δ={e2['delta']}" + (f"（相对基础轮 {'+' if k.get('base_vs_ext', 0) >= 0 else ''}{k.get('base_vs_ext')}）" if k.get("base_vs_ext") is not None else "")
                    + (f"，目标切片 {tg.get('slice')} Δ={tg.get('delta')}" if tg.get("slice") else "")
                    + "；门禁" + ("—" if g2 is None else "通过" if g2 else "未通过") + ("，已发布为冠军。" if k.get("released") else "，未发布。"),
                    "refs": [x for x in ("mine", "extend", "train-ext", "eval-ext", "gate-ext", "release") if any(n["name"] == x for n in r["nodes_full"])]})
    if k.get("round"):
        out.append({"text": f"轮次：第 {k['round']} 轮" + ("，是已有实验（同训练集、同配方）的复现，重复跑不会改变结论。" if k.get("replica") else "，是一组新实验。"), "refs": [nm("loop.rounds")]})
    if k.get("requirement_headline"):
        out.append({"text": f"下一轮：{k['requirement_headline'].split('：', 1)[-1]}。", "refs": [nm("loop.requirement")]})
    if r.get("blocker"):
        out.insert(0, {"text": f"流水线停在「{r['blocker']['name']}」，后续节点没有执行，以下只覆盖已执行的部分。", "refs": [r["blocker"]["name"]]})
    return out


def next_actions(r):
    k, out = r["key"], []
    nm = lambda job: next((n["name"] for n in r["nodes_full"] if n.get("jobId") == job), job)
    if r.get("blocker"):
        out.append({"p": 1, "text": f"排除「{r['blocker']['name']}」的故障后重跑整条工作流", "basis": f"{r['blocker']['name']}：{r['blocker'].get('headline') or r['blocker'].get('state')}"})
    e2 = k.get("ext") or {}
    if e2.get("gate_passed_ext") is False and k.get("base_vs_ext") is not None and k["base_vs_ext"] <= 0.002:
        out.append({"p": 1, "text": "补数据没有带来改善：先换训练配方（冻结层数 / 学习率 / 优化器），再做补数",
                    "basis": f"eval-ext：扩展集重训后相对基础轮变化 {k['base_vs_ext']}；train：{k.get('train_headline')}"})
    if k.get("gate_passed") is False:
        if k.get("replica"):
            out.append({"p": 1, "text": "换训练配方（冻结层数 / 学习率 / 优化器，同数据同种子对照）", "basis": f"{nm('loop.rounds')}：本次是已有实验的复现；{nm('train.yolo-ft')}：{k.get('train_headline')}"})
        if k.get("requirement_headline"):
            out.append({"p": 2, "text": "按需求单补数据，用扩展集重跑整条流水线", "basis": f"{nm('loop.requirement')}：{k['requirement_headline'].split('：', 1)[-1]}"})
    for w in r["warnings"]:
        if w["label"] == "方法与数据真实性":
            out.append({"p": 3, "text": "接入真实回流 + 人工标注，替代 COCO 真值挖难例", "basis": f"{w['count']} 个节点报「{w['label']}」"})
        elif w["label"] == "代码可追溯":
            out.append({"p": 3, "text": "提交代码后重跑带未提交改动的上游节点", "basis": f"{w['count']} 个节点报「{w['label']}」"})
        elif w["label"] == "训练与评测同一数据集版本":
            out.append({"p": 3, "text": "重跑未核对数据集版本的旧评测，或把它们从链路里换掉", "basis": f"{w['count']} 个节点报「{w['label']}」"})
        elif w["label"] in ("结论可按本次快照复核", "快照可复核"):
            out.append({"p": 3, "text": "重跑快照已被清理的节点，恢复可复核性", "basis": f"{'、'.join(w['nodes'])}：{w.get('sample')}"})
    return sorted(out, key=lambda x: x["p"])


WARN_FIX = {"方法与数据真实性": "接入真实回流 + 人工标注", "代码可追溯": "提交代码后重跑相关上游", "训练与评测同一数据集版本": "重跑旧评测或换掉",
            "结论可按本次快照复核": "重跑该节点（快照已清理）", "报告与 marts 对账": "重跑闭环入湖", "数据质量门禁": "先过 dbt 再读湖仓", "结论规则": "看节点日志"}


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


def to_md2(r):
    """v2 模板 Markdown：图表以相对路径引用 charts/*.svg（打包下载时随附）。返回 (md, [(file, spec)])。"""
    charts, L = [], []
    def fig(spec, base):
        f = f"{base}.svg"
        charts.append({"file": f, "spec": spec})
        t = spec.get("title")
        t = t.get("zh") if isinstance(t, dict) else (t or base)
        return f"![{t}](charts/{f})"
    inst, k, c = r["instance"], r["key"], r["counts"]
    VZ = {"pass": "✅ 通过", "warn": "⚠️ 完成·需关注", "fail": "❌ 失败"}
    L += [f"# 流水线总报告 · {r['workflow']} · 实例 #{inst.get('id')}", "",
          f"> {VZ.get(r['verdict'], r['verdict'])} —— {r['headline']}", "",
          f"实例{STATE_ZH.get(inst.get('state'), inst.get('state'))} · {inst.get('startTime') or '—'} → {inst.get('endTime') or '—'}（{fmt_s(r['duration_s'])}） · 生成于 {r['generatedAt']} · 报告运行 {r['run']}", ""]
    if inst.get("note"):
        L += [f"*{inst['note']}*", ""]
    L += ["| " + " | ".join(x["label"] for x in r["covers"]) + " |", "|" + "---|" * len(r["covers"]),
          "| " + " | ".join(f"**{x['display']}**" + (f"<br>{x['sub']}" if x.get("sub") else "") for x in r["covers"]) + " |", ""]
    L += ["## 一、执行摘要", ""]
    for x in r["summary"]:
        L.append(f"- {x['text']} `{' · '.join(x['refs'])}`")
    L += ["", "## 二、过程总览", ""]
    L.append("| 阶段 | 判定 | 耗时 | 节点 |")
    L.append("|---|---|---|---|")
    for st in r["stages"]:
        L.append(f"| {st['title']} | {VERDICT_ZH.get(st['verdict'], st['verdict'])} | {fmt_s(st['duration_s'])} | {' → '.join(n['name'] for n in st['nodes'])} |")
    L += ["", fig(r["overview"]["timeline"], "00_timeline"), "", "## 三、分阶段结论", ""]
    for si, st in enumerate(r["stages"], 1):
        L += [f"### 3.{si} {st['title']} · {VERDICT_ZH.get(st['verdict'], st['verdict'])}", "", f"**阶段小结**：{st['summary']}", ""]
        for ni, n in enumerate(st["nodes"], 1):
            L += [f"#### {n['name']} · {n['jobTitle']}", "",
                  f"{VERDICT_ZH.get(n.get('verdict'), n.get('verdict'))} · {TRUST_ZH.get(n.get('trustLevel'), n.get('trustLevel'))} · {fmt_s(n.get('duration_s'))} · 运行 `{n.get('runId') or '—'}`", "",
                  f"**{n.get('headline') or '—'}**", ""]
            if n["metrics"]:
                L += ["| " + " | ".join(m["label"] for m in n["metrics"]) + " |", "|" + "---|" * len(n["metrics"]),
                      "| " + " | ".join(str(m["display"]) for m in n["metrics"]) + " |", ""]
            if n.get("interpretation"):
                L += [n["interpretation"], ""]
            for ci, chs in enumerate(n["charts"], 1):
                L += [fig(chs, f"{si}{ni:02d}_{n['name']}_{ci}"), ""]
            if n.get("caveats"):
                L += ["注意：" + "；".join(n["caveats"]), ""]
            if n.get("trust_issues"):
                L += ["可信度问题：" + "、".join(n["trust_issues"]), ""]
    if r.get("recipes"):
        L += ["## 配方对照", "", fig(r["overview"]["recipes"], "39_recipes"), "", "| 配方 | 冻结层 | 优化器 | lr0 | 预热 | ΔmAP50 | 95% CI |", "|---|---|---|---|---|---|---|"]
        for x in r["recipes"]:
            pz = x.get("params") or {}
            L.append(f"| {x['tag']} | {pz.get('freeze', '—')} | {pz.get('optimizer', '—')} | {pz.get('lr0', '—')} | {pz.get('warmup', '—')} | {x['delta']} | {x['ci'] or '—'} |")
        L.append("")
    L += ["## 四、跨节点汇总", ""]
    for key2, base in (("delta", "40_delta"), ("trend", "41_trend"), ("trust", "42_trust")):
        if r["overview"].get(key2):
            L += [fig(r["overview"][key2], base), ""]
    L += ["## 五、可信度与风险", "", "报告自检："]
    for x in r["self_checks"]:
        L.append(f"- [{ {'ok': '✓', 'warn': '!', 'fail': '✗'}[x['status']] }] {x['label']}：{x['detail']}")
    L.append("")
    if r["warnings"]:
        L += ["| 问题 | 级别 | 涉及节点 | 原因 | 怎么消除 |", "|---|---|---|---|---|"]
        for w in r["warnings"]:
            L.append(f"| {w['label']} | {'失败' if w['status'] == 'fail' else '警告'} | {w['count']} 个：{'、'.join(w['nodes'])} | {(w.get('sample') or '').replace('|', '/')} | {w.get('fix')} |")
    else:
        L.append("各节点可信度检查没有警告。")
    if r.get("case_runs"):
        L += ["", "### 实例内 dbt 用例单独执行（不计入总判定）", "", "| 时间 | 用例 | 结果 | 违规行 | 数据范围 | 用例版本 | 运行 |", "|---|---|---|---|---|---|---|"]
        for x in r["case_runs"]:
            L.append(f"| {x.get('at', '')[:16]} | {x.get('case')}{'（新增试跑）' if x.get('dryRun') else ''} | {x.get('status')} | {x.get('failures') if x.get('failures') is not None else '—'} | {x.get('scope')} | {x.get('version') or '—'} | {x.get('runId')} |")
    L += ["", "## 六、与上一次对比", ""]
    cmp = r.get("compare")
    if not cmp:
        L.append("这是该工作流的第一份报告。")
    else:
        L.append(f"上一次：实例 #{cmp.get('prev_instance')}。{cmp.get('note') or ''}")
        L.append("")
        if r["overview"].get("compare"):
            L += [fig(r["overview"]["compare"], "60_compare"), ""]
        L += ["| 指标 | 上一次 | 本次 | 变化 |", "|---|---|---|---|"]
        for x in cmp["rows"]:
            L.append(f"| {x['field']} | {x['prev'] if x['prev'] is not None else '—'} | {x['cur'] if x['cur'] is not None else '—'} | {x['change'] if x['change'] is not None else ''} |")
        L += ["", f"新出现的警告：{'、'.join(cmp['new_warnings']) or '无'}；已消除的警告：{'、'.join(cmp['cleared_warnings']) or '无'}。"]
    L += ["", "## 七、下一步行动", ""]
    for i, x in enumerate(r["actions"], 1):
        L.append(f"{i}. **P{x['p']}** {x['text']}  \n   依据：{x['basis']}")
    if not r["actions"]:
        L.append("没有需要处理的行动项。")
    L += ["", "## 附录 · 节点明细", "", "| # | 节点 | 作业 | 状态 | 耗时 | 判定 | 可信度 | 运行 | 产物 |", "|---|---|---|---|---|---|---|---|---|"]
    for i, n in enumerate(r["nodes"], 1):
        L.append(f"| {i} | {n['name']} | {n['jobId']} | {STATE_ZH.get(n.get('state'), n.get('state') or '未执行')} | {fmt_s(n.get('duration_s'))} | {VERDICT_ZH.get(n.get('verdict'), n.get('verdict'))} | "
                 f"{TRUST_ZH.get(n.get('trustLevel'), n.get('trustLevel'))} | {n.get('runId') or '—'} | {', '.join(a['node'] + ' v' + str(a['version']) for a in (n.get('assets') or [])) or '—'} |")
    L += ["", f"入湖：{r['lake']['note']}", ""]
    return "\n".join(L) + "\n", charts


def bundle(out_dir, md, charts):
    """report.md + charts/*.svg 打包成 bundle.zip（图表由 web/charts.js 渲染，与网页同一套）。"""
    import subprocess
    import zipfile
    cdir = os.path.join(out_dir, "charts")
    os.makedirs(cdir, exist_ok=True)
    spec_file = os.path.join(out_dir, ".chart_specs.json")
    json.dump(charts, open(spec_file, "w", encoding="utf-8"), ensure_ascii=False)
    node = os.environ.get("SDC_NODE", "node")
    try:
        pr = subprocess.run([node, os.path.join(os.path.dirname(os.path.abspath(__file__)), "render_charts.js"), spec_file, cdir], capture_output=True, text=True, timeout=120)
        print("  " + (pr.stdout.strip() or pr.stderr.strip()[-300:]))
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"  图表渲染失败（打包里只有 Markdown）：{e}")
    os.remove(spec_file)
    with zipfile.ZipFile(os.path.join(out_dir, "bundle.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.md", md)
        for f in sorted(os.listdir(cdir)):
            z.write(os.path.join(cdir, f), f"charts/{f}")
    print(f"  打包：bundle.zip（report.md + {len(os.listdir(cdir))} 张图）")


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
    for f in ("report.json", "report.md", "manifest.json", "bundle.zip"):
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
        n["skipped"] = bool(not t.get("runId") and t.get("state") == "SUCCESS")
        # 耗时取作业运行本身（调度器节点时长含 15 秒轮询间隔，短作业会被记成 16 秒）
        if t.get("runStartedAt") and t.get("runEndedAt"):
            try:
                from datetime import datetime
                p_ = lambda x: datetime.fromisoformat(str(x).replace("Z", "+00:00"))
                n["duration_s"] = max(0, round((p_(t["runEndedAt"]) - p_(t["runStartedAt"])).total_seconds()))
            except ValueError:
                n["duration_s"] = dur(t.get("startTime"), t.get("endTime")) if t.get("endTime") else None
        else:
            n["duration_s"] = dur(t.get("startTime"), t.get("endTime")) if t.get("endTime") else None
        nodes.append(n)
    total = len(nodes)
    # 失败 = 运行故障（调度器失败 / 作业出错），或关键节点给出「不通过」判定。
    # 门禁节点是例外：门禁不通过表示流水线正常跑完、结论是「不能发布」，不算流水线故障（由 key.gate_passed 体现）
    failed = [n for n in nodes if (n.get("state") in FAIL_STATES) or n.get("runStatus") == "error"
              or (n.get("verdict") == "fail" and n.get("critical") and n.get("jobId") != "eval.regression")]
    missing = [n for n in nodes if not n.get("runId") and not n.get("skipped")]
    okn = [n for n in nodes if n.get("state") in OK_STATES]
    exploratory = [n for n in nodes if n.get("runId") and (n.get("grade") or {}).get("level") != "production"]
    counts = {"total": total, "ok": len(okn), "failed": len(failed), "missing": len(missing),
              "production": sum(1 for n in nodes if (n.get("grade") or {}).get("level") == "production"), "exploratory": len(exploratory),
              "trusted": sum(1 for n in nodes if n.get("trustLevel") == "trusted"),
              "partial": sum(1 for n in nodes if n.get("trustLevel") == "partial"),
              "untrusted": sum(1 for n in nodes if n.get("trustLevel") in ("untrusted",))}
    checks = self_checks(man, nodes)
    warns = warnings_of(nodes)
    key = key_chain(nodes, man.get("root") or "")
    blocker = next((n for n in nodes if n in failed and (n.get("state") in FAIL_STATES or n.get("runStatus") == "error")), None) \
        or next((n for n in nodes if n in failed), None) or (missing[0] if missing and man.get("terminal") else None)
    self_fail = [s for s in checks if s["status"] == "fail"]
    # 最终门禁：有闭环段时以闭环门禁为准，否则基础轮门禁
    final_gate = (key.get("ext") or {}).get("gate_passed_ext") if "gate_passed_ext" in (key.get("ext") or {}) else key.get("gate_passed")
    if failed or self_fail or (missing and man.get("terminal")):
        verdict = "fail"
    elif final_gate is not True or counts["partial"] or counts["untrusted"] or exploratory or any(s["status"] == "warn" for s in checks):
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
    if (key.get("ext") or {}).get("delta") is not None:
        head += f"；闭环重训后 Δ={key['ext']['delta']}" + (f"（{'+' if key.get('base_vs_ext', 0) >= 0 else ''}{key.get('base_vs_ext')}）" if key.get("base_vs_ext") is not None else "")
    if final_gate is not None or "gate_passed" in key:
        head += "；门禁" + ("—" if final_gate is None else "通过" if final_gate else "不通过") + ("，已发布" if key.get("released") else "")
    if key.get("round"):
        head += f"；轮次第 {key['round']} 轮{'（复现）' if key.get('replica') else ''}"
    if key.get("grok_verdict"):
        head += f"；Grokking {key['grok_verdict']}" + (f"，顿悟 step {key['grok_step']}" if isinstance(key.get("grok_step"), (int, float)) else "")
    if key.get("sweep_headline"):
        head += f"；{key['sweep_headline']}"
    if self_fail:
        head += f"；报告自检 {len(self_fail)} 项失败"
    if exploratory and not blocker:
        head += f"；{len(exploratory)} 个节点是探索级结论（不能作为生产结论）"
    r = {
        "task": "流水线总报告", "schema": 1, "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "run": os.environ.get("SDC_RUN_ID", ""),
        "projectId": man.get("projectId"), "workflow": man.get("workflow", {}).get("name"), "workflowCode": man.get("workflow", {}).get("code"),
        "instance": inst, "terminal": man.get("terminal"), "duration_s": dur(inst.get("startTime"), inst.get("endTime") or time.strftime("%Y-%m-%d %H:%M:%S")),
        "verdict": verdict, "verdict_zh": vz, "headline": head, "counts": counts,
        "blocker": ({k2: blocker.get(k2) for k2 in ("name", "jobId", "state", "headline", "runId")} if blocker else None),
        "production": not exploratory and not failed and not self_fail and bool(okn),
        "nodes": [{k2: n.get(k2) for k2 in ("name", "code", "jobId", "state", "startTime", "endTime", "duration_s", "retries", "runId", "runStatus", "grade", "skipped",
                                             "verdict", "trustLevel", "headline", "assets")} for n in nodes],
        "key": key, "self_checks": checks, "warnings": warns,
    }
    r["schema"] = 2
    r["case_runs"] = man.get("caseRuns") or []
    r["history"] = man.get("history") or []
    r["nodes_full"] = nodes
    r["compare"] = compare(r, man.get("previous"))
    r["findings"] = findings(r)
    r["summary"] = summary_text(r)
    r["stages"] = build_stages(r)
    r["overview"] = overview_charts(r)
    r["actions"] = next_actions(r)
    for w in r["warnings"]:
        w["fix"] = WARN_FIX.get(w["label"], "看涉及节点的报告")
    r["covers"] = [
        {"label": "节点成功", "display": f"{counts['ok']}/{counts['total']}", "good": counts["ok"] == counts["total"]},
        {"label": "整体 ΔmAP50", "display": (f"{key['delta']}" if key.get("delta") is not None else "—"), "sub": (f"CI [{key['ci'][0]}, {key['ci'][1]}]" if key.get("ci") else ""),
         "good": (key.get("ci") or [0, 0])[0] > 0 if key.get("ci") else None},
        {"label": "闭环后 Δ", "display": (f"{(key.get('ext') or {}).get('delta')}" if (key.get("ext") or {}).get("delta") is not None else "—"),
         "sub": (f"相对基础轮 {'+' if (key.get('base_vs_ext') or 0) >= 0 else ''}{key.get('base_vs_ext')}" if key.get("base_vs_ext") is not None else "闭环段未执行")},
        {"label": "最弱切片 Δ", "display": (f"{(key.get('target') or {}).get('delta')}" if key.get("target") else "—"), "sub": (key.get("target") or {}).get("slice", "")},
        {"label": "门禁", "display": ("—" if "gate_passed" not in key else "通过" if key["gate_passed"] else "不通过"), "good": key.get("gate_passed")},
        {"label": "可信度", "display": f"{counts['trusted']}/{counts['partial']}/{counts['untrusted']}", "sub": "可信 / 部分 / 不可作结论", "good": counts["untrusted"] == 0 and counts["partial"] == 0},
        {"label": "汇总结论等级", "display": "生产级" if r["production"] else "探索级", "sub": f"按节点结论汇总：生产级节点 {counts['production']}/{counts['ok']}（与报告节点自身的等级无关）", "good": r["production"]},
        {"label": "耗时", "display": fmt_s(r["duration_s"])},
    ]
    if key.get("grok_verdict"):
        r["covers"].insert(1, {"label": "顿悟", "display": key["grok_verdict"],
                               "sub": (f"step {key['grok_step']}" if isinstance(key.get("grok_step"), (int, float)) else "未标出步数"),
                               "good": key["grok_verdict"] == "已顿悟"})
    r["lake"] = {"ok": False, "note": "未入湖（--no-lake）"} if a.no_lake else write_lake(r)
    r.pop("nodes_full", None)
    write_json_atomic(os.path.join(a.out_dir, "report.json"), r)
    md, charts = to_md2(r)
    open(os.path.join(a.out_dir, "report.md"), "w", encoding="utf-8").write(md)
    bundle(a.out_dir, md, charts)
    print(f"实例 #{inst.get('id')}（{r['workflow']}）：{vz} —— {head}")
    for s in checks:
        print(f"  自检 [{s['status']}] {s['label']}：{s['detail']}")
    print(f"  可信度问题 {len(warns)} 类：" + "；".join(f"{w['label']}×{w['count']}" for w in warns))
    print(f"  {r['lake']['note']}")
    if r["compare"]:
        print(f"  对比实例 #{r['compare']['prev_instance']}：{r['compare'].get('note') or '—'}")


if __name__ == "__main__":
    main()
