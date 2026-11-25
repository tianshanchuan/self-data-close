-- 第 7 步：每次训练记录的数据指纹，必须等于第 5 步该方案数据卡片的指纹（训练用的就是卡片描述的那份数据）
select a.recipe, a.seed, a.data_fingerprint, c.doc_ids_sha1
from {{ source('pretrain', 'ablation_runs') }} a
left join {{ source('pretrain', 'mix_cards') }} c on c.recipe = a.recipe
where c.recipe is null or a.data_fingerprint <> c.doc_ids_sha1
