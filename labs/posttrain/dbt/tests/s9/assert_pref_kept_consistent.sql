-- 第 9 步：kept 必须等于"四类问题都没有"
select pair_id from {{ source('posttrain', 'pref_pairs') }}
where kept <> (not (q_tie or q_identical or q_rm_flip or q_len_only))
