# 项目 A · 从公开语料到可复现训练集

> 平台内对应页面：`http://127.0.0.1:8400/#/labs`（步骤会自动跟作业运行状态联动）
> 耗时约 6–10 小时（2–3 天）；磁盘约 1GB；不需要 GPU。

## 1. 目标与交付物

把 FineWeb 公开网页语料走一遍完整的数据工程链路：切片入库 → PII 脱敏 → 三级去重 → 配比采样 → 建集 → 训练格式打包 → 对照实验与回归门禁，产出一份**固定版本、可复现、可讲清**的训练集。

**交付物**：Parquet 训练集 + 数据集卡片 + 采样配置（固定种子）+ 去重/污染报告 + 评测对照结论。

## 2. 数据与许可证

- 数据源：[FineWeb sample-10BT](https://huggingface.co/datasets/HuggingFaceFW/fineweb)（ODC-By 1.0）；中文/离线备选 WikiText（CC BY-SA）。
- 作业走 datasets-server 行接口按需取 300 条切片，**不需要下载 2.1GB 的整片 Parquet**。
- 说明：FineWeb 版权归原网站作者，使用时保留来源字段（`url`、`dump`）。

## 3. 前置

平台已装好：`.venv`（datasets / datasketch / pyarrow / DuckDB / Presidio）、湖仓栈（MinIO + Iceberg + Trino + Spark）、DolphinScheduler（可选）。你只需要：浏览器打开控制台、顶栏选项目。

## 4. 步骤

### 步骤 1 · 创建项目
在哪：顶栏「项目」选择器，或「项目与数据」→ 新建「FineWeb 训练集」。
预期：顶栏当前项目显示新项目名；之后所有产物都归属它。

### 步骤 2 · 语料入库
在哪：采集站 → 运行「公开网页语料入库（FineWeb）」。
输出（自动入账，v1）：
- `data/inputs/fineweb.jsonl`：300 条网页文本（含 id/url/dump）
- `data/artifacts/fineweb_inventory.json`：文档数、字符数、平均长度、精确重复数、dump 分布

检查点：台账里能看到这两个资产；盘点里「精确重复 0 条」。

### 步骤 3 · PII 扫描与脱敏
在哪：筛选站 → 运行「PII 扫描与脱敏」。
输出：`fineweb_redacted.jsonl`（脱敏文本 + `pii_redacted` 标记）、`pii_report.json`（命中实体计数与样例）。
检查点：报告里能看到 EMAIL / PHONE 等实体数量；脱敏文本里相应位置变为占位符。

### 步骤 4 · 精确 + MinHash 去重
在哪：筛选站 → 「文本 MinHash 去重」；处理 FineWeb 时用终端把输入换掉：
```bash
cd "<repo>"
python3 projects/stage2-training-data/minhash_dedup.py \
  --input data/projects/<项目ID>/inputs/fineweb.jsonl --threshold 0.85
```
> `<项目ID>` 在台账 URL 里（`#/data/<项目ID>`）。也可以用「语义去重」作业默认的 corpus.jsonl 先跑通流程。
检查点：日志给出重复组数量；把「重复组数 / 文档数」记成去重比例。

### 步骤 5 · 语义去重
在哪：筛选站 → 「语义近似去重」；或终端：
```bash
python3 scripts/semantic_dedup.py --input data/projects/<项目ID>/inputs/fineweb.jsonl \
  --out data/projects/<项目ID>/artifacts/semantic_fineweb.json
```
输出：语义近重复组 + 可删条数（TF-IDF 余弦 ≥ 0.72）。
检查点：三级去重（精确 → MinHash → 语义）的比例能串成一个故事。

### 步骤 6 · 配比采样（固定种子）
在哪：建集站 → 「配比采样（固定种子）」。
输出：`sampled.jsonl` + `sample_config.json`（seed、权重、源哈希、结果哈希）。
检查点：把 `sample_config.json` 里的 `resultHash` 记下来，重跑一次作业，哈希应不变——这就是「可复现」的证据。

### 步骤 7 · 构建训练集 + 卡片
在哪：建集站 → 「构建训练集」；处理 FineWeb 时终端：
```bash
python3 projects/stage2-training-data/build_dataset.py \
  --input data/projects/<项目ID>/inputs/fineweb.jsonl \
  --out data/projects/<项目ID>/artifacts/fineweb_dataset --test-ratio 0.2
```
输出：`train.parquet`、`test.parquet`、`DATASET_CARD.md`。
检查点：卡片里的「原始行数 / 空文本丢弃 / 精确去重丢弃 / train+test 行数」与实际一致（用台账 SQL 终端查 `read_parquet` 核对）。

### 步骤 8 · 训练格式打包
在哪：建集站 → 「HF/webdataset + 分词打包」。
输出：`hfpack/hf_dataset/`（HF datasets）、`hfpack/webdataset/`（tar 分片）、`hfpack/packed.jsonl`（定长序列）、`pack_report.json`（token 数、fill 率）。
检查点：fill 率接近 1（说明 packing 没浪费 padding）。

### 步骤 9 · 对照实验 + 污染 + 回归门禁
在哪：评测工作台依次运行「对照实验」「污染扫描」「回归门禁」。
输出：`eval/compare.json`（Δ + 95% CI + 污染）、`eval/contamination.json`、`eval/regression.json`（门禁）。
检查点：能回答「这批数据改动让指标变化多少、置信区间是多少、评测集有没有污染」。

## 5. 验收标准

- [ ] 台账里 01→05 每个节点都有资产，且版本号递增可追溯
- [ ] 采样配置重跑哈希不变
- [ ] 卡片数字与 Parquet 实际行数一致
- [ ] 污染扫描能给出污染率；门禁给出通过/失败
- [ ] 能 3 分钟讲清「数据从哪来、怎么清洗、为什么可信」

## 6. 面试讲法（照着说）

「取 FineWeb 300 篇公开网页，正文清洗后做精确+MinHash+语义三级去重，去重比例约 X%；Presidio 脱敏 PII 若干条；按领域加权配比、固定种子采样，产出 Parquet 训练集与 data card；最后用对照实验与 bootstrap 置信区间证明数据改动对指标的影响，并扫描训练/评测污染。」

## 7. 常见问题

- **FineWeb 下载失败**：直连 datasets-server 受限时，设置 `HTTPS_PROXY`（作业默认 7897），或改用 `--source wikitext`。
- **去重太慢**：先用 `--limit` 小样本跑通，再放大。
- **中文语料**：Presidio 默认英文模型；中文场景换中文识别器或改用正则规则。

## 8. 扩展（加分项）

- 把 `data/inputs` 换成 CommonCrawl WARC 切片，用 trafilatura 抽正文；
- 对配比再加「质量分」维度（如长度/困惑度）；
- 把构建流程挂到 DolphinScheduler 每日增量。
