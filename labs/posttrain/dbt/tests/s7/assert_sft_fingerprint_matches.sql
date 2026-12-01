-- 第 7 步：训练用的数据指纹必须等于当前数据卡片的指纹；第 5 步重跑过而没重新训练时会报出来
select r.run, r.recipe, r.data_fingerprint, k.conv_ids_sha1
from {{ source('posttrain', 'sft_runs') }} r
join {{ source('posttrain', 'select_cards') }} k on k.recipe = r.recipe
where not r.eval_only and r.data_fingerprint <> k.conv_ids_sha1
