# 07 API 契约

> 共 **47** 条路由（含 1 条 DS 代理、1 条 404 兜底），完整清单见 `assets/api.json`。
> 复刻时以本表为准；路径、方法、状态码不得改动，否则前端与调度器同时失效。

## 7.1 通用约定

| 项 | 规格 | 锚点 |
|---|---|---|
| 前缀 | 全部 `/api/*` | — |
| 编码 | `Content-Type: application/json; charset=utf-8` | `server.js:117` |
| 缓存 | 所有 JSON 响应带 `Cache-Control: no-store` | `server.js:120` |
| 成功体 | `{ ok: true, ...payload }` | — |
| 失败体 | `{ ok: false, error: "<人类可读中文>" }` | `server.js:126` |
| 请求体上限 | 2 MB | `server.js:130` |
| POST 编码要求 | 必须 `application/json`，否则 415 | `server.js:3685` |

### 访问控制（两层）

1. **来源限制**：`Host` 必须是 localhost / 127.0.0.1，否则 403 `forbidden: only localhost is allowed`（`server.js:3682`）。
2. **调度器回调例外**：当 `Host = host.docker.internal[:port]` **且** `x-sdc-token === SDC_ORCH_TOKEN` **且** 路径属于 `/api/jobs/:id/run` 或 `/api/runs/:id(/conclusion)` 时放行（`server.js:3678-3681`）。

**安全默认**：未设置 `SDC_ORCH_TOKEN` 时，容器侧回调一律 403。**禁止**为「方便」放开来源限制。

## 7.2 路由总表

| ID | 方法 | 路径 | 匹配 | 行号 |
|---|---|---|---|---|
| A-01 | GET | `/api/dbt/cases` | 全等 | 3525 |
| A-02 | POST | `/api/dbt/cases/edit-mode` | 全等 | 3556 |
| A-03 | GET | `/api/dbt/cases/:name[/toggle]` | 正则 | 3565 |
| A-04 | POST | `/api/dbt/cases` | 全等 | 3591 |
| A-05 | POST | `/api/jobs/:id/run` | 正则 | 3691 |
| A-06 | GET | `/api/runs` | 全等 | 3812 |
| A-07 | GET | `/api/runs/:id` | 正则 | 3846 |
| A-08 | POST | `/api/runs/:id/conclusion/llm` | 正则 | 3878 |
| A-09 | GET | `/api/runs/:id/conclusion` | 正则 | 3898 |
| A-10 | GET | `/api/runs/:id/report.html` | 正则 | 3913 |
| A-11 | GET | `/api/conclusions` | 全等 | 3934 |
| A-12 | GET | `/api/runs/:id/log` | 正则 | 3957 |
| A-13 | GET | `/api/runs/:id/stream` | 正则 | 3983 |
| A-14 | POST | `/api/runs/:id/kill` | 正则 | 4045 |
| A-15 | GET | `/api/jobs` | 全等 | 4078 |
| A-16 | GET | `/api/health` | 全等 | 4091 |
| A-17 | GET | `/api/inventory` | 全等 | 4101 |
| A-18 | GET | `/api/artifacts` | 全等 | 4106 |
| A-19 | GET | `/api/config` | 全等 | 4132 |
| A-20 | GET | `/api/services` | 全等 | 4147 |
| A-21 | GET | `/api/iceberg/namespaces` | 全等 | 4157 |
| A-22 | GET | `/api/iceberg/tables` | 全等 | 4165 |
| A-23 | POST | `/api/query` | 全等 | 4177 |
| A-24 | GET | `/api/projects` | 全等 | 4201 |
| A-25 | POST | `/api/projects` | 全等 | 4204 |
| A-26 | GET / PATCH | `/api/projects/:id` | 正则 | 4225 |
| A-27 | GET | `/api/assets/:id` | 正则 | 4271 |
| A-28 | GET | `/api/assets/:id/preview` | 正则 | 4277 |
| A-29 | POST | `/api/assets/:id/query` | 正则 | 4284 |
| A-30 | GET | `/api/preview-image` | 全等 | 4315 |
| A-31 | GET | `/api/assets/:id/file` | 正则 | 4352 |
| A-32 | GET | `/api/alerts` | 全等 | 4371 |
| A-33 | POST | `/api/alerts/read` | 全等 | 4374 |
| A-34 | GET | `/api/projects/:id/pipeline-reports` | 正则 | 4385 |
| A-35 | GET | `/api/projects/:id/pipeline-reports/:v` | 正则 | 4390 |
| A-36 | GET | `/api/projects/:id/pipeline-reports/:v/bundle.zip` | 正则 | 4404 |
| A-37 | GET | `/api/projects/:id/orchestration` | 正则 | 4416 |
| A-38 | POST | `/api/projects/:id/orchestration/run` | 正则 | 4425 |
| A-39 | GET | `/api/ds/session` | 全等 | 4455 |
| A-40 | POST | `/api/ds/login` | 全等 | 4479 |
| A-41 | GET | `/api/code/list` | 全等 | 4495 |
| A-42 | GET | `/api/code` | 全等 | 4498 |
| A-43 | POST | `/api/code/save` | 全等 | 4511 |
| A-44 | GET | `/api/code/backups` | 全等 | 4563 |
| A-45 | POST | `/api/code/restore` | 全等 | 4569 |
| A-46 | GET | `/api/ds/*` | 前缀转发 | 4489 |
| A-47 | ALL | `/api/*` | 404 兜底 | 4607 |

