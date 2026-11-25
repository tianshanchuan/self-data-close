-- 第 2 步：单条规则在漏斗里删掉的文档不能超过总量的 30%。超过通常是阈值写错了（比如方向写反）
select removed_by, count(*) as removed, total
from {{ source('pretrain', 'docs_filtered') }}
cross join (select count(*) as total from {{ source('pretrain', 'docs_filtered') }}) t
where not kept
group by removed_by, total
having count(*) > 0.3 * total
