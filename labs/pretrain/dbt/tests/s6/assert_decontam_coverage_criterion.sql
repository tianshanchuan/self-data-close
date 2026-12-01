-- 第 6 步：判定口径必须是覆盖率，且明细里每篇污染文档的覆盖率都达到报告写明的阈值（口径和结果一致）
select r.recipe, r.criterion, r.threshold, d.doc_id, d.coverage
from {{ source('pretrain', 'decontam_report') }} r
left join {{ source('pretrain', 'decontam_docs') }} d on d.recipe = r.recipe and cast(d.coverage as double) < cast(r.threshold as double)  -- 显式转成 double：旧版同步可能把这两列写成了字符串
where r.criterion <> 'coverage' or d.doc_id is not null
