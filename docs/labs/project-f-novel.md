# 项目 F · 小说长程状态追踪（CPT + SFT + DPO）

> 平台内对应页面：`http://127.0.0.1:8400/#/labs`（实验卡片 `f-novel`，步骤自动跟作业运行状态联动）
> 冒烟档（Qwen3-0.6B-Base + 测试书）约半天；标准档（8B + 12~17 本书）要上云，CPT 单次 10 小时量级。
> 代码：`labs/novel/n0_check.py` ~ `n12_compare.py`，作业卡片：`jobs.js` 里的 14 张 `novel.*`。

## 1. 目标与交付物

要回答三个问题：

1. **CPT 有没有用？** 同样的 SFT 数据，先做过 CPT 的模型（B2），状态追踪是否比没做过的（B1）更好。
2. **SFT 之后能走多远？** 状态出错率在近、中、远三档距离上分别是多少。
3. **DPO 还能再降多少？** 在 SFT 之上，用模型自己的错误样本做偏好对齐，冲突是否进一步下降。

**交付物**：冻结的 `split_manifest.json`（含 sha256）+ 因果状态账本 + CPT 语料包（uint32 `.bin` + manifest）+ SFT 样本与状态陷阱题 + 七项门禁报告 + B0~B3 分层对比报告 + 编排工作流。

## 2. 对照组（必做）

| 组 | 模型 | 回答什么问题 | 怎么跑 |
|---|---|---|---|
| B0 | Base + 3 条固定示例的少样本提示，不训练 | 零点：不训练能做到什么程度 | `novel.sft`，编排节点 `novel-sft-b0` 自动执行 `--b0` |
| B1 | Base → SFT | 没有 CPT 时 SFT 的效果 | `novel.sft`，`init=base` |
| B2 | Base → CPT → SFT | B2 减 B1 是 CPT 的净贡献 | `novel.sft`，`init=cpt` + `cpt_run` |
| B3 | Base → CPT → SFT → DPO | B3 减 B2 是 DPO 的净贡献 | `novel.dpo`，`sft_run` 指向 B2 |

**通过门槛**（起始值，冒烟档校准后冻结，冻结后不能因为结果不好看再改）：

| 阶段 | 指标 | 起始门槛 |
|---|---|---|
| CPT | A 组留出块 val loss | 低于训练前基线，且最后 3 次评估不回升 |
| CPT | CMMLU 抽样子集 | 相对训练前下降不超过 2 个点 |
| CPT | 知识探针答对率 | 相对训练前提升至少 10 个点 |
| SFT | 状态字段准确率（程序比对） | B2 高于 B0，差值 95% CI 不含 0 |
| SFT | 远距离格子字段准确率 | B2 不低于 B1，并报告近/中/远三档差距 |
| DPO | 冲突率 / 对 B2 的胜率 | 冲突率低于 B2 且字段准确率不低于 B2；胜率不低于 60% |
| 裁判 | 与人工标注的一致率 | 不低于 85%，并报告置信区间 |

## 3. 前置

- **书单** `books.csv`：`book_id,title,group,series,file`，`group ∈ A / B_train / B_dev / C_test / C_ood`。A 组（CPT 书）与 B 组（SFT 书）**书级不重叠**，但同系列或同世界观；C 组整本留出，只测一次。
- **中文 Replay 语料**（`replay.txt`，每行一段）：必须是中文通用高质量语料。项目A 的 FineWeb 是英文，保护不了中文能力。
- **通用中文指令数据**（jsonl，字段 `prompt`/`completion`）：混 10%，防止 SFT 丢掉指令跟随。
- **抽取与裁判的 API 模型名、密钥、预算**：账本抽取要把全部书走两遍，费用约为书的总 token 的 2 倍。先在 1 本书上实测。
- 环境用 `<dataclose>/.venv/bin/python`（系统 python3 没有 numpy）。依赖见 `labs/novel/requirements-core.txt` / `requirements-gpu.txt`。

## 4. 步骤

### 步骤 1 · 创建项目并放书单
在哪：「项目与数据」新建项目，放 `inputs/novel/books.csv` 与书文件（`file` 列相对 `books.csv` 所在目录）。

