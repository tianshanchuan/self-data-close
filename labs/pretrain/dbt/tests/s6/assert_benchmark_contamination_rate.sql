-- 第 6 步：每个公开评测集的污染文档占比不能超过 0.1%；超过就要先剔除这些文档再训练
select recipe, eval_name, contaminated_docs, docs, 1.0 * contaminated_docs / docs as rate
from {{ source('pretrain', 'decontam_report') }}
where eval_name <> 'heldout_val' and 1.0 * contaminated_docs / nullif(docs, 0) > 0.001