## 7.3 核心接口详述

### A-05 `POST /api/jobs/:id/run` — 启动运行

请求：

```json
{
  "projectId": "default",
  "params": { "LIMIT": "1500", "SEED": "42" },
  "inputs": { "dataset": { "version": 3 } },
  "instance": "19"
}
```

响应 200：`{ ok:true, run:{ runId, jobId, status:"running", startedAt, ... } }`

| 状态码 | 场景 | error 文案（原文） |
|---|---|---|
| 400 | 参数类型非法 / 枚举外 | `参数 X 必须是整数` |
| 403 | 非本机来源 | `forbidden: only localhost is allowed` |
| 404 | 作业不存在 | `作业不存在` |
| 409 | 同作业运行中 / 湖仓互斥 | `该作业正在运行` / `湖仓作业正在运行：<jobId>` |
| 409 | 前置条件未满足 | `前置条件未满足：依赖作业「X」在本项目还没有成功运行过…` |
| 415 | Content-Type 非 JSON | `Content-Type must be application/json` |

**幂等性**：不幂等。重复调用会产生新 runId（或被 409 拒绝）。

### A-13 `GET /api/runs/:id/stream` — 日志 SSE

```
Content-Type: text/event-stream
event: log
data: {"start":0,"text":"..."}

event: end
data: {"end":true,"status":"success"}
```

| 参数 | 说明 |
|---|---|
| `from` | 起始字节偏移；缺省 0。服务端从该偏移补发，保证续传不丢不重 |

**必须**：客户端断线重连时带上最后收到的 `start + text.length` 作为 `from`。

### A-14 `POST /api/runs/:id/kill` — 终止

先 SIGTERM 进程组，8 秒后 SIGKILL。响应 `{ok:true}`；run 不存在 404。

### A-23 `POST /api/query` — SQL 工作台

```json
{ "sql": "SELECT * FROM demo.marts.rounds LIMIT 10", "limit": 100 }
```

响应：`{ ok:true, columns:[...], rows:[[...]], ms:123, engine:"trino" }`
**必须**：只允许 `SELECT`/`WITH`/`DESCRIBE`/`SHOW`；写语句在 `SDC_SQL_WRITE!=1` 时 403。

### A-38 `POST /api/projects/:id/orchestration/run` — 运行整条工作流

请求 `{ workflowCode, instance? }`；响应 `{ ok:true, instance:{id,state} }`。
**必须**：同一工作流同时只允许一个实例在跑（409）。

### A-36 `bundle.zip` — 报告导出

返回 `application/zip`，含 `report.md` + `charts/*.svg` + `facts.json`；`Cache-Control: no-store`；不存在时 404。

## 7.4 前端实际使用的接口

| 视图 | 依赖 |
|---|---|
| V-01 概览 | A-15 A-06 A-16 |
| V-02/V-03 项目 | A-24 A-25 A-26 A-32 A-33 A-34 A-37 A-38 |
| V-04 站点 | A-15 A-06 A-18 A-09 |
| V-05 湖仓 | A-20 A-21 A-22 A-23 A-28 |
| V-06 观测 | A-06 A-07 A-11 |
| V-07 运行报告 | A-07 A-09 A-12 A-13 A-10 |
| V-09 dbt 用例 | A-01 A-02 A-03 A-04 |
| V-10 总报告 | A-34 A-35 A-36 |
| V-13 评测台 | A-26 A-28 A-29 |
| V-14 代码 | A-41 A-42 A-43 A-44 A-45 |

**已知冗余**：A-11 `/api/conclusions` 前端从未调用（README 声称在用）。复刻时**必须保留**（供外部脚本），但不得在文档里声称前端依赖它。

## 7.5 复刻验收

- [ ] 47 条路由全部可达；未知 `/api/x` 返回 404 + `{ok:false,error:"接口不存在"}`。
- [ ] 所有 JSON 响应含 `Cache-Control: no-store`。
- [ ] 非本机 `Host` 请求返回 403；带正确 `x-sdc-token` 且 Host 为 `host.docker.internal` 时可回调。
- [ ] POST 不带 JSON Content-Type 返回 415。
- [ ] SSE 断线后带 `from` 重连，日志无重复、无缺失。
- [ ] `/api/query` 拒绝 `DROP`/`INSERT` 语句。
