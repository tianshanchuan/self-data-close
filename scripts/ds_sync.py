#!/usr/bin/env python3
"""把主线链路同步为 DolphinScheduler 工作流（幂等：同名工作流先下线删除再重建并上线）。

每个节点是一个 SHELL 任务：调用控制台作业接口启动作业 → 轮询结论 → 判定为 fail 时让任务失败（工作流停在门禁处）。
前置条件（needs、湖仓门禁、湖内实体）仍由控制台在启动作业时强制，调度器只负责编排与重试。
依赖：DS 3.2（./start.sh scheduler）；.env 里的 DS_API / DS_USER / DS_PASS / DS_PROJECT / SDC_API_FOR_DS / SDC_ORCH_TOKEN。
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic  # noqa: E402  （同时加载 .env）

DS = os.environ.get("DS_API", "http://127.0.0.1:12345").rstrip("/") + "/dolphinscheduler"
API_FOR_DS = os.environ.get("SDC_API_FOR_DS", "http://host.docker.internal:8400")
TOKEN = os.environ.get("SDC_ORCH_TOKEN", "")
WF_NAME = "sdc-mainline"

# (节点名, 作业, 输入, 上游节点, fail 时是否继续)
# 输入 "instance" = 取本实例里上游节点的产出（实例内版本链闭合）；
# "pinned" = 取本实例入湖节点用的数据集版本（latest 只在第一个入湖节点解析一次，整条实例沿用，消除版本漂移）
I = "instance"
PIPELINE = [
    # ── 第一段：基础轮（当前数据集 → 训练 → 评测 → 决策）──
    ("ingest", "lakehouse.ingest", {"dataset": "latest"}, [], False),
    ("dbt-dataset", "quality.dbt", {"dataset": "pinned"}, ["ingest"], False),
    ("export", "lakehouse.read", {"dataset": "pinned"}, ["dbt-dataset"], False),
    ("train", "train.yolo-ft", {"lakehouse": I}, ["export"], False),
    ("eval", "eval.coco-map", {"lakehouse": I, "weights": I}, ["train"], True),
    ("slices", "eval.slices", {"eval": I}, ["eval"], True),
    ("shift", "eval.shift", {"eval": I}, ["eval"], True),
    ("ledger", "loop.badcase-ledger", {"slices": I}, ["slices"], True),
    ("requirement", "loop.requirement", {"slices": I, "shift": I, "ledger": I}, ["ledger", "shift"], True, {"targetslice": "small"}),
    ("gate", "eval.regression", {"metrics": I, "slices": I, "shift": I, "req": I}, ["slices", "shift"], True, {"targetslice": "small"}),
    # ── 第二段：闭环（按需求单挖难例 → 扩展集 → 入湖 → 重训 → 再评测 → 再过门禁）──
    ("mine", "mine.hard", {"dataset": "pinned", "weights": I, "req": I}, ["gate"], True),
    ("extend", "dataset.extend", {"base": "pinned", "pool": I}, ["mine"], True),
    ("ingest-ext", "lakehouse.ingest", {"ext": I}, ["extend"], False),
    ("dbt-ext", "quality.dbt", {"ext": I}, ["ingest-ext"], False),
    ("export-ext", "lakehouse.read", {"ext": I}, ["dbt-ext"], False),
    ("train-ext", "train.yolo-ft", {"lakehouse": I}, ["export-ext"], False),
    ("eval-ext", "eval.coco-map", {"lakehouse": I, "weights": I, "baseweight": "instance:train"}, ["train-ext"], True),
    ("slices-ext", "eval.slices", {"eval": I}, ["eval-ext"], True),
    ("shift-ext", "eval.shift", {"eval": I}, ["eval-ext"], True),
    # 随机对照分支
    ("extend-rand", "dataset.extend-rand", {"base": "pinned", "pool": I}, ["slices-ext", "shift-ext"], True),  # 串行：等定向组评测完再跑随机组（单 MPS）
    ("ingest-rand", "lakehouse.ingest", {"extrand": I}, ["extend-rand"], False),
    ("dbt-rand", "quality.dbt", {"extrand": I}, ["ingest-rand"], False),
    ("export-rand", "lakehouse.read", {"extrand": I}, ["dbt-rand"], False),
    ("train-rand", "train.yolo-ft", {"lakehouse": I}, ["export-rand"], False),
    ("eval-rand", "eval.coco-map", {"lakehouse": I, "weights": I, "baseweight": "instance:train"}, ["train-rand"], True),
    ("slices-rand", "eval.slices", {"eval": I}, ["eval-rand"], True),
    # 定向组 vs 随机组比较
    ("compare-arms", "eval.arm-compare", {"evaldirect": "instance:eval-ext", "evalrandom": "instance:eval-rand", "slicesdirect": "instance:slices-ext", "slicesrandom": "instance:slices-rand"}, ["slices-ext", "slices-rand"], True),
    ("gate-ext", "eval.regression", {"metrics": "instance:eval-ext", "slices": "instance:slices-ext", "shift": "instance:shift-ext", "req": I}, ["slices-ext", "shift-ext", "compare-arms"], True, {"targetslice": "small"}),
    ("rounds", "loop.rounds", {"gate": I}, ["gate-ext"], True),
    ("release", "release.promote", {"gate": I}, ["rounds"], True),
    ("marts", "lakehouse.loop", {"gate": I, "ledger": I, "mining": I, "rounds": I}, ["release"], False),
    ("dbt-marts", "quality.dbt", {}, ["marts"], False),
    # 流水线总报告：汇总本实例所有节点（中途失败时由控制台在实例结束后自动补报告）
    ("report", "pipeline.report", {}, ["dbt-marts"], True),
]

# 配方对照：同一份湖仓导出、同种子，三组配方并行训练 + 评测，最后汇总成一份总报告（不过门禁、不发布）
RECIPES = [
    ("a", {"freeze": 10, "optimizer": "auto"}),                       # 现行配方（对照基线）
    ("b", {"freeze": 20, "optimizer": "SGD", "lr0": 0.001, "warmup": 1}),  # 冻结更多 + 小学习率
    ("c", {"freeze": 0, "optimizer": "AdamW", "lr0": 0.0002, "warmup": 1}), # 全量微调 + AdamW 小学习率
]
RECIPE = [
    ("ingest", "lakehouse.ingest", {"dataset": "latest"}, [], False),
    ("dbt-dataset", "quality.dbt", {"dataset": "pinned"}, ["ingest"], False),
    ("export", "lakehouse.read", {"dataset": "pinned"}, ["dbt-dataset"], False),
]
for _k, _p in RECIPES:
    # 三个训练节点串行（共用一张 GPU / MPS）：b 依赖 a、c 依赖 b
    _up = ["export"] if _k == "a" else [f"eval-{RECIPES[[x for x, _ in RECIPES].index(_k) - 1][0]}"]
    RECIPE.append((f"train-{_k}", "train.yolo-ft", {"lakehouse": "instance"}, _up, False, _p))
    RECIPE.append((f"eval-{_k}", "eval.coco-map", {"lakehouse": "instance", "weights": "instance"}, [f"train-{_k}"], True))
RECIPE.append(("report", "pipeline.report", {}, [f"eval-{RECIPES[-1][0]}"], True))

# 环视闭环（nuScenes 2D）：多传感器对齐 + 场景标签 + 3D→2D 建集 → 入湖/门禁/导出 → 训练 → 评测/切片 → 开环规划
# 复用 COCO 的训练/评测/切片/门禁作业，数据集换成 nuScenes 2D（nuscenes 输入取代基础 dataset）。
SURROUND = [
    ("sync", "collect.nuscenes-sync", {}, [], False),
    ("tags", "quality.nuscenes-scene-tags", {}, ["sync"], True),
    ("build", "dataset.nuscenes-2d", {}, ["sync"], False),
    ("ingest", "lakehouse.ingest", {"nuscenes": "latest"}, ["build"], False),
    ("dbt-dataset", "quality.dbt", {"nuscenes": "pinned"}, ["ingest"], False),
    ("export", "lakehouse.read", {"nuscenes": "pinned"}, ["dbt-dataset"], False),
    ("train", "train.yolo-ft", {"lakehouse": I}, ["export"], False),
    ("eval", "eval.coco-map", {"lakehouse": I, "weights": I}, ["train"], True),
    ("slices", "eval.slices", {"eval": I}, ["eval"], True),
    ("planning", "eval.nuscenes-planning", {}, ["sync"], True),
    ("report", "pipeline.report", {}, ["slices", "planning"], True),
]

# Grokking：生成模运算表 → 训练 → 顿悟曲线 → 超参扫描 → 总报告。扫描排在训练后面，避免两份训练同时占 MPS。
GROK_OK = ["已顿悟", "尚未顿悟", "训练不足"]  # 这三态都是实验结果，不是节点故障；故障仍是 verdict=fail
GROK = [
    ("grok-gen", "grok.gen-algo", {}, [], False, {"p": 97, "op": "add", "train_frac": 0.5, "seed": 42}),
    ("grok-train", "grok.train", {"dataset": I}, ["grok-gen"], False, {"steps": 20000, "weight_decay": 1, "lr": 0.001, "log_every": 100}, GROK_OK),
    ("grok-curve", "grok.curve", {"train": I}, ["grok-train"], False, None, GROK_OK),
    ("grok-sweep", "grok.sweep", {"dataset": I}, ["grok-curve"], False, {"sweep_dim": "weight_decay", "steps_per_run": 5000}, GROK_OK),
    ("report", "pipeline.report", {}, ["grok-sweep"], True),
]

# 算术涌现：算式语料 → 小GPT训练 → 涌现曲线 → 总报告。训练是单条长任务，不并行扫描（项目E没有扫描节点）。
ARITH_OK = ["已涌现", "尚未涌现", "训练不足"]  # 同 GROK_OK：三态是实验结果，故障仍是 verdict=fail
ARITH = [
    ("arith-gen", "arith.gen", {}, [], False, {"op": "add", "digits": 4, "n_total": 200000, "train_frac": 0.9, "seed": 42}),
    ("arith-train", "arith.train", {"dataset": I}, ["arith-gen"], False, {"steps": 20000, "d_model": 384, "n_layers": 6, "n_heads": 6, "weight_decay": 0.1, "lr": 0.0003, "batch": 256, "log_every": 200}, ARITH_OK),
    ("arith-curve", "arith.curve", {"train": I}, ["arith-train"], False, None, ARITH_OK),
    ("report", "pipeline.report", {}, ["arith-curve"], True),
]
# 冒烟工作流：只验证「调度器 → 控制台」回调链路（几分钟跑完，不训练）
SMOKE = [
    ("dbt-dataset", "quality.dbt", {"dataset": "latest"}, [], False),
    # smoke 没有入湖节点：pinned 无从解析，必须用 latest（与 dbt-dataset 同口径）
    ("export", "lakehouse.read", {"dataset": "latest"}, ["dbt-dataset"], False),
]


class DSClient:
    def __init__(self):
        self.cookie = None

    def req(self, method, path, form=None, query=None):
        url = DS + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        r = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/x-www-form-urlencoded")
        if self.cookie:
            r.add_header("Cookie", f"sessionId={self.cookie}")
            r.add_header("sessionId", self.cookie)
        # 删除带历史实例的工作流 / 创建大工作流在 DS 里可能要几十秒；超时放宽到 120 秒，读超时重试一次
        t0 = time.time()
        for attempt in (1, 2):
            try:
                with urllib.request.urlopen(r, timeout=120) as resp:
                    j = json.loads(resp.read() or b"{}")
                break
            except TimeoutError:
                if attempt == 2 or method != "GET":
                    raise RuntimeError(f"{method} {path} 超时（{int(time.time() - t0)} 秒）")
        print(f"  · {method} {path.split('?')[0]} {time.time() - t0:.1f}s", flush=True)
        if j.get("code") not in (0, None):
            raise RuntimeError(f"{method} {path} → {j.get('code')} {j.get('msg')}")
        return j.get("data")

    def login(self):
        d = self.req("POST", "/login", {"userName": os.environ.get("DS_USER", "admin"), "userPassword": os.environ.get("DS_PASS", "")})
        self.cookie = d["sessionId"]


def shell_for(job, inputs, project, allow_fail, params=None, ok_extra=None):
    # 实例号 / 节点编码由调度器在执行前替换（内置参数），控制台据此把运行绑定到本次实例
    body = json.dumps({"projectId": project, "inputs": inputs, **(params or {}),
                       "orch": {"instance": "${system.workflow.instance.id}", "task": "${system.task.definition.code}",
                                "workflow": "${system.workflow.definition.code}"}}, ensure_ascii=False)
    ok_set = "pass|warn" + ("|fail" if allow_fail else "") + "".join("|" + v for v in (ok_extra or []))
    return f"""set -u
