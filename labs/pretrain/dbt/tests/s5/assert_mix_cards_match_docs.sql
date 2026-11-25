-- 第 5 步：数据卡片里写的文档数，必须等于 mix_docs 里该方案的实际行数
select c.recipe, c.docs as card_docs, count(m.doc_id) as actual_docs
from {{ source('pretrain', 'mix_cards') }} c
left join {{ source('pretrain', 'mix_docs') }} m on m.recipe = c.recipe
group by c.recipe, c.docs
having c.docs <> count(m.doc_id)
