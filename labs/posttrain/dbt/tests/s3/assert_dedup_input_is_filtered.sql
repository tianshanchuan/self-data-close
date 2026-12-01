-- 第 3 步：去重的输入必须正好是第 2 步保留的那些对话
select coalesce(f.conv_id, d.conv_id) as conv_id, f.conv_id is null as extra_in_dedup
from (select conv_id from {{ source('posttrain', 'convs_filtered') }} where kept) f
full outer join {{ source('posttrain', 'convs_dedup') }} d on d.conv_id = f.conv_id
where f.conv_id is null or d.conv_id is null
