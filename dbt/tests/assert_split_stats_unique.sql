-- 版本 × split 唯一
select dataset_node, dataset_version, split, count(*) as n
from {{ source('iceberg_staging', 'dataset_split_stats') }}
where {{ version_scope() }}
group by dataset_node, dataset_version, split
having count(*) > 1
