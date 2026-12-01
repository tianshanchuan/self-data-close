-- 第 3 步：保留下来的对话里，每个指令指纹只出现一次
select prompt_sha1, count(*) as n
from {{ source('posttrain', 'convs_dedup') }}
where kept group by prompt_sha1 having count(*) > 1
