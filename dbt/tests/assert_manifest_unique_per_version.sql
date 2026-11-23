-- 版本内 image_id 唯一（跨版本允许重复：同一张图会出现在多个数据集版本里）
select dataset_node, dataset_version, image_id, count(*) as n
from {{ source('iceberg_raw', 'dataset_manifest') }}
where {{ version_scope() }}
group by dataset_node, dataset_version, image_id
having count(*) > 1
