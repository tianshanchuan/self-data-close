-- Flink SQL 聚合作业（可编辑）：datagen 生成传感器事件 → 按传感器分组计数 → filesystem sink。
-- 由 scripts/stream_flink.py 通过 sql-client.sh -f 非交互提交（批模式，避免 filesystem sink 不支持 changelog 的限制）。
-- 事件条数由作业参数 --rows 注入（模板渲染）。窗口版需 Kafka 连接器 + upsert sink，属扩展练习。

SET 'execution.runtime-mode' = 'batch';
SET 'parallelism.default' = '1';
SET 'pipeline.name' = 'sdc-sensor-aggregation';

CREATE TABLE sensor_events (
  k   INT,
  val DOUBLE
) WITH (
  'connector' = 'datagen',
  'number-of-rows' = '400',
  'rows-per-second' = '200',
  'fields.k.min' = '0',
  'fields.k.max' = '4',
  'fields.val.min' = '0',
  'fields.val.max' = '100'
);

CREATE TEMPORARY VIEW events AS
SELECT CONCAT('sensor-', CAST(k AS STRING)) AS sensor, val FROM sensor_events;

CREATE TABLE sensor_counts (
  sensor STRING,
  cnt BIGINT,
  avg_val DOUBLE
) WITH (
  'connector' = 'filesystem',
  'path' = 'file:///opt/flink/jobs/out/sensor_counts',
  'format' = 'csv'
);

INSERT INTO sensor_counts SELECT sensor, COUNT(*) AS cnt, AVG(val) AS avg_val FROM events GROUP BY sensor;
