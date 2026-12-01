-- 第 2 步：保留下来的对话里不能有套话式拒答
select conv_id from {{ source('posttrain', 'convs_filtered') }}
where kept and r_refusal
