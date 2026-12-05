-- 第 1 条的推论：章角色必须和书的 group 对得上
-- A → train/val_block/buffer；B_train → 只有 train；B_dev → 只有 dev；C_test → 只有 test；C_ood → 只有 ood
select c.book_id, b.book_group, c.role, count(*) as n
from {{ source('novel', 'chapters') }} c
join {{ source('novel', 'books') }} b on b.book_id = c.book_id
where not (
  (b.book_group = 'A' and c.role in ('train', 'val_block', 'buffer')) or
  (b.book_group = 'B_train' and c.role = 'train') or
  (b.book_group = 'B_dev' and c.role = 'dev') or
  (b.book_group = 'C_test' and c.role = 'test') or
  (b.book_group = 'C_ood' and c.role = 'ood')
)
group by c.book_id, b.book_group, c.role
