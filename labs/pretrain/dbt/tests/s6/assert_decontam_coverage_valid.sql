-- 第 6 步：覆盖率是两个比例中较大的那个，必须在 [0, 1] 内，且等于 max(cov_target, cov_train)
select recipe, doc_id, cov_target, cov_train, coverage
from (
    select recipe, doc_id, cast(cov_target as double) as cov_target, cast(cov_train as double) as cov_train, cast(coverage as double) as coverage  -- 显式转成 double：旧版同步可能把这些列写成了字符串
    from {{ source('pretrain', 'decontam_docs') }}
) t
where coverage < 0 or coverage > 1
   or abs(coverage - greatest(cov_target, cov_train)) > 0.001