### 步骤 2 · 环境自检与基座基线
在哪：采集站 → 「小说环境自检与基座基线」（`novel.check`）。
输出：`00_baseline/baseline.json`（分词器字/token 比、每本书的 `base_ppl` 与探针答对率、`env.qwen3_loads`）、`probes.jsonl`。
检查点：探针答对率超过 90% 的书说明基座已经背过，CPT 学不到新东西，要换书（经验值选 20%~70%）。Qwen3 加载失败会以退出码 1 停下，不静默跳过。

### 步骤 3 · 采集与清洗
在哪：采集站 → 「小说采集与清洗」（`novel.ingest`）。
输出：`01_raw/chapters.parquet`（book_id、chapter_idx、title、text、n_chars、sha256）、`removed.jsonl`。
检查点：清洗后章数少于 10 的书会以退出码 2 停下——章数太少，留出块会挤到开头或结尾。

### 步骤 4 · 角色分配与留出块
在哪：清洗站 → 「角色分配与留出块」（`novel.holdout`）。
输出：`02_holdout/split_manifest.json`（(book_id, chapter_idx) → role，role ∈ train / val_block / buffer / dev / test / ood）。
检查点：每本书恰有一个 role；A 组书按 `sha256(book_id)` 在后段 20%~90% 之间取 2 个连续块（每块 2 章），块两侧各 1 章缓冲。**一旦冻结，任何改动都生成新版本，旧结果不能和新版本比较。**

### 步骤 5 · 三层去重与规则过滤
在哪：清洗站 → 「三层去重」（`novel.dedup`）→「规则过滤与诊断打分」（`novel.filter`）。
去重分三层：书级版本（字符 5-gram MinHash，Jaccard ≥ 0.5 判同一本）、章节级（阈值 0.8）、训练池对留出集的近重复。命中只把 `dup_flag` 置为非 `none`，不删行。
检查点：精校书的删除比例应低于 1%，超过 5% 说明清洗或版本有问题。**CPT 语料不按质量分截断**——书只有几本，再砍就没有数据了，质量分只做诊断进报告。

### 步骤 6 · 因果状态账本抽取
在哪：筛选站 → 「因果状态账本抽取」（`novel.ledger`）。这一步要调真实 API。
切事件段（≤800 token，边界在段落末尾）→ 双提示词逐段抽取（P1 先列状态 / P2 先列事件）→ 证据必须是本段原文子串 → 别名消解（P3）→ 只保留两边一致的事实，不一致标 `uncertain`，没消解的标 `unresolved`（不进入出题）。
检查点：`05_ledger/ledger.parquet` 每条事实都有 `evidence`；`--max-api-calls` 到上限即停，防预算失控；**`audit_result.json` 必须人工抽查后填写，n8 的 G5 读它，不填或精度低于 0.9 不进入 SFT。**

### 步骤 7 · CPT 配比与打包
在哪：建集站 → 「CPT 配比与打包」（`novel.cpt-mix`）。
按 role 断流拼章节（遇到非 train 章就断开），第 k 轮起点偏移 `k × ctx/3` 切**不重叠**窗口，每个 batch 内按 8:2 混 Replay，写 **uint32** 的 `.bin`。
检查点：`manifest.json` 记 sha256、token 数、分词器版本、split 版本、实际配比（与目标误差不超过 1%）。Qwen3 词表约 15 万，超过 uint16 上限 65535，用 uint16 会溢出——`NOVEL_TOKENIZER=char`（ID = 码位 + 70000，词表 135600）就是用来暴露这个问题的。

### 步骤 8 · SFT 样本与状态陷阱题
在哪：建集站 → 「SFT 样本与状态陷阱题」（`novel.sft-build`）。
样本格式：`【状态表】【前文】【动作】` → `【续写】【新状态表】`。**以完整事件段为单位**——固定长度切会把一个事件切成两条样本，标签与文本对不上，教模型错误的因果。
15% 无变化样本（教模型没事别乱改状态）、20% 不给状态表（逼它自己从原文读状态）、可答性过滤（目标里每个被修改字段的旧值必须能在输入里找到）、10% 通用中文指令数据。
陷阱题：4 类状态（位置 / 伤势与生死 / 持有物及完好程度 / 人物关系）× 3 档距离（近 ≤1000、中 ≤3500、远 >3500 token），每格不少于 30 题。
检查点：`07_sft_build` 里 `train/dev/test_trap/test_natural` 的条数、`kind`（change/noop/trap）与 `mode`（with_state/no_state）分布合理。

