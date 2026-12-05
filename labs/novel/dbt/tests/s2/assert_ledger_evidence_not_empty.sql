-- 第 4 条：账本每条事实的 evidence 非空（空引文无法核对，等于没出处）
select fact_id, book_id, entity_id, field
from {{ source('novel', 'ledger') }}
where evidence_quote is null or trim(evidence_quote) = ''
