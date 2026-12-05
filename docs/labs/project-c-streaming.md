# 项目 C · 流式增量 + 编排 + 回归门禁

> 平台内对应页面：`http://127.0.0.1:8400/#/labs`
> 耗时约 8–12 小时（2–3 天）；磁盘约 3GB；不需要 GPU。

## 1. 目标与交付物

把「实时采集 → 湖仓落表 → 质量门禁 → 调度编排 → 回归门禁 → 回流报告」串成生产级最小回路。

**交付物**：可复跑的 Kafka + Structured Streaming 链路、Iceberg 表、dbt 门禁报告、DolphinScheduler 工作流、回归门禁与回流报告。

## 2. 数据与许可证

- 默认用模拟传感器事件（生产/消费脚本自带）；可替换为 [NYC TLC 行程数据](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) 等公开流。
- 所有组件开源：Kafka（KRaft）、Trino、Iceberg REST、MinIO、dbt-trino、DolphinScheduler。

## 3. 步骤

### 步骤 1 · 创建项目
新建「流式数据回路」并切换为当前项目。

### 步骤 2 · 湖仓就绪
存储站 → 「启动湖仓栈」→「初始化演示表」。
检查点：服务入口四个探针全绿；SQL 工作台能查 `SELECT * FROM iceberg.warehouse.demo`。

### 步骤 3 · dbt 质量门禁
存储站 → 「数据质量门禁（dbt tests）」。
输出：`dbt_gate.json`（PASS/ERROR 计数与通过状态）。
检查点：`PASS=3 ERROR=0`，门禁通过；把 `warehouse.demo` 数据改坏（如插入 NULL id）可看到失败态。

### 步骤 4 · 启动流式栈
存储站 → 「启动 Kafka 流式栈」。
检查点：`docker ps` 能看到 `dataclose-kafka`。

### 步骤 5 · 写入与消费事件
存储站 → 「写入采集事件」→「消费并聚合」。
输出：消费者日志给出事件数、传感器分布、平均延迟。
检查点：200 条事件、三类传感器占比合理。

### 步骤 6 · Structured Streaming 聚合
存储站 → 「Structured Streaming 聚合」。
输出：Spark 控制台打印 5 秒窗口聚合表；首次会下载 Kafka 连接器 jar。
检查点：窗口聚合有数、查询能正常停止。

### 步骤 7 · 编排调度
打开 DolphinScheduler（`http://localhost:25333`，账号见 `.env` 的 `DS_USER` / `DS_PASS`）：
1. 新建项目；
2. 建工作流，加 Shell 任务调用：
   ```bash
   cd "<repo>"
   python3 scripts/stream_produce.py --count 200
   ```
3. 保存并上线，手动跑一次，在「编排调度」页查看实例状态。
检查点：DS 实例成功；控制台编排页能看到项目与实例。

### 步骤 8 · 回归门禁 + 回流报告
评测工作台 → 「回归门禁」（首跑建基线、再跑对比）；监控站 → 「生成回流监控报告」。
输出：`eval/regression.json`（门禁）、`monitor-report.json`（八站状态与缺口）。
检查点：门禁通过/失败明确；报告能定位哪个节点缺数据。

## 4. 验收标准

- [ ] 流式链路可从零复跑（up → produce → consume → spark）
- [ ] 湖仓表可查、dbt 门禁可复现
- [ ] DS 工作流能触发并成功
- [ ] 回归门禁与回流报告都有数字
- [ ] 能讲清「幂等写入、失败重试、质量断言、回归门禁」四件事

## 5. 面试讲法

「Kafka 单节点 + Structured Streaming 5 秒窗口聚合事件流，Iceberg 落表，dbt 断言做质量门禁，DolphinScheduler 每日编排，回归门禁在数据上线前卡掉掉点版本，最后用回流报告定位缺口。」

## 6. 常见问题

- **Kafka 起不来**：先确认 Docker/Colima 正常；`docker compose -f streaming/docker-compose.yml logs` 看日志。
- **stream.spark 首次很慢**：在下载 Kafka 连接器 jar（约 1 分钟），第二次就快。
- **DS 配置复杂**：本平台只做代理与实例查看，工作流定义在 25333 官方控制台完成。

## 7. 扩展

- 用 TLC 行程 Parquet 回放作为流源，按小时窗口做增量聚合；
- 把 dbt tests 接进 DolphinScheduler 的前置任务（质量不过不跑下游）；
- 加 Iceberg 快照/时间旅行对比增量前后数据。
