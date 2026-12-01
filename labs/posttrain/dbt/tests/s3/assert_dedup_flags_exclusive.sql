-- 第 3 步：两级去重互斥，kept 等于两个标记都为假
select conv_id, dup_exact, dup_near, kept
from {{ source('posttrain', 'convs_dedup') }}
where (dup_exact and dup_near) or kept <> (not (dup_exact or dup_near))
