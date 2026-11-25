-- 第 5 步：每个方案只能用"它声称的来源"里的文档（例如 edu3 只能用 edu ≥ 3 且通过语言检查的）
with m as (select recipe, doc_id from {{ source('pretrain', 'mix_docs') }})
select m.recipe, m.doc_id
from m
left join {{ source('pretrain', 'docs_raw') }}      r on r.doc_id = m.doc_id
left join {{ source('pretrain', 'docs_filtered') }} f on f.doc_id = m.doc_id
left join {{ source('pretrain', 'docs_dedup') }}    d on d.doc_id = m.doc_id
left join {{ source('pretrain', 'docs_scored') }}   s on s.doc_id = m.doc_id
where (m.recipe = 'raw'       and r.doc_id is null)
   or (m.recipe = 'heuristic' and coalesce(f.kept, false) = false)
   or (m.recipe = 'dedup'     and coalesce(d.kept, false) = false)
   or (m.recipe = 'edu3'      and not (coalesce(s.kept, false) and s.edu_int >= 3))
   or (m.recipe = 'mix_edu'   and coalesce(s.kept, false) = false)