### 步骤 9 · 数据门禁（硬）
在哪：筛选站 → 「数据门禁」（`novel.gate`）。**硬门禁：任一项失败即 `sys.exit(1)`，不进入训练。**

| 门禁 | 检查什么 |
|---|---|
| G1 去污染 | 每个训练片段被留出集与 C 组书覆盖的字符 8-gram 比例不超过 0.2 |
| G2 因果性 | 每条样本状态表所依据的最大 `seg_idx` 小于目标 `seg_idx` |
| G3 可答性 | 随机抽 200 条，旧状态依据都能在输入里找到 |
| G4 书级隔离 | 每本书恰有一个 role；A/B/C 三组之间 sha256 零重叠 |
| G5 抽取质量 | `audit_result.json` 存在且达标（抽查 ≥100，精度 ≥0.9） |
| G6 题量 | 每格陷阱题 ≥30（`--allow-thin-cells` 可放行，但报告必须标统计力不足） |
| G7 指纹 | manifest 的 sha256 与实际文件一致 |

### 步骤 10 · 持续预训练（CPT）
在哪：训练站 → 「持续预训练」（`novel.cpt-train`）。
按窗口顺序读 `.bin`（memmap），预热后余弦衰减，每进度 10% 评估 A 组留出块、通用语料、探针、CMMLU，按 val loss 最低点留 `best/`。
检查点：**每批先做泄漏检查**——`x[t] == y[t]` 的比例必须低于 0.2，否则立即退出（标签没移位会让模型直接抄答案，准确率虚高）。结论三态：已注入 / 尚未注入 / 训练不足。
LoRA 模式结束时会 merge 回 BF16 再存 `best/`，SFT 要在合并后的权重上新建 LoRA，不能堆两层 adapter。

### 步骤 11 · SFT 与评测（B1 与 B2）
在哪：训练站 → 「SFT 与评测」（`novel.sft`），跑两次：`init=base` 得 B1，`init=cpt` + `cpt_run` 得 B2。**两次除初始化外设置必须完全相同**，差值才能归因于 CPT。
只对输出部分算 loss（输入标 -100），标签与输入显式错位一格（`logits[:, :-1]` 对 `labels[:, 1:]`）——项目E 算术实验踩过的坑。
生成时同一道题跑「带状态表」和「不带状态表」两种输入；远距离档在不带状态表时不出题（原文窗口给不到那么远）。
检查点：`10_sft/<run>/generations.parquet` 有 `parsed_ok`、`field_correct`、`verdict`、`over_edit`；结论三态：已学会 / 部分学会 / 训练不足。**不带 `--final` 不碰 C 组测试书。**

### 步骤 12 · on-policy DPO（B3）
在哪：训练站 → 「on-policy DPO」（`novel.dpo`）。
用 B2 每题采样 8 条（温度 0.9，top_p 0.95）→ 程序比字段 + 裁判 J_train 判叙事 → 只留通过率 10%~90% 的题 → chosen 取通过且裁判分最高的一条，rejected 取违反关键状态的一条，长度差 ≤15% → DPO（beta 0.1，带 SFT 正则项 `pref_ftx`）。
chosen 与 rejected 都来自同一个模型自己的采样，只在状态是否正确上不同。用原著当 chosen 会让模型先学会「像不像原著」。
检查点：`pair_qc.json` 的 `q_tie` / `q_identical` / `q_rm_flip` / `q_len_only`；`train_curve.jsonl` 里 chosen 的奖励不能跟着 rejected 一起下降。结论三态：已对齐 / 部分对齐 / 训练不足。

