-- 第 5 步：任何方案都不能用到和固定评测集指令相同的对话
select c.recipe, c.conv_id
from {{ source('posttrain', 'select_convs') }} c
join {{ source('posttrain', 'convs_scored') }} s on s.conv_id = c.conv_id
join {{ source('posttrain', 'heldout') }} h on h.prompt_sha1 = s.prompt_sha1
