-- 第 9 步：原始标签必须是 chosen 分数不低于 rejected；出现负数说明 chosen、rejected 取反了
select pair_id, score_chosen, score_rejected from {{ source('posttrain', 'pref_pairs') }}
where score_chosen < score_rejected
