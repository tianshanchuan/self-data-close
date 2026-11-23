#!/usr/bin/env python3
"""编排流水线页面上线：忽略 .workbuddy-ai → 提交 → 重启控制台 → 核对编排接口。"""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b

b.say("0 不再跟踪 .workbuddy-ai（其他 AI 工具的记忆文件，不属于项目代码）")
gi = os.path.join(b.ROOT, ".gitignore")
if ".workbuddy-ai/" not in open(gi, encoding="utf-8").read():
    open(gi, "a", encoding="utf-8").write("\n# 其他 AI 工具的本地记忆，不入库\n.workbuddy-ai/\n")
b.sh(["git", "rm", "-r", "--cached", "--quiet", ".workbuddy-ai"], cwd=b.ROOT, check=False)

b.say("1 提交")
b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
b.sh(["git", "commit", "-m", "feat: 项目页编排流水线（DS 工作流节点=紧凑作业卡片，叠加实例状态，运行整条工作流）；fix: 日志抽屉请求令牌、SSE 断线重连、轮询不清空未提交表单"], cwd=b.ROOT, check=False)

b.say("2 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务")
time.sleep(3)

b.say("3 核对编排接口")
d = b.http("GET", "/api/projects/p-4b7204/orchestration", timeout=60)
if not d.get("ok"):
    b.die(f"接口出错：{d}")
if d.get("reachable") is False:
    b.die(f"调度器不可达：{d.get('error')}（先 ./start.sh scheduler）")
wfs = d.get("workflows") or []
print(f"  工作流 {len(wfs)} 条：" + "、".join(f"{w['name']}（{len(w['tasks'])} 节点，{max([t['level'] for t in w['tasks']] or [0]) + 1} 列）" for w in wfs), flush=True)
inst = d.get("instance") or {}
nodes = d.get("nodes") or {}
print(f"  最新实例 #{inst.get('id')} {inst.get('state')} · 已关联运行的节点 {sum(1 for n in nodes.values() if n.get('runId'))}/{len(nodes)}", flush=True)
if not wfs:
    b.die("没有读到本项目的工作流")
b.say("完成 ✓ 打开 http://127.0.0.1:8400/#/data/p-4b7204 ，在「编排流水线」区块查看")
