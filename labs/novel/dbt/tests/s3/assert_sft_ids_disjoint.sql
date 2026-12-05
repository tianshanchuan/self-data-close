-- 第 8 条：SFT 的 train / dev / test 三份样本 id 两两不相交
select a.sample_id, a.split as split_a, b.split as split_b
from {{ source('novel', 'sft_samples') }} a
join {{ source('novel', 'sft_samples') }} b on a.sample_id = b.sample_id and a.split < b.split
