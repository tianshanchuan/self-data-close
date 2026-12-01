-- 第 7 步：对比表里必须有基线这一行
select count(*) as baseline_rows from {{ source('posttrain', 'sft_compare') }}
where recipe = baseline having count(*) <> 1
