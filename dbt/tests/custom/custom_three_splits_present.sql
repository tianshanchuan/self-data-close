-- 每个数据集版本的 train / val / test 三个 split 都必须有图（缺任何一个 split = 切分出错）
with s as (
  select dataset_node, dataset_version, split, count(*) as n
  from {{ source('iceberg_raw', 'dataset_manifest') }}
  where {{ version_scope() }}
  group by dataset_node, dataset_version, split
)
select dataset_node, dataset_version, count(distinct split) as splits
from s
group by dataset_node, dataset_version
having count(distinct split) < 3