### 步骤 13 · B0 到 B3 对比
在哪：评测站 → 「B0 到 B3 对比」（`novel.compare`）。
输出：`12_eval/cells.csv`（状态类型 × 距离 × 组的逐格数字）、`report.json` / `report.md`（配对 bootstrap 区间：B2−B1、B3−B2、B2−B0，对 B2 的胜率，CPT 三项门槛）。
检查点：结论三态：闭环成立 / 部分成立 / 不成立。题量不足的格子标「统计力不足」；没跑 B0 时报告标「缺 B0」。**C 组测试书只在配置冻结后跑一次。**

### 步骤 14 · 失败格子归因与回流
在哪：回流站 → 「失败格子归因与补数」（`novel.loop`）。
读分层报告，把失败率最高的格子列出来，对格子补 SFT 数据与陷阱题，回到 n7、n10 重训。最多 3 轮，连续两轮字段准确率提升不足 1 个点就停。回流只用开发书调参，C 组测试书保持冻结。

### 步骤 15 · 同步成编排工作流
在哪：回流站 → 「同步主线到 DolphinScheduler」，工作流选 **novel**（不要选 mainline，那是检测闭环）。
生成 `sdc-novel-<项目ID>`，16 个节点：`novel-check → novel-ingest → novel-holdout → novel-dedup → novel-filter → (novel-cpt-mix 与 novel-ledger 可并行) → novel-sft-build → novel-gate → B0 → B1 → CPT → B2 → B3 → 对比 → 总报告`。启动前会幂等同步当前定义，默认 profile 是真实 0.6B LoRA 冒烟；配置 `NOVEL_PROFILE=standard` 可切换标准基座。
项目要先绑定自己的流水线，否则下拉默认值 `mainline` 会把 COCO 主线同步进小说项目：`PATCH /api/projects/<id>` 设 `{"pipeline": "novel"}`。真实 API 模型和密钥见 `.env.example` 的 `NOVEL_*` 配置。

## 5. 验收标准

- [ ] `00_baseline/baseline.json` 里字/token 比在 1.3~1.6，`env.qwen3_loads=true`
- [ ] `split_manifest.json` 里每本书恰有一个 role，A 组有 `val_block` 与 `buffer`，sha256 已冻结
- [ ] `06_cpt_mix/manifest.json` 的实际配比与 8:2 的误差不超过 1%，`.bin` 是 uint32
- [ ] `07_sft_build` 的样本数、`kind`/`mode` 分布合理，每格陷阱题 ≥30
- [ ] `08_gate/gate_report.json` 七项全过（G5 必须是人工填过的 `audit_result.json`）
- [ ] CPT 结论能说出 val_novel_loss 从多少降到多少，CMMLU 掉了几个点
- [ ] B1/B2/B3 三份 `generations.parquet` 都在，字段准确率按近/中/远分层有数字
- [ ] `12_eval/report.md` 里 B2−B1、B3−B2 的 95% CI 有具体区间，不只是点估计
- [ ] 能用一句话讲清楚「哪一档距离掉得最狠，是 CPT 补上的还是 DPO 补上的」

## 6. 与 Notion 方案的差异

对照来源：Notion「小说数据闭环工作台方案」（`labs/novel/` 那一套）+「novel 接口规格（1/4）」。冲突时以接口规格为准。

**实现层面的选择**

