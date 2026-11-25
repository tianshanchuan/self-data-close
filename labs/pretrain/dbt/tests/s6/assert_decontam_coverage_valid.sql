-- 第 6 步：覆盖率是两个比例中较大的那个，必须在 [0, 1] 内，且等于 max(cov_target, cov_train)
select recipe, doc_id, cov_target, cov_train, coverage
from {{ source('pretrain', 'decontam_docs') }}
where coverage < 0 or coverage > 1
   or abs(coverage - greatest(cov_target, cov_train)) > 0.001
