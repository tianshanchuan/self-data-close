-- 第 1 步：固定评测集的指令不能出现在训练池里（按归一化指令指纹）
select h.split, h.conv_id, h.prompt_sha1
from {{ source('posttrain', 'heldout') }} h
join {{ source('posttrain', 'convs_raw') }} r on r.prompt_sha1 = h.prompt_sha1