API='{API_FOR_DS}'
# 令牌来自工作流全局参数 SDC_TOKEN（同步时写入，节点脚本里不再出现明文）
TOK='${{SDC_TOKEN}}'
[ -n "$TOK" ] && [ "$TOK" != '$''{{SDC_TOKEN}}' ] || {{ echo "工作流全局参数 SDC_TOKEN 未设置：重新运行「同步主线到 DolphinScheduler」"; exit 1; }}
H="X-SDC-Token: $TOK"
command -v curl >/dev/null 2>&1 || {{ echo "调度器容器里没有 curl（运行 scripts/ds_run.py 会自动安装）"; exit 1; }}
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  R=$(curl -s -X POST -H "$H" -H 'Content-Type: application/json' -d '{body}' "$API/api/jobs/{job}/run")
  echo "$R" | grep -q '"skipped":true' && {{ echo "本实例跳过 {job}：$(echo "$R" | grep -o '"reason":"[^"]*"')"; exit 0; }}
  echo "$R" | grep -q '"ok":true' && break
  echo "启动 {job} 失败或忙：$R"; echo "$R" | grep -q '409\\|正在运行' || exit 1; sleep 30
done
# 取响应里「第一个」runId（本次运行）；贪婪 sed 会取到最后一个——输入血缘里上游运行的 runId
RID=$(echo "$R" | grep -o '"runId":"[^"]*"' | head -1 | cut -d'"' -f4)
[ -n "$RID" ] || {{ echo "没有拿到 runId：$R"; exit 1; }}
echo "run $RID 已启动：$API/#/run/$RID"
while :; do
  sleep 15
  C=$(curl -s -H "$H" "$API/api/runs/$RID/conclusion")
  V=$(echo "$C" | grep -o '"verdict":"[^"]*"' | head -1 | cut -d'"' -f4)
  [ -n "$V" ] && [ "$V" != "pending" ] && break
done
echo "结论：$V"
echo "$V" | grep -Eq '^({ok_set})$' || {{ echo "判定 $V：工作流在此停止"; exit 1; }}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--project-id", default=os.environ.get("projectId", "default"))
    ap.add_argument("--pipeline", choices=["mainline", "smoke", "recipe", "surround", "grok", "arith"], default="mainline")
    args = ap.parse_args()
    global PIPELINE, WF_NAME
    if args.pipeline == "smoke":
        PIPELINE, WF_NAME = SMOKE, "sdc-smoke"
    elif args.pipeline == "recipe":
        PIPELINE, WF_NAME = RECIPE, "sdc-recipe"
    elif args.pipeline == "surround":
        PIPELINE, WF_NAME = SURROUND, "sdc-surround"
    elif args.pipeline == "grok":
        PIPELINE, WF_NAME = GROK, "sdc-grok"
    elif args.pipeline == "arith":
        PIPELINE, WF_NAME = ARITH, "sdc-arith"
    # 工作流名按控制台项目隔离：同名会让后同步的项目覆盖先同步的项目（节点里的 projectId 被改写，原项目看不到这条工作流）
    LEGACY_NAME = WF_NAME
    WF_NAME = f"{LEGACY_NAME}-{args.project_id}"
    report = {"task": "同步主线到 DolphinScheduler", "workflow": WF_NAME, "pipeline": args.pipeline, "ok": False}
    try:
        if not TOKEN:
            raise RuntimeError(".env 里没有 SDC_ORCH_TOKEN（调度器回调控制台需要它）")
        ds = DSClient()
        ds.login()
        pname = os.environ.get("DS_PROJECT", "self-data-close")
        lst = ds.req("GET", "/projects", query={"pageSize": 100, "pageNo": 1, "searchVal": pname})
        proj = next((p for p in (lst or {}).get("totalList", []) if p["name"] == pname), None)
        if not proj:
            proj = ds.req("POST", "/projects", {"projectName": pname, "description": "self-data-close 主线编排（由控制台同步生成）"})
        pc = proj["code"]
        wfs = ds.req("GET", f"/projects/{pc}/process-definition", query={"pageSize": 100, "pageNo": 1, "searchVal": WF_NAME})
        existing = next((w for w in (wfs or {}).get("totalList", []) if w["name"] == WF_NAME), None)
        if not existing:
            # 迁移：旧版不带项目后缀的同名工作流，若节点全部属于本项目，就原地改名接管（保留历史实例与报告）
            old = ds.req("GET", f"/projects/{pc}/process-definition", query={"pageSize": 100, "pageNo": 1, "searchVal": LEGACY_NAME})
            legacy = next((w for w in (old or {}).get("totalList", []) if w["name"] == LEGACY_NAME), None)
            if legacy:
                lf = ds.req("GET", f"/projects/{pc}/process-definition/{legacy['code']}") or {}
                mark = json.dumps({"projectId": args.project_id}, ensure_ascii=False)[1:-1]
                scripts = []
                for t in lf.get("taskDefinitionList", []):
                    tp = t.get("taskParams")
                    tp = json.loads(tp) if isinstance(tp, str) else (tp or {})
                    scripts.append(str(tp.get("rawScript", "")))
                if scripts and all(mark in s for s in scripts):
                    existing = legacy
                    report["migratedFrom"] = LEGACY_NAME
                    print(f"  接管旧工作流 {LEGACY_NAME}（编码 {legacy['code']}）→ 改名为 {WF_NAME}", flush=True)
        # 原地更新：同名工作流已存在就沿用它的编码和节点编码（历史实例、报告对比都挂在这个编码上），不再删掉重建
        old_codes = {}
        if existing:
            insts = ds.req("GET", f"/projects/{pc}/process-instances", query={"pageSize": 20, "pageNo": 1, "processDefineCode": existing["code"]})
            busy = [x for x in (insts or {}).get("totalList", []) if str(x.get("processDefinitionCode")) == str(existing["code"])
                    and any(k in str(x.get("state")) for k in ("RUNNING", "SUBMITTED", "READY", "SERIAL_WAIT", "DELAY", "DISPATCH"))]
            if busy:
                raise RuntimeError(f"工作流 {WF_NAME} 有实例 #{busy[0]['id']} 正在运行（{busy[0]['state']}），等它结束再同步")
            full = ds.req("GET", f"/projects/{pc}/process-definition/{existing['code']}")
            old_codes = {t["name"]: t["code"] for t in (full or {}).get("taskDefinitionList", [])}
            if existing.get("releaseState") == "ONLINE":
                ds.req("POST", f"/projects/{pc}/process-definition/{existing['code']}/release", {"releaseState": "OFFLINE"})
        need = [n[0] for n in PIPELINE if n[0] not in old_codes]
        fresh = ds.req("GET", f"/projects/{pc}/task-definition/gen-task-codes", query={"genNum": len(need)}) if need else []
        code_of = {n[0]: old_codes.get(n[0]) for n in PIPELINE}
        for name, c in zip(need, fresh):
            code_of[name] = c
        report["mode"] = "update" if existing else "create"
        report["reusedTasks"] = len(PIPELINE) - len(need)
        report["newTasks"] = need
        def build(variant):
            tasks, rels, locs = [], [], []
            for k, node in enumerate(PIPELINE):
                name, job, inputs, ups, allow_fail = node[:5]
                jp = node[5] if len(node) > 5 else None
                ok_extra = node[6] if len(node) > 6 else None
                c = code_of[name]
                inputs = {k: (f"instance:{code_of[v.split(':', 1)[1]]}" if isinstance(v, str) and v.startswith("instance:") else v) for k, v in inputs.items()}
                params = {"localParams": [], "rawScript": shell_for(job, inputs, args.project_id, allow_fail, jp, ok_extra), "resourceList": []}
                t = {
                    "code": c, "name": name, "description": f"sdc job {job}", "taskType": "SHELL",
                    "taskParams": json.dumps(params, ensure_ascii=False) if variant == "params-str" else params,
                    "flag": "YES", "taskPriority": "MEDIUM", "workerGroup": "default",
                    "failRetryTimes": 0, "failRetryInterval": 1, "delayTime": 0, "environmentCode": -1,
                    "timeoutFlag": "CLOSE", "timeoutNotifyStrategy": "", "timeout": 0,
                    # DS 3.2 新增字段（缺省时部分版本会判参数非法）
                    "isCache": "NO", "cpuQuota": -1, "memoryMax": -1, "taskExecuteType": "BATCH", "taskGroupId": 0, "taskGroupPriority": 0,
                }
                tasks.append(t)
                for u in ups or [None]:
                    rels.append({"name": "", "preTaskCode": code_of[u] if u else 0, "preTaskVersion": 0, "postTaskCode": c,
                                 "postTaskVersion": 0, "conditionType": "NONE", "conditionParams": {}})
                locs.append({"taskCode": c, "x": 80 + 220 * k, "y": 120})
            return tasks, rels, locs

        attempts = []
        wf = None
        for variant in ("full", "params-str"):
            tasks, rels, locs = build(variant)
            form = {
                "name": WF_NAME, "description": f"sdc {args.pipeline} · project {args.project_id} (generated by console)",
                "globalParams": json.dumps([{"prop": "SDC_TOKEN", "direct": "IN", "type": "VARCHAR", "value": TOKEN}]), "locations": json.dumps(locs), "timeout": 0, "executionType": "PARALLEL",
                "taskRelationJson": json.dumps(rels), "taskDefinitionJson": json.dumps(tasks, ensure_ascii=False)}
            try:
                if existing:
                    form["releaseState"] = "OFFLINE"
                    wf = ds.req("PUT", f"/projects/{pc}/process-definition/{existing['code']}", form) or {}
                    wf["code"] = existing["code"]
                else:
                    wf = ds.req("POST", f"/projects/{pc}/process-definition", form)
                attempts.append({"variant": variant, "ok": True})
                break
            except Exception as e:  # noqa: BLE001
                attempts.append({"variant": variant, "ok": False, "error": str(e)[:200]})
                print(f"  创建失败（{variant}）：{e}")
        report["attempts"] = attempts
        if wf is None:
            # 诊断：最小工作流（1 个 echo 任务）能不能建——区分「接口/鉴权问题」和「任务字段问题」
            pc1 = ds.req("GET", f"/projects/{pc}/task-definition/gen-task-codes", query={"genNum": 1})[0]
            probe_t = [{"code": pc1, "name": "probe", "description": "", "taskType": "SHELL",
                        "taskParams": {"localParams": [], "rawScript": "echo ok", "resourceList": []},
                        "flag": "YES", "taskPriority": "MEDIUM", "workerGroup": "default", "failRetryTimes": 0, "failRetryInterval": 1,
                        "delayTime": 0, "environmentCode": -1, "timeoutFlag": "CLOSE", "timeoutNotifyStrategy": "", "timeout": 0,
                        "isCache": "NO", "cpuQuota": -1, "memoryMax": -1, "taskExecuteType": "BATCH"}]
            probe_r = [{"name": "", "preTaskCode": 0, "preTaskVersion": 0, "postTaskCode": pc1, "postTaskVersion": 0, "conditionType": "NONE", "conditionParams": {}}]
            try:
                pw = ds.req("POST", f"/projects/{pc}/process-definition", {
                    "name": "sdc-probe", "description": "", "globalParams": "[]",
                    "locations": json.dumps([{"taskCode": pc1, "x": 100, "y": 100}]), "timeout": 0, "executionType": "PARALLEL",
                    "taskRelationJson": json.dumps(probe_r), "taskDefinitionJson": json.dumps(probe_t)})
                report["probe"] = "最小工作流可以创建 → 问题在主线任务的脚本内容/字段"
                ds.req("DELETE", f"/projects/{pc}/process-definition/{pw['code']}")
            except Exception as e:  # noqa: BLE001
                report["probe"] = f"最小工作流也创建失败 → 接口参数/版本问题：{str(e)[:200]}"
            print("  诊断：" + report["probe"])
            raise RuntimeError("创建工作流失败：" + " | ".join(a.get("error", "") for a in attempts))
        ds.req("POST", f"/projects/{pc}/process-definition/{wf['code']}/release", {"releaseState": "ONLINE"})
        report.update({"ok": True, "project": pname, "projectCode": pc, "workflowCode": wf["code"], "nodes": len(tasks),
                       "edges": len([r for r in rels if r["preTaskCode"]]), "variant": attempts[-1]["variant"], "release": "ONLINE",
                       "ui": os.environ.get("DS_UI", ""), "apiForDs": API_FOR_DS, "sdcProject": args.project_id})
        print(f"已同步：项目 {pname} · 工作流 {WF_NAME}（{len(tasks)} 节点，{'原地更新，编码 ' + str(wf['code']) + ' 不变，沿用 ' + str(report['reusedTasks']) + ' 个节点编码' if existing else '新建'}）· 已上线")
    except Exception as e:  # noqa: BLE001
        report["error"] = str(e)[:300]
        try:  # 更新失败：把原工作流恢复上线，不让它停在下线状态
            if "existing" in dir() and existing:
                ds.req("POST", f"/projects/{pc}/process-definition/{existing['code']}/release", {"releaseState": "ONLINE"})
                report["restored"] = "原工作流已恢复上线（定义未变）"
        except Exception:  # noqa: BLE001
            pass
        print(f"同步失败：{report['error']}")
    report["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write_json_atomic(args.out, report)
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
