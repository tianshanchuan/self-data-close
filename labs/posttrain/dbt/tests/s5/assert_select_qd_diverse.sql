-- 第 5 步：qd 方案覆盖的主题数不能少于 quality 方案（否则"多样性"没有生效）
select q.topics as qd_topics, p.topics as quality_topics
from {{ source('posttrain', 'select_cards') }} q
cross join {{ source('posttrain', 'select_cards') }} p
where q.recipe = 'qd' and p.recipe = 'quality' and q.topics < p.topics
