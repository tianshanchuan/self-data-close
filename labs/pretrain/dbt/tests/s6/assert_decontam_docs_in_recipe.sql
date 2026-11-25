-- 第 6 步：污染明细里的每篇文档，都必须属于被检查的那个方案（血缘核对）
select c.recipe, c.doc_id
from {{ source('pretrain', 'decontam_docs') }} c
left join {{ source('pretrain', 'mix_docs') }} m on m.recipe = c.recipe and m.doc_id = c.doc_id
where m.doc_id is null