| 位置 | Notion 方案 | 实现 | 原因 |
|---|---|---|---|
| 编排起点 | 卡片表覆盖 n0~n12 | `NOVEL` 管线从 n6 起，n0~n5 手工跑 | 账本抽取要人工抽查 `audit_result.json` 才放行（G5），不适合放进无人值守编排 |
| B0 节点 | 对照组表里 B0 必做 | 管线里没有 B0 节点，对比报告标「缺 B0」 | 卡片 `novel.sft` 的参数只有 `init=base/cpt`，没有 `--b0` 开关；加参数会偏离卡片表 |
| 结论三态 | 只写了「先向用户确认」 | CPT 已注入/尚未注入/训练不足；SFT 已学会/部分学会/训练不足；DPO 已对齐/部分对齐/训练不足；对比 闭环成立/部分成立/不成立 | 与项目D、项目E 的三态命名同构 |
| G1 留出集口径 | 训练片段被留出集覆盖的 8-gram 比例 | 统计 held-out n-gram 时排除 `dup_flag != none` 与 `keep=false` 的行 | 否则 a01 的重复版本 a01_dup 会把覆盖率顶到 1.0，误判为污染 |
| 可答性（G3） | 旧值必须能在输入里找到 | 额外记录 `meta.old_checks[4] = old_quote`，n8 按这条引文判子串 | 只按实体+字段判会在 `no_state` 样本上误杀（旧值「完好」不在窗口里） |
| 自然样本 kind | 允许 `change`/`noop`/`trap` | dev/test 的自然样本按有无事件标 `change` 或 `noop` | 原来标成 `natural`，B0 少样本示例凑不够 3 条会 IndexError |
| mock P6 | mock 抽取器只验流程 | mock P6 恒返回 `{"conflict": true, "natural": true, "leaks": false}` | 之前多了一条「动作里出现事实词就判泄漏」的启发式，把「持有」格子清空导致 G6 失败 |
| 配对 bootstrap | 复用 `p7_compare` | `n_common.paired_bootstrap(a, b)` 返回 `b−a`，`n12` 传参时把低组放前面 | 传反了会让 B2−B1 显示成 −0.1 |
| CPT 参数 | `epochs` + 每批序列数 | 同左，另加 `--max-steps` 供冒烟 | 本机只能跑几十步，需要显式截断 |
| 缓存目录 | `out/<步骤>/cache/<sha256>.json` | 所有步骤统一到 `out/<步骤>/cache/`（n5 的 A/B/P3、n7 的 P4/P5/P6、n10/n11 的裁判都共用） | 键里已含模型名与提示词编号，不会冲突；统一后断点续跑只认一个目录 |
| 抽取票数 | 卡片参数 `votes`（2） | `n5 --votes 1|2`：2=P1+P2 双抽取一致性（接口规格默认），1=只用 P1 | 卡片表要求可调；接口规格的双抽取就是 votes=2，不冲突 |
| 运行后端 | `NOVEL_RUNTIME`（mlx / torch-cuda / torch-rocm） | `n9 --runtime`，记录进 `config.json`；选 `mlx` 明确报错 | 训练循环是 torch 写的，静默换后端会让记录和实际不一致 |
| 回流轮次 | 卡片参数 `max_rounds`、`min_gain` | `n12 --round/--max-rounds/--min-gain`：超过轮数退出码 2，本轮比上轮整体字段准确率提升低于 min_gain 就建议停 | 卡片表要求可调，且「连续两轮提升不足 1 个点就停」需要可计算的判据 |
| 资产预览 | 新增 `model`（adapter 清单 + loss 曲线）与 `ledger`（表格）两类 | `jobs.js` 的 `assets` 加 `kind`；`server.js` 按 kind 给预览；`web/app.js` 画曲线 | 卡片表要求这两类资产，原来只有 Iceberg `table` 一种 |
| Iceberg 元数据 | 章节/账本/样本的元数据写 Iceberg | `n_lake_sync.py` 把 9 张表写进 `iceberg.novel.*`；`n_env` 通过 `labs/surround/lab_env` 访问湖仓（`lake_ready()` 保护） | `.bin` 与权重不入库（训练要 memmap 随机读、权重只记路径与 sha256） |
| dbt 断言 | 第八节 8 条断言 | `labs/novel/dbt/`（独立 dbt 项目，`dbt test --profiles-dir .`），33 个 data test | 与 `labs/pretrain/dbt` 同一种写法；测试书上 `assert_trap_cell_min` 必然失败（每格只有 1 题），真实书才要求 ≥30 |
| 样本 `split` | 记录里 `split` 只有 `train|dev|test|ood` | n7 按 group 写 `train/dev/test/ood`，陷阱与自然样本靠 `kind` 与文件名区分；n10 的 `generations.parquet` 用样本自己的 split | 原来写的是 `test_trap`/`test_natural`，n12 只取 `test/ood`，会把自然测试样本整批漏掉 |
| 角色断言 | 「每本书恰有一个 role」 | dbt 断言落在 `novel.books.book_group`（书级），并加一条「章角色必须和书的 group 对得上」 | 按章断言会把 A 组书（train+val_block+buffer）全判违规；`group` 是 Trino 保留字，列名用 `book_group` |
| n12 跨体裁 | 工作台方案第五节要求「同时报告跨体裁书的结果」 | `cells.csv` 只放 C 组测试书（split=test），OOD 单出一张 `cells_ood.csv` 与报告里一节 | 接口规格的 `cells.csv` 没有 split 列，混在一起就分不清掉的是长程能力还是跨体裁泛化 |
| n12 通用能力回归 | 报告要报通用能力回归 | 读各 run 目录的 `cmmlu.json`（n9 会写），相对 B0 列下降值；CPT 内部的下降值另报 | n10/n11 不写 cmmlu，缺数据时报告写明「本次不报」而不是填 0 |
| 账本列顺序 | 接口规格 n5 的表定义 | 按规格顺序输出（`fact_id` 打头、`valid_to_seg` 紧跟 `valid_from_seg`），额外列 `seg_idx`（与 `evidence_seg` 同值）和 `reason` 排在最后 | 列顺序不影响下游按列名读取，但对照文档看表时不会错位 |
| 卡片参数名 | 工作台方案第九节的卡片表 | `sim_threshold`、`min_cjk_ratio`、`global_batch_seqs`、`len_diff_max` 按文档改名；`books_csv`（文档写 `books_dir`/`source_dir`）、`extractor_a`/`extractor_b`（文档写单个 `extractor`）、`votes` 只取 1/2 保留 | 前四个是纯命名，改了就一致；后三个若照文档命名会与脚本真实接口不符（书单是 csv 路径、双抽取是接口规格的硬要求、没有第三个抽取器） |
| 编排离线检查 | S5 验收要「节点依赖都在节点集合里」「每个节点都能生成脚本」 | `labs/novel/check_pipeline.py` 读 `jobs.js` 作业目录 + `scripts/ds_sync.py` 的 `NOVEL`，逐节点校验依赖/作业/参数并调 `shell_for`；`tests/test_platform.py` 把它纳入 pytest | 不连调度器也能在改完编排后立刻发现「节点引用了不存在的作业或没声明的参数」 |
| n1 切章扩展 | 接口规格 n1 的切章规则（行首「第X章」式；EPUB 按 spine 每个 xhtml 一章） | `CH_RE` 容忍行首空白；`books.csv` 新增可选列 `chapter_re`（本书专用切章式，须带抓取组）与 `epub_part`（合辑按 href 前缀只取一部）；EPUB 读取加无命名空间回退 | 真实书直接撞上四种形态：qinkan 的 TXT 章标题带缩进（神墓 782、长生界 683、完美世界 2076 条，严格要求列 0 会把整本当一章）；《沧海》全书无「第X章」；《灵飞经》只在《山海经三部曲》合辑里，整本读会把三部曲当一本书；《搜神记》的 `<package>` 把 `xmlns` 误写成 `mlns`，带命名空间查 manifest 全落空、读出 0 章 |

**已知的待确认点**

- 三态命名待用户确认（当前用的是上表那一套）。
- 平台服务进程不重启就不会加载 `server.js` / `jobs.js` / `conclusions.js` 的改动，重启由用户做。
- `docs/labs/README.md` 的项目表还停在 A~D（项目E 也没加进去），本文档没有动它。
- 真实书上的去污染阈值（n=8、0.2）和 G6 的每格 30 题都只是起始值，要在真实书上标定后冻结。
- `n9 --runtime mlx` 未实现（训练循环是 torch）：本机冒烟走 `auto`→mps，云上走 `torch-cuda` / `torch-rocm`。要支持 mlx 需要另写一份 MLX 训练循环，并用 0.6B 证明 loss 与 torch 版一致。
- 湖仓同步（`n_lake_sync.py`）与 dbt 断言需要 `docker compose` 的 lakehouse 栈在跑；本机已实测：9 张表入湖、33 个 data test 里 32 个通过（`assert_trap_cell_min` 在测试书上必然失败）。
