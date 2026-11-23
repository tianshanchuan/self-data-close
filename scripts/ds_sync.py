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
PIPELINE = [
    ("ingest", "lakehouse.ingest", {"dataset": "latest"}, [], False),
    ("dbt-dataset", "quality.dbt", {}, ["ingest"], False),
    ("export", "lakehouse.read", {"dataset": "latest"}, ["dbt-dataset"], False),
    ("train", "train.yolo-ft", {"lakehouse": "latest"}, ["export"], False),
    ("eval", "eval.coco-map", {"lakehouse": "latest"}, ["train"], True),
    ("slices", "eval.slices", {}, ["eval"], True),
    ("shift", "eval.shift", {}, ["eval"], True),
    ("ledger", "loop.badcase-ledger", {}, ["slices"], True),
    ("requirement", "loop.requirement", {}, ["ledger", "shift"], True),
    ("gate", "eval.regression", {}, ["requirement"], True),
    ("rounds", "loop.rounds", {}, ["gate"], True),
    ("marts", "lakehouse.loop", {}, ["rounds"], False),
    ("dbt-marts", "quality.dbt", {}, ["marts"], False),
    # 流水线总报告：汇总本实例所有节点的报告（中途失败时调度器会结束实例、跑不到这里，由控制台在实例结束后自动补报告）
    ("report", "pipeline.report", {}, ["dbt-marts"], True),
]

# 冒烟工作流：只验证「调度器 → 控制台」回调链路（几分钟跑完，不训练）
SMOKE = [
    ("dbt-dataset", "quality.dbt", {"dataset": "latest"}, [], False),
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
        with urllib.request.urlopen(r, timeout=30) as resp:
            j = json.loads(resp.read() or b"{}")
        if j.get("code") not in (0, None):
            raise RuntimeError(f"{method} {path} → {j.get('code')} {j.get('msg')}")
        return j.get("data")

    def login(self):
        d = self.req("POST", "/login", {"userName": os.environ.get("DS_USER", "admin"), "userPassword": os.environ.get("DS_PASS", "")})
        self.cookie = d["sessionId"]


def shell_for(job, inputs, project, allow_fail):
    # 实例号 / 节点编码由调度器在执行前替换（内置参数），控制台据此把运行绑定到本次实例
    body = json.dumps({"projectId": project, "inputs": inputs,
                       "orch": {"instance": "${system.workflow.instance.id}", "task": "${system.task.definition.code}",
                                "workflow": "${system.workflow.definition.code}"}}, ensure_ascii=False)
    ok_set = "pass|warn|fail" if allow_fail else "pass|warn"
    return f"""set -u
API='{API_FOR_DS}'; TOK='{TOKEN}'
H="X-SDC-Token: $TOK"
command -v curl >/dev/null 2>&1 || {{ echo "调度器容器里没有 curl（运行 scripts/ds_run.py 会自动安装）"; exit 1; }}
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  R=$(curl -s -X POST -H "$H" -H 'Content-Type: application/json' -d '{body}' "$API/api/jobs/{job}/run")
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
  V=$(echo "$C" | grep -o '"verdict":"[a-z]*"' | head -1 | cut -d'"' -f4)
  [ -n "$V" ] && [ "$V" != "pending" ] && break
done
echo "结论：$V"
echo "$V" | grep -Eq '^({ok_set})$' || {{ echo "判定 $V：工作流在此停止"; exit 1; }}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--project-id", default=os.environ.get("projectId", "default"))
    ap.add_argument("--pipeline", choices=["mainline", "smoke"], default="mainline")
    args = ap.parse_args()
    global PIPELINE, WF_NAME
    if args.pipeline == "smoke":
        PIPELINE, WF_NAME = SMOKE, "sdc-smoke"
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
        for w in (wfs or {}).get("totalList", []):
            if w["name"] == WF_NAME:
                try:
                    ds.req("POST", f"/projects/{pc}/process-definition/{w['code']}/release", {"releaseState": "OFFLINE"})
                except Exception:  # noqa: BLE001
                    pass
                ds.req("DELETE", f"/projects/{pc}/process-definition/{w['code']}")
        codes = ds.req("GET", f"/projects/{pc}/task-definition/gen-task-codes", query={"genNum": len(PIPELINE)})
        code_of = {n[0]: c for n, c in zip(PIPELINE, codes)}
        def build(variant):
            tasks, rels, locs = [], [], []
            for k, (name, job, inputs, ups, allow_fail) in enumerate(PIPELINE):
                c = code_of[name]
                params = {"localParams": [], "rawScript": shell_for(job, inputs, args.project_id, allow_fail), "resourceList": []}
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
                "name": WF_NAME, "description": "sdc mainline (generated by console)",
                "globalParams": "[]", "locations": json.dumps(locs), "timeout": 0, "executionType": "PARALLEL",
                "taskRelationJson": json.dumps(rels), "taskDefinitionJson": json.dumps(tasks, ensure_ascii=False)}
            try:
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
        print(f"已同步：项目 {pname} · 工作流 {WF_NAME}（{len(tasks)} 节点）· 已上线")
    except Exception as e:  # noqa: BLE001
        report["error"] = str(e)[:300]
        print(f"同步失败：{report['error']}")
    report["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write_json_atomic(args.out, report)
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
