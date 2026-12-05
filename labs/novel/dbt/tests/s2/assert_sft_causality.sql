-- 第 5 条：每条 SFT 样本状态表依据的最大 seg_idx 必须小于目标 seg_idx（因果性）
select sample_id, split, seg_idx, max_evidence_seg_in_prompt
from {{ source('novel', 'sft_samples') }}
where split in ('train', 'dev', 'test', 'ood')
  and max_evidence_seg_in_prompt >= seg_idx
