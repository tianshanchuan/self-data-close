-- 第 3 条：B 组开发书、C 组测试书在训练资产里出现 0 次
select s.sample_id, s.book_id, s.split, c.role
from {{ source('novel', 'sft_samples') }} s
join {{ source('novel', 'chapters') }} c on c.book_id = s.book_id
where s.split = 'train' and c.role in ('dev', 'test', 'ood')
group by s.sample_id, s.book_id, s.split, c.role
