-- 第 4 步：打分覆盖率——打分表的篇数应等于第 3 步保留的篇数。用 --limit 只打部分时会触发（警告，不算失败）
{{ config(severity='warn') }}
select d.kept_docs, s.scored_docs, round(100.0 * s.scored_docs / d.kept_docs, 1) as coverage_pct
from (select count(*) as kept_docs from {{ source('pretrain', 'docs_dedup') }} where kept) d
cross join (select count(*) as scored_docs from {{ source('pretrain', 'docs_scored') }}) s
where s.scored_docs <> d.kept_docs
