# 小说闭环的 dbt 断言（工作台方案第八节）

8 条断言都在 `tests/` 下，`models/sources.yml` 里另有列级断言（非空、唯一、枚举、取值范围）。

## 怎么跑

```bash
# 1) 先把 parquet/jsonl 同步进 Iceberg（需要 lakehouse 栈在跑）
python labs/novel/n_lake_sync.py \
  --filtered <ARTIFACTS>/novel/04_filtered \
  --ledger-dir <ARTIFACTS>/novel/05_ledger \
  --sft-dir <ARTIFACTS>/novel/07_sft_build \
  --mix-dir <ARTIFACTS>/novel/06_cpt_mix/series \
  --manifest <ARTIFACTS>/novel/02_holdout/split_manifest.json

# 2) 跑断言
cd labs/novel/dbt
dbt test --profiles-dir .                        # 全部
dbt test --profiles-dir . --select "path:tests/s2"   # 只跑某一组
```

## 8 条断言与文件

| # | 断言 | 文件 |
|---|---|---|
| 1 | 每本书恰有一个角色（书级 group） | `tests/s1/assert_one_role_per_book.sql` |
| 1b | 章角色必须和书的 group 对得上 | `tests/s1/assert_chapter_role_matches_group.sql` |
| 2 | A 组留出块及其缓冲章不进训练 | `tests/s1/assert_holdout_not_in_train.sql` |
| 3 | B 组开发书、C 组测试书在训练资产里出现 0 次 | `tests/s1/assert_dev_test_not_in_train_assets.sql` |
| 4 | 账本每条事实的 evidence 非空 | `tests/s2/assert_ledger_evidence_not_empty.sql` |
| 5 | SFT 样本的最大依据段号小于目标段号（因果性） | `tests/s2/assert_sft_causality.sql` |
| 6 | 状态陷阱题每格不少于 30 题 | `tests/s2/assert_trap_cell_min.sql` |
| 7 | `cpt_mix` 的 token 数与 manifest 一致、配比误差不超过 1% | `tests/s3/assert_cpt_mix_ratio.sql` |
| 8 | SFT 的 train/dev/test 样本 id 两两不相交 | `tests/s3/assert_sft_ids_disjoint.sql` |

## 在测试书上跑会看到 1 个失败，这是对的

测试书每本书只有 12 章、约 1700 字，陷阱题按 `--trap-per-cell 1` 生成，所以
`assert_trap_cell_min` 必然报 12 条违规（4 类状态 × 3 档距离，每格 1 题 < 30）。
真实书上这一项才应该通过；这与 n8 的 G6 在测试书上要加 `--allow-thin-cells` 是同一件事。

实测（测试书）：`PASS=32 ERROR=1 TOTAL=33`。
