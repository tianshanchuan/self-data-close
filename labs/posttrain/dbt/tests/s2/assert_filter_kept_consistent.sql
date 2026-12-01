-- 第 2 步：kept 必须等于"9 条规则都没命中"，removed_by 必须是第一个命中的规则
select conv_id, kept, removed_by
from {{ source('posttrain', 'convs_filtered') }}
where kept <> (not (r_empty or r_too_long or r_role_order or r_template_leak or r_refusal or r_truncated or r_repetition or r_non_english or r_echo))
   or (kept and removed_by is not null) or (not kept and removed_by is null)
