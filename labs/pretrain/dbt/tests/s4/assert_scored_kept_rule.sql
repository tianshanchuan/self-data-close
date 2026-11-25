-- 第 4 步：kept 只能是"英文且置信度 ≥ 0.65"（和脚本默认 --lang-min 一致；改了参数这里也要改）
select doc_id, lang, lang_score, kept
from {{ source('pretrain', 'docs_scored') }}
where kept <> (lang = 'en' and lang_score >= 0.65)
