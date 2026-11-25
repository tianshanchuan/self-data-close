-- 第 5 步：任何方案的训练文档都不能和固定验证集正文相同（p5_mix.py 已按 sha1 剔除，这里核对）
select m.recipe, m.doc_id
from {{ source('pretrain', 'mix_docs') }} m
join {{ source('pretrain', 'docs_raw') }} r on r.doc_id = m.doc_id
join {{ source('pretrain', 'heldout_val') }} v on v.sha1 = r.sha1
