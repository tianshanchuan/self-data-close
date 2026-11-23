-- 流水线总报告断言：
-- 1) 每个实例的节点明细行数 = pipeline_runs.nodes_total（节点不多不少）；
-- 2) 节点成功数 = 明细里状态为 SUCCESS 的行数；
-- 3) 同一实例内节点名不重复；
-- 4) 判定为 pass 的实例不能有失败或未执行的节点。
with n as (
  select instance_id, count(*) as rows_n, count(distinct node) as distinct_n,
         sum(case when state = 'SUCCESS' then 1 else 0 end) as ok_n
  from {{ source('iceberg_marts', 'pipeline_nodes') }}
  group by instance_id
)
select r.instance_id, r.nodes_total, n.rows_n, r.nodes_ok, n.ok_n, n.distinct_n, r.verdict,
       case when n.rows_n is null then 'no_node_rows'
            when n.rows_n <> r.nodes_total then 'node_count_mismatch'
            when n.distinct_n <> n.rows_n then 'duplicate_node'
            when n.ok_n <> r.nodes_ok then 'ok_count_mismatch'
            else 'pass_with_failed_nodes' end as reason
from {{ source('iceberg_marts', 'pipeline_runs') }} r
left join n on n.instance_id = r.instance_id
where n.rows_n is null or n.rows_n <> r.nodes_total or n.distinct_n <> n.rows_n or n.ok_n <> r.nodes_ok
   or (r.verdict = 'pass' and (r.nodes_failed > 0 or r.nodes_missing > 0))
