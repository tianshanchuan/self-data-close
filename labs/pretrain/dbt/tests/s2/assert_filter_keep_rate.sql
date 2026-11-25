-- 第 2 步：启发式过滤的保留率必须在 [50%, 98%]。太低说明规则过严或数据源坏了；太高说明规则没起作用
select keep_rate
from (
  select avg(case when kept then 1.0 else 0.0 end) as keep_rate
  from {{ source('pretrain', 'docs_filtered') }}
) t
where keep_rate < 0.5 or keep_rate > 0.98
