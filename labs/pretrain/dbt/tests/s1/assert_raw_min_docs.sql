-- 第 1 步：训练候选池至少要有 5 万篇，否则去重率、过滤率这些统计没有意义
select count(*) as docs
from {{ source('pretrain', 'docs_raw') }}
having count(*) < 50000
