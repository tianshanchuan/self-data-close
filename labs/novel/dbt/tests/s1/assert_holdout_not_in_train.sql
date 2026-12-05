-- 第 2 条：A 组留出块及其缓冲章不进训练。
-- 训练侧只有 CPT（.bin 不在库里）和 SFT 样本；这里用 SFT 样本 → 事件段 → 章节 反查角色。
select s.sample_id, s.book_id, s.seg_idx, c.chapter_idx, c.role
from {{ source('novel', 'sft_samples') }} s
join {{ source('novel', 'segments') }} g
  on g.book_id = s.book_id and g.seg_idx = s.seg_idx
join {{ source('novel', 'chapters') }} c
  on c.book_id = g.book_id and c.chapter_idx = g.chapter_idx
where s.split = 'train'
  and c.role in ('val_block', 'buffer')
