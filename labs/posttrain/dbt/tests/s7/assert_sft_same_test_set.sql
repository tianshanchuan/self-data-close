-- 第 7 步：所有方案都在同样多的 test 题上评测，配对比较才成立
select run, n_test from {{ source('posttrain', 'sft_runs') }}
where split = 'test' and n_test <> (select max(n_test) from {{ source('posttrain', 'sft_runs') }} where split = 'test')
