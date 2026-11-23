-- 每个 manifest 样本在同一版本里都有对象指针（表与对象一一对应）
select m.dataset_node, m.dataset_version, m.image_id
from {{ source('iceberg_raw', 'dataset_manifest') }} m
left join {{ source('iceberg_raw', 'dataset_images') }} i
  on m.dataset_node = i.dataset_node and m.dataset_version = i.dataset_version and m.image_id = i.image_id
where i.image_id is null and {{ version_scope('m') }}
