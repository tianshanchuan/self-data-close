# self-data-close · 数据铸造厂

闭环数据全链路控制台：把「采集 → 存储 → 挖掘筛选 → 清洗标注 → 训练集 → 训练 → 评测仿真 → 监控回流」八站能力收进一个可交互的 Web 系统，编排调度直连本机 DolphinScheduler。

- 位置：本仓库根目录（克隆到你自己的路径即可，下文统一用 `<repo>` 表示）
- 形态：零依赖 Node 服务 + 原生前端（无构建步骤、无 CDN、离线可用）
- 环境包：默认读取 `../dataclose`（可用 `DATACLOSE_DIR` 覆盖）

## 快速开始

```bash
cd <repo>
node server.js            # 默认 http://127.0.0.1:8400
```

数据管理：顶栏选择「当前项目」；「项目与数据」里可新建项目、查看八站进度与资产台账。

先在 dataclose 里把调度器拉起来，编排页才有数据：

```bash
cd <dataclose>
./start.sh scheduler      # UI http://localhost:25333，账号见 .env 的 DS_USER / DS_PASS
```

可选：`./start.sh lakehouse` 启动 MinIO / Iceberg REST / Spark / Trino（含 Jupyter），存储站的探针才会亮。启动后进入「存储与湖仓」站，可以看到四个服务入口、元数据浏览和 SQL 工作台。

## 八站能力与作业

| 站点 | 作业 | 说明 |
|---|---|---|
| 01 采集与摄取 | 合成测试视频 / 视频抽帧 / KITTI 标签入库 / nuScenes mini 入库 / 数据源盘点 | 先造确定性输入，再跑抽帧；盘点写出 `inventory.json` |
| 02 存储与湖仓 | 启动湖仓栈 / 停止湖仓栈 / 初始化演示表 / 数据集入湖 / Flink SQL 聚合作业 / 数据质量门禁 | 调 start.sh / stop.sh；建 `iceberg.warehouse.demo` 演示表；`lakehouse.ingest` 把建集产物经 Spark 写进 Iceberg（raw/staging/marts）并落 MinIO；`stream.flink` 在独立集群跑 Flink SQL；`quality.dbt` 对全部湖仓表跑 dbt tests |
| 03 挖掘筛选 | 生成演示语料 / 帧级感知哈希去重 / 文本 MinHash 去重 | 去重组与阈值写入日志 |
| 04 清洗与标注 | YOLO 预标注 / CVAT 环境检查 | 预标注冒烟模式产出 `prelabels.jsonl` |
| 05 训练集构建 | 构建训练集 / 校验数据集卡片 | 产出 Parquet + 卡片，并校验行数一致 |
| 06 训练 | 评测闭环 dry-run / 小模型真实评测 | 真实评测走 HF 镜像，首次约 1 GB |
| 07 评测与仿真 | 评测与仿真检查 | MetaDrive 缺失只提示不阻断 |
| 08 监控回流 | 生成回流监控报告 | 八站状态与缺口落盘 `monitor-report.json` |

作业在服务端以 `bash -c 'source <dataclose>/env.sh && cd <cwd> && <cmd>'` 执行，日志实时流式输出到前端抽屉，同时落盘在 `data/runs/<runId>.log`。

## 作为 AI Infra 的定位

AI Infra 通常被拆成四层。本项目**重心明确压在数据层**，训练与服务层只做到「够用于闭环验证」——这不是能力缺失，而是刻意的范围选择：数据侧的每一环都可以被度量、被断言、被回滚，而训练侧只要能被复现即可。

| 层 | 本项目覆盖 | 成熟度 |
|---|---|---|
| **数据基建** | 采集 → 湖仓（Iceberg/MinIO/Trino）→ 去重 → 清洗标注 → 版本化数据集 → 30 条 dbt 断言 | 完整，可作生产参考 |
| **训练基建** | LoRA/全参 CPT + SFT + DPO，warmup+cosine，按打包步数调度；单机单卡（MPS/CUDA/ROCm） | 够用，未做分布式 |
| **评测基建** | 近/中/远三档探针、切片评测、域偏移、污染检测、配对置信区间、七项门禁 | 完整，是本项目最扎实的一层 |
| **服务与观测** | 93 个作业统一编排、运行日志流式回传、`summary.json`/`manifest.json`/`train_curve.jsonl` 落盘 | 有基础，缺指标聚合 |

**一句话**：这是一个**数据侧 AI Infra**——把「数据改动如何影响模型指标」做成可复现、可追溯、可回滚的流水线，而不是一个训练框架。

### 在 AI Infra 视角下的六条优势

| 能力 | 具体做到了什么 | 为什么这在 AI Infra 里值钱 |
|---|---|---|
| **数据版本钉选** | 作业入湖时解析一次数据集版本，后续节点用 `pinned` 引用，不被手动运行插队 | 数据漂移是训练不可复现的首要原因，钉版是复现的前提 |
| **断言先于训练** | 30 条 dbt 断言 + 七项门禁（去污染/因果性/可答性/书级隔离/抽取质量/题量/指纹） | 坏数据在入训练前被拦，而不是在指标异常时反查 |
| **同源校验** | 评测作业校验输入是否来自同一实例的同一上游版本 | 防止「用 A 版本数据训练、B 版本数据评测」的假提升 |
| **留出与污染控制** | 书级角色（train/val_block/dev_test/holdout），指纹比对训练窗口与测试集 | 长文本领域最容易出的就是文献级泄漏 |
| **配对比较** | 挑战者 vs 基线做配对 CI，而非单点指标比大小 | 小数据下单点比较基本是噪声 |
| **可回滚发布** | 门禁通过才晋升 champion，`champion.json` + 发布历史可回退 | 模型发布是 Infra 的最后一公里 |

### 六条演进建议

按「投入产出比」排序，前三条建议优先做：

1. **训练侧补实验追踪**（最该做）：目前 `train_curve.jsonl` 只落盘，没有聚合。接 MLflow 或自建 `runs` 表，把超参、数据版本、指标、产物路径记成一行，才能对比 B0~B3 的全部实验。
2. **把门禁结果变成结构化产物**：七项门禁现在写 `review.md`（人读）。改成 JSON Schema 化的 `gate_result.json`，才能被 CI 与发布流程机器消费。
3. **数据契约上移到入口**：30 条断言集中在 dbt 层（湖仓内），采集与清洗阶段靠脚本内校验。把最小契约（字段、非空、分布漂移）提到入口，能让坏数据更早被拒。
4. **指标聚合与 SLO**：运行日志已实时回传，但没有指标层。加一层 `runs.metrics`，定义作业成功率、P95 时长、断言失败率三条 SLO，才谈得上「监控」而非「看日志」。
5. **训练侧分布式**：当前单卡，`accelerate` 只在依赖里。语料上到千万 token 以上、模型上到 8B 全参时，需要 FSDP/DeepSpeed 与梯度累积的可配置化。
6. **特征/样本缓存**：重复跑同一段流水线时，n1~n4 的清洗结果被反复重算。按「输入指纹 → 产物」做缓存，能把迭代周期压短一半以上。

### 演进路线（四个阶段）

```text
阶段一（当前）   数据层完整、训练层单机、评测层完整
                 ↓ 补实验追踪 + 门禁结构化
阶段二           「一次改动 → 一条可对比的实验记录 → 一个可机读的门禁结论」
                 ↓ 补指标层 + 数据契约前移
阶段三           「多实验并行、SLO 监控、坏数据在入口被拒」
                 ↓ 训练侧分布式
阶段四           支持 8B 以上全参与多卡，闭环周期从「天」压到「小时」
```

判断是否进入下一阶段的信号不是功能多少，而是**一次完整迭代需要多少人手工介入**：阶段一需要人工看 `review.md` 下结论，阶段二之后应当由流程自动给出「可发布/不可发布」。

## 实战教程（四个简历级项目）

控制台「实战教程」页（`#/labs`）把四个项目做成步骤清单，状态自动跟作业运行记录联动；完整图文教程在 `docs/labs/`：

| 项目 | 内容 | 文档 |
|---|---|---|
| A · 从公开语料到可复现训练集 | FineWeb 切片 → PII 脱敏 → 三级去重 → 配比 → 建集 → 打包 → 对照实验 | [docs/labs/project-a-text-corpus.md](docs/labs/project-a-text-corpus.md) |
| B · COCO 检测数据闭环 | COCO 子集 → 去重建集 → 预标注 → 标注质检 → mAP 方法 | [docs/labs/project-b-detection.md](docs/labs/project-b-detection.md) |
| C · 流式增量 + 编排 + 回归门禁 | Kafka → Structured Streaming → 湖仓 → dbt 门禁 → DS 编排 → 回归门禁 | [docs/labs/project-c-streaming.md](docs/labs/project-c-streaming.md) |
| D · Grokking 顿悟复现 | 模运算表 → 小 Transformer 长训练 → 顿悟曲线 → 权重衰减/训练集比例扫描 | [docs/labs/project-d-grokking.md](docs/labs/project-d-grokking.md) |
| E · 微缩版"涌现"实验（算术） | 多位数算式语料 → 10M~30M小GPT训练 → 涌现曲线 | [docs/labs/project-e-arith.md](docs/labs/project-e-arith.md) |

建议顺序：A（2 天）→ B（2–3 天）→ C（2–3 天）→ D（半天到 1 天，完整顿悟视步数而定）→ E（1~2小时，10M~30M参数训练比D的40万参数慢得多）；每个项目都在独立项目里做，产物按节点与版本入账。

## 评测工作台（数据改动 → 指标变化）

在独立页面把「评测闭环」的四块证据做出来，数据来自当前项目的评测资产（按版本入账）：

| 区块 | 作业 | 说明 |
|---|---|---|
| 真实评测 | `eval.coco-map` / `eval.slices` / `eval.shift` | pycocotools 真实 mAP、按图配对 bootstrap 95% CI、切片与域偏移 |
| 污染扫描 | `eval.contamination` | 训练语料 × 评测集 MinHash 近重复，给出污染率与处置 |
| 回归门禁 | `eval.regression` | 固定评测集 vs 基线，掉点超阈值即失败（首次运行建基线） |

## 仿真闭环（MetaDrive 驾驶 × MuJoCo 机械臂）

学习路径第 7/9 周的仿真部分已做成可跑的闭环作业，全部本机运行、零成本：

| 作业 | 引擎 | 演示内容 |
|---|---|---|
| `sim.drive` | MetaDrive（GitHub master，headless） | SSS 场景：弱增益车道保持跑 3 个种子 → 采集碰撞/出界坏例 → 按坏例调参（加强横向/航向反馈 + 限速）→ 同场景重跑 |
| `sim.arm` | MuJoCo Reacher（pip 原生支持 Apple Silicon） | 2 自由度机械臂到达任务：随机策略 → 采坏例 → PD 控制 → 对比最终距离 |
| `sim.bc_arm` | MuJoCo Reacher + torch（MPS） | 专家 PD 轨迹 → 小 MLP 行为克隆 → 独立测试集评测 → 坏例回灌 + DAgger → 再训 → 对比（实测持平；专家天花板约 70%，回灌不显著属正常） |

实测：驾驶成功率 **0% → 100%**（坏例 3 条入账）；机械臂平均最终距离 **9.958 → 2.868**（坏例 5 条入账）。坏例文件（`sim/drive_bad_cases.jsonl`、`sim/arm_bad_cases.jsonl`）进入项目台账，可回灌评测集，构成「仿真跑坏 → 采数据 → 调整 → 再跑看分数」的完整回流。

> 说明：MetaDrive PyPI 版本锁死旧 gym/panda3d（arm64 装不上），本机从 GitHub master 安装（已改用 gymnasium）；PyBullet 在 Python 3.12 arm64 无法构建 wheel，机械臂改用 MuJoCo（学习路径允许 PyBullet 或 MuJoCo）。CARLA 官方不支持 macOS。

## 公开数据与质量作业（应用缺口补齐）

| 作业 | 站点 | 数据源 / 说明 |
|---|---|---|
| `data.fineweb` | 采集 | FineWeb sample-10BT 切片（datasets-server 行接口，300 条约 1MB），写 jsonl + 盘点；WikiText 兜底 |
| `data.coco` | 采集 | 下载并解压 COCO val2017（1GB）+ 标注（241MB），盘点图像/标注/类别 |
| `dataset.coco` | 建集 | val2017 子集 → 感知哈希去重 → train/test 切分 → COCO 标注 + 清单 Parquet + 数据集卡片 |
| `quality.pii` | 筛选 | Presidio 识别邮箱/电话/信用卡/SSN，输出脱敏语料与命中报告 |
| `quality.dbt` | 存储 | dbt-trino 对 Iceberg 表跑 not_null/unique 断言，解析 PASS/ERROR 写门禁报告 |
| `lakehouse.ingest` | 存储 | 数据集入湖：manifest/图片对象/评测指标经 Spark 写 Iceberg raw/staging/marts 表，文件落 MinIO，Trino 回查写报告 |
| `lakehouse.read` | 存储 | 下游消费：PySpark 读 Iceberg + pyarrow 多线程直读 MinIO 对象校验，并行物化导出目录供训练/清洗/评测钉选 |
| `eval.harness` | 评测 | lm-evaluation-harness 跑 Qwen2.5-0.5B-Instruct（arc_easy，limit 5），输出真实基准分数 |
| `train.yolo-ft` | 训练 | COCO 建集 → YOLO 格式 → MPS 微调 YOLOv8n → 验证 mAP（首次下载 yolov8n.pt） |
| `eval.coco-map` | 评测 | pycocotools 真实 mAP；有微调权重时对比预训练基线，给出 ΔmAP |

> 依赖已装入 `dataclose/.venv`：presidio-analyzer/anonymizer + spaCy en_core_web_sm、lm-eval、dbt-trino。FineWeb/COCO 下载需要网络与代理；COCO 首次下载较慢，作业幂等可重跑。

## 学习地图与概念提示

- 「学习地图」页把 12 周路径拆成 65 个知识点：标注覆盖状态（平台演示 / 部分覆盖 / 仅文档）、关联作业与跳转链接；已跑通的知识点带「已跑通」徽标。
## 运行参数（作业卡上可调）

作业的变量、阈值、可控参数不写死在命令里：`jobs.js` 声明 `params`，命令用 `${VAR:-默认}` 引用；服务端只接受声明过的键（数字做 min/max 校验、布尔按 0/1 校验、文本清洗引号与换行），前端在作业卡渲染输入框（数字 / 文本 / 复选），点「运行」随请求带上。

当前 52 个作业里 **33 个** 暴露了参数，共 62 个可调项：

| 站 | 作业 | 参数 |
|---|---|---|
| 01 采集 | 视频抽帧 | 抽帧间隔 every=15 · 最多帧数 maxframes=80 |
| 01 采集 | FineWeb 入库 | 样本数 limit=300 |
| 01 采集 | 归一化 Parquet / nuScenes 归一化 | 宽 width=640 · 高 height=360 · 帧率 fps=30 |
| 01 采集 | 点云解析 | 帧数 limit=4 |
| 02 存储 | Kafka 写入 | 事件数 count=200 · topic（文本） |
| 02 存储 | Kafka 消费 | topic（文本）· 超时 timeout=10 |
| 02 存储 | Structured Streaming | 窗口 duration=15 · topic（文本） |
| 03 质量 | 感知哈希 / nuScenes 去重 | 汉明距离阈值 threshold=5 |
| 03 质量 | PII 扫描 | 扫描条数 limit=200 |
| 03 质量 | 语义去重 | 语义阈值 threshold=0.72 |
| 03 质量 | MinHash（Spark / 文本） | 相似度阈值 threshold · 置换数 numperm=128 |
| 04 清洗 | 预标注（真实 / 冒烟） | 图片数 limit=300 / 0（0=全量） |
| 04 清洗 | 标注一致性 Kappa | 图像数 limit=200 · 随机种子 seed=5 |
| 05 建集 | 构建训练集 | 测试集比例 ratio=0.2 · 随机种子 seed=42 |
| 05 建集 | COCO 检测建集 | 图像数上限 limit=5000 · 测试集比例 ratio=0.2 · 切分种子 seed=42 · **去重开关 dedupe**（复选，关闭=对照实验） |
| 05 建集 | 配比采样 | 随机种子 seed · 目标条数 target=80 |
| 05 建集 | HF 打包 | 最大长度 maxlen=128 · 分片大小 shardsize=200 |
| 06 训练 | YOLOv8n 微调 | 训练轮数 epochs=20 · 输入尺寸 imgsz=320 · 批大小 batch=8 |
| 06 训练 | 小模型真实评测 | 模型 model（文本）· 生成 token 数 newtok=48 |
| 07 评测 | lm-eval harness | 模型 model（文本）· 任务 tasks（文本）· 题目数 limit=5 |
| 07 评测 | COCO 真实 mAP | 置信度下限 conf=0.001 · NMS IoU iou=0.6 |
| 07 评测 | 手算 mAP / 对照 / 回归门禁 | 图像数 limit · 重复图 dup=40 · 允许掉点 drop=0.02 · 随机种子 seed |
| 07 评测 | 评测集污染扫描 | 污染判定阈值 threshold=0.8 |
| 07 评测 | MetaDrive 驾驶闭环 | 随机种子数 seeds=3 · 仿真时长 horizon=900 |
| 07 评测 | 机械臂 BC / MuJoCo | 训练种子 tseeds=20 · 评测种子 eseeds=6 · 步数 steps=100 |

两种「有意固定在脚本里的默认值」（审计确认无害）：`collect.inventory` 的 artifacts 目录参数（输出路径）、`train.eval-dry` 的 max-new-tokens（dry-run 流程验证不使用）。

## 输入版本（数据钉选）

作业的输入不再"隐式取最新"，而是由服务器在启动时**解析成具体版本**再执行：

- 作业声明 `inputs`（如微调：`dataset → dataset.coco`；评测：`dataset → dataset.coco`、`weights → train.yolo-ft`），作业卡多出「数据集版本 / 微调权重版本」下拉（latest / v5 / v4 …，来自当前项目台账）。
- 启动时把输入解析为**该版本快照目录**（`assets/<站>/<节点>/vN/…`，只读），注入环境变量 `IN_DATASET` / `IN_WEIGHTS`，命令用 `${IN_DATASET:-实时产物}` 引用；未选版本时默认 latest。
- **不指定版本 = 最新快照**；最新快照目录被清理时自动退到仍存在的最近版本；**显式指定被清理的版本会直接报错**（不会悄悄换数据）。
- 无快照时回退实时产物目录，并在运行日志里标注「实时产物回退」，避免"看起来钉选了其实没钉"。
- 运行记录 `run.inputs` 写入 {key, 版本, 资产 id, 解析路径}，运行抽屉与日志显示「输入：dataset=v4 · weights=v3」；新产出的资产 note 追加「输入：dataset=v4 · weights=v3」，指标可直接回答"这份 mAP 用的是哪版数据、哪版权重"。
- 目前钉选覆盖核心链路：**微调、COCO 真实 mAP 评测、YOLO 预标注（真实/冒烟）**；文本语料类（sampling/hfpack/contamination 等）下一步推广。

## 作业代码（查看 / 编辑）

卡片背后需要按项目改写的代码（Python 数据工程、YOLO 训练与评测、Spark 作业、Flink SQL、dbt 断言）不再藏在目录里：

- **卡片入口**：作业卡显示代码徽标（语言 · 行数）和「查看代码」；第一档卡片另有「编辑」。
- **第一档（可编辑）**：算法与数据工程代码（`scripts/`、`dbt/`、`streaming/` 下被第一档作业引用的文件），保存前自动做语法检查（Python `py_compile`、Shell `bash -n`、YAML 解析），原文件备份到 `data/code-backups/`（保留最近 10 个可见）。
- **第二档（只读）**：胶水与集成代码（kappa、dbt_gate、cvat、harness、produce/consume 等）；**教学脚本**（`dataclose/projects/*`）也只读；**固定管道**（下载、docker、fixture、盘点）不出现在卡片入口。
- **代码总览页**（左侧「作业代码」）：按三档分组、可搜索，显示文件路径/语言/行数/关联卡片，支持查看与编辑。
- 编辑器为本地 vendored CodeMirror 5（`web/vendor/cm5/`，离线可用，跟随纸面墨色主题），保存后作业下次运行即生效（脚本直接被作业调用，无需重启）。Git 生成的 `docker-compose.yml` 等编排文件只读，`jobs.sql` 可编辑。

## Apache Flink 作业

存储站新增「Apache Flink SQL 聚合作业」（`stream.flink`）：`streaming/flink/docker-compose.yml` 起独立 JobManager/TaskManager（apache/flink 1.20），`streaming/flink/jobs/jobs.sql` 是 Flink SQL 程序（datagen 生成传感器事件 → 按传感器分组计数/均值 → filesystem sink），由 `scripts/stream_flink.py` 通过 `sql-client -f` 非交互提交，结果拷回 `artifacts/flink/sensor_counts/` 并写 `flink_report.json`。SQL 程序与编排文件都可在线查看/编辑。

写法（新增作业时照此声明）：

```js
{
  id: "my.job",
  cmd: 'python3 scripts/my.py --threshold "${THRESHOLD:-0.8}" --limit "${LIMIT:-100}"',
  params: [
    { key: "threshold", label: "阈值", default: 0.8, min: 0, max: 1, hint: "越小越严格" },
    { key: "limit", label: "条数", default: 100, min: 1, max: 10000 },
    { key: "dedupe", label: "去重", default: 1, min: 0, max: 1, type: "bool" }, // 布尔参数 → 复选
  ],
}
```

- 数据预览里凡是图片路径单元格（如预标注 JSONL 的 `image` 列），**悬浮或聚焦即弹出该图缩略图**，点击在新标签打开原图；接口限制在 workspace 与 dataclose 目录内的图片文件。
- 预标注 JSONL 资产预览顶部是**图片网格 + 检测框叠加**（框按坐标绘制、悬停显示 label/conf）；冒烟模式的框会标注「占位框（冒烟）」，真实模型用「YOLO 预标注（真实模型抽检）」作业生成。
- 页面里凡是带「概念」小按钮的地方（站点导航、作业卡、区块标题、湖仓服务卡、台账区块），**悬停或聚焦即弹出概念卡**：知识点、一周位置、覆盖状态、概念解释与跳转。学习时不用离开工作台。

## 批处理与专项作业（Batch 2）

| 能力 | 作业 | 学到的点 |
|---|---|---|
| 多模态 ETL | `collect.normalize` | 解码 → 归一化 → 按时间分区写 Parquet |
| 点云/雷达 | `collect.pointcloud` | LIDAR `.pcd.bin`（x/y/z/intensity/ring）与 RADAR `.pcd` 解析 |
| 三级去重 | `quality.semantic` | TF-IDF 语义近似去重（MinHash 之后） |
| 配比 | `dataset.sampling` | 加权采样 + 固定种子 + 结果哈希（可复现） |
| 训练格式 | `dataset.hfpack` | HF datasets + webdataset + tokenize/packing（HF 镜像与字符级回退） |
| PySpark 专项 | `spark.binary` / `spark.tokenize` | binaryFile 解码、分区内分词打包 |
| 标注质检 | `clean.kappa` | 双人标注 Cohen's kappa 与仲裁流程 |
| 流式 | `stream.up/produce/consume/spark` | Kafka 主题 → 生产者/消费者 → Structured Streaming 窗口聚合 |

## 湖仓服务入口

存储站把栈里的每个服务做成一张入口卡（带实时探针状态与用途说明）：

| 服务 | 入口 | 能做什么 |
|---|---|---|
| MinIO 对象存储 | 控制台 9001（admin / password）、S3 端点 9000 | 建桶、看对象、上传数据集、设置访问策略 |
| Iceberg REST 目录 | 8181，控制台内「元数据浏览」 | 列命名空间与表、查看目录配置；控制台里直接点选表生成查询 |
| Spark 计算 | Spark UI 8080、Jupyter 8890/lab | 看 Jobs/Stages/Executors；notebook 里用 PySpark 读写 Iceberg；Thrift 10000 给 beeline |
| Trino SQL 查询 | 控制台内「SQL 工作台」、Trino UI 8090/ui | 直接写 SQL 查 Iceberg 表，结果与耗时在页面里看 |

> 上游 compose 只有 MinIO + Iceberg REST + Spark。本地 `docker-compose.override.yml` 补充了 Trino 8090、Jupyter 免登录（8890）并替换了已下架的 MinIO 官方镜像；MinIO / Jupyter 的宿主端口说明见该文件注释。

## 数据集入湖（真实链路：对象存储 → Iceberg → Trino → dbt）

存储站的「数据集入湖」把本项目的真实数据写进湖仓，按企业常用的 bronze/silver/gold 分层（对象存储为底座、Iceberg 存元数据与指针）：

```
dataset.coco 的 manifest.parquet ──Spark SQL──> iceberg.raw.dataset_manifest    （Bronze，按 split 分区）
                                            └─> iceberg.staging.dataset_split_stats（Silver，分片聚合）
                                            └─> iceberg.marts.dataset_quality     （Gold，占比指标）
eval/*.json 评测结果 ──Python 摊平──> iceberg.staging.eval_metrics（Silver，指标长表）
```

- 写入：容器内 Spark（`spark-iceberg`）通过 Iceberg REST catalog `demo` 写表；数据文件为 Parquet，落在 MinIO 的 `warehouse` 桶（`s3://warehouse/raw/...`、`staging/...`、`marts/...`）。
- 图片与标注：作为对象写入 MinIO `s3://warehouse/raw/<版本>/images/<split>/...` 与 `annotations/`，Iceberg 表 `raw.dataset_images` 只存指针（image_id、s3_uri、bytes、sha16），符合"对象存储放原始数据、Iceberg 放元数据"的企业实践；只上传 manifest 引用的样本，保证表与对象一一对应。
- 校验：同一个 REST 上挂 Trino（catalog `iceberg`），入湖后逐表 `count(*)` 回查行数，并读 `"$files"` 元数据表确认对象路径与文件数；报告写在 `artifacts/lakehouse/ingest_report.json`。
- 入账：4 张表各成一个「Iceberg 表」资产（kind=table），在数据台账/存储站可直接预览（Trino 直查）与进 SQL 终端；入湖报告是 JSON 资产。
- 依赖：`needs: storage.up + dataset.coco`；数据集版本可钉（`inputs: dataset`），例如钉 v4 就只用 v4 快照的 manifest 入湖。
- 复用：`quality.dbt` 的 dbt sources 已扩展到新表（raw/staging/marts + dataset_images），门禁覆盖 24 条断言（not_null / unique / accepted_values），入湖后整套通过。
- 下游并行读取：`lakehouse.read` 用 PySpark 读 Iceberg 表，再在分区内用 pyarrow 原生 S3 客户端多线程直读 MinIO 图片对象并逐字节校验，最后宿主并行物化导出目录（与 coco_dataset 同构）；训练/清洗/评测的输入下拉新增「湖仓导出数据集」，可钉版本直接消费（例如评测钉 `lakehouse=v1`）。
- 手工验收入口：MinIO 控制台 9001 的 `warehouse` 桶、Trino `8090/ui`、Spark UI `8080`。

## 运行结论与可视化报告（双语 + 图表 + 可选 AI 解读）

每个作业运行结束后自动生成一份**运行结论**，入口有三处：作业卡片的「本轮结论」、观测中心的结论徽章、独立报告页 `#/run/<runId>`。

- 事实结论（确定性）：只读产物文件（`build_report.json` / `ingest_report.json` / `dbt_gate.json` / `prelabels.jsonl` / `kappa.json` / `train_report.json` / `coco_metrics.json` 等），给出 verdict（通过/关注/未通过/数据不足）+ 中英双语结论句 + 指标带 + 数据解读 + 边界 + 下一步建议；同一 run 重放结论稳定，可复现。
- 图表（自研 SVG 内核，零依赖、可离线）：12 种图型——柱/分组柱/堆叠柱/折线/面积/散点/直方图/环形/热力矩阵/瀑布/仪表/PR 曲线，纸面版式、原生 tooltip、导出的 HTML 里同样显示。
- 双语：结论、指标、解读、边界全部中英并列（中文主、英文副）。
- 独立 HTML 报告：报告页「导出独立 HTML 报告」按钮或 `GET /api/runs/:id/report.html`，单文件内联样式与 SVG 图表，可离线打开/留档。
- 覆盖范围：12 个核心节点——`data.coco`、`dataset.coco`、`lakehouse.ingest`、`lakehouse.read`、`quality.dbt`、`clean.yolo`、`clean.kappa`、`train.yolo-ft`、`eval.coco-map`、`eval.contamination`、`eval.regression`、`stream.flink`；其余作业走通用兜底结论（状态 + 产物），失败运行自动生成失败结论。
- AI 解读（可选增强，DeepSeek）：只把事实结论（指标/结论文本/输入版本）发给模型，要求中英双语输出 JSON；**输出经过数字一致性校验**——模型编造的事实外数字会被拒绝并降级为"AI 解读不可用"，事实结论不受影响。配置：环境变量 `DEEPSEEK_API_KEY`（或 `data/llm.env` 文件，`data/` 已 gitignore），模型默认 `deepseek-chat`；未配置/超时/校验失败时自动降级。
- 历史运行回填：服务启动后自动为历史运行补确定性结论（不触发 LLM，避免费用），因此老项目也有结论徽章。

## 项目与数据台账（1–8 步闭环的数据管理）

一个「项目」就是一条完整的闭环流水线。作业在当前项目里运行，成功的产物自动入账：归属到 **项目 → 闭环节点 → 版本**，可预览、可查 SQL。

- 项目：顶栏切换当前项目；「项目与数据」页新建与查看。每个项目有独立的输入/产物目录（`data/projects/<id>/`），互不污染。
- 节点与版本：同一节点每次运行成功都会生成新版本（v1、v2……），产物快照按 `assets/<stage>/<node>/vN/` 存放，台账里按节点与版本列出。
- 预览：图像（画廊）、视频（内置播放，支持 Range）、文本 / Markdown（原文）、数据集（卡片 + Parquet 表格）、JSONL / JSON / CSV（表格）。
- 查询终端：每份数据都生成对应 SQL——
  - Iceberg 表 → Trino 终端直查；
  - Parquet / JSONL / JSON / CSV / 文本 → DuckDB 终端直查（无需额外服务）；
  - 图像 → 给出 Spark `read_files` 片段（复制到 Jupyter 执行）。
- 站点联动：每个站点页新增「本项目资产」，展示当前项目在该节点产出的数据，同样可预览、可进查询终端。

> 数据台账依赖 `dataclose/.venv` 中的 DuckDB（已随环境安装）。旧数据在首次启动时会自动导入「默认项目」（v1）。

## DolphinScheduler 集成

- 后端代登录（表单认证）并持有会话，前端所有调度请求走 `/api/ds/*` 反向代理，避免跨域与会话泄露。
- 编排页可：查看连接状态、列出/创建项目、查看项目下的工作流与运行实例、一键启动工作流、跳转官方控制台（25333）。
- 复杂工作流编排仍在官方控制台完成（DS 的流程定义结构复杂，强做表单会变成不可维护的假灵活）。

## API 一览

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/config` | 运行配置（端口、环境包、调度地址） |
| GET | `/api/health` | 七个探针（调度 API/控制台、MinIO、Iceberg REST、Spark UI、Trino、Jupyter），8 秒缓存 |
| GET | `/api/jobs` | 作业目录 + 最近一次运行状态 |
| POST | `/api/jobs/:id/run` | 启动作业，返回 runId |
| GET | `/api/runs` | 运行历史 |
| GET | `/api/runs/:id` | 运行详情 + 日志尾部 + 产物检查 |
| GET | `/api/runs/:id/stream` | SSE 日志流（`from` 偏移续传） |
| POST | `/api/runs/:id/kill` | 停止运行（进程组 SIGTERM） |
| GET | `/api/inventory` | 数据集与产物盘点 |
| GET | `/api/artifacts` | 产物文件清单 |
| GET | `/api/projects` | 项目列表（含资产/节点/版本统计） |
| POST | `/api/projects` | 新建项目 |
| GET | `/api/projects/:id` | 项目台账：八站进度 + 资产 + 运行 |
| GET | `/api/projects/:id/orchestration` | 读取 DS 工作流、依赖、实例与节点运行映射 |
| POST | `/api/projects/:id/orchestration/launch` | 一键启动：缺少工作流时先同步项目链路，再由 DS 按依赖串行 / 并行启动 |
| POST | `/api/projects/:id/orchestration/run` | 启动已同步的 DS 工作流（兼容入口） |
| GET | `/api/assets/:id` | 资产详情 |
| GET | `/api/assets/:id/preview` | 资产预览（表格/图片/文本/视频） |
| POST | `/api/assets/:id/query` | 对资产执行 SQL（DuckDB 或 Trino） |
| GET | `/api/assets/:id/file` | 资产原文件（图片/视频，支持 Range） |
| GET | `/api/runs/:id/conclusion` | 运行结论（事实层 + 图表 spec + LLM 解读状态） |
| GET | `/api/runs/:id/report.html` | 导出独立 HTML 报告（内联样式与 SVG 图表） |
| GET | `/api/conclusions` | 结论时间线（按项目，观测中心用） |
| POST | `/api/runs/:id/conclusion/llm` | 重新生成 LLM 解读（配置密钥后无需重跑） |
| GET | `/api/services` | 湖仓服务入口目录 + 探针状态 |
| GET | `/api/iceberg/namespaces` | Iceberg REST 命名空间 |
| GET | `/api/iceberg/tables?ns=` | 命名空间下的表 |
| POST | `/api/query` | 执行 SQL（Trino 协议，返回列/行/耗时） |
| GET/POST | `/api/ds/session`、`/api/ds/login` | 会话状态 / 重新登录 |
| ANY | `/api/ds/*` | 透明代理到 `/dolphinscheduler/*` |

## 目录

```
self-data-close/
├── server.js          # 零依赖服务：静态托管、探针、作业运行器、DS 代理
├── jobs.js            # 18 条作业定义（占位符 ${PROJ}/${INPUTS}/${ARTIFACTS}）
├── scripts/           # 辅助脚本（合成视频、语料、盘点、卡片校验、仿真检查、监控报告）
├── web/               # 前端：index.html + styles.css + app.js（hash 路由）
├── data/              # 运行产物：runs/ 日志、artifacts/ 产物、inputs/ 输入、state.json
├── DESIGN.md          # 设计计划与自检
└── README.md
```

## 说明

- Node ≥ 18（本机 v26 验证过），无 npm 依赖。
- 作业日志按运行落盘，刷新页面不丢；SSE 断线自动降级为「结束态」。
- 页面每 15 秒静默刷新；输入框聚焦或弹窗打开时暂停重渲染，不打断操作。
- 设计细节与实测自检见 `DESIGN.md`。

## COCO 闭环第二轮：三切分 · CI · 切片 · 定向补数 · 真实门禁

在「数据集入湖 / 评测结论」之上，主线闭环升级为可验证的数字闭环（作业清单随 `jobs.js` 自动出现）：

| 环节 | 作业 | 内容 |
|---|---|---|
| 建集 | `dataset.coco` | train/val/test 三切分（test 固定、`test_ids_hash` 可查）；随机抽样（seed 固定）；支持 ≤5000 图；默认 1500 图 → test 300 张（支撑硬门禁） |
| 训练 | `train.yolo-ft` | val 独立于 test（早停/选权重不再用 test）；旧数据集自动从 train 切 10% 并标注 `val_source` |
| 评测 | `eval.coco-map` | 预测缓存复用（一次推理，多次评测）；ΔmAP50 的 95% bootstrap CI（按图配对，500/300 轮可调） |
| 切片 | `eval.slices` | small/medium/large、crowded、low_light、kitchen/traffic 切片；逐切片 Δ+CI；坏例落表 `badcases.jsonl` |
| 挖掘 | `mine.hard` | 未入集候选池反选：密集/低光/类别规则 + 模型不确定性；同时产出同量随机对照池 |
| 定向补数 | `dataset.extend` / `dataset.extend-rand` | 在基准数据集上仅扩充 train（test/val 固定），定向 vs 随机对照 |
| 门禁 | `eval.regression` | **真实模型门禁**：①整体非劣性（Δ CI 下界 ≥ -0.01）②目标切片 CI 下界 > 0 ③其它切片点估计 ≥ -0.03；样本不足判 insufficient，失败退出码 1 阻断发布 |
| 回流 | `loop.badcase-ledger` / `loop.requirement` / `loop.rounds` | 坏例台账 → 数据需求单 → 轮次看板（每轮指标曲线数据） |

**第一轮闭环实测（2026-11-22，p-4b7204）**
- v8：1500 图（train 1080 / val 120 / test 300，test_ids_hash 固定）；12 epoch 微调，val mAP50=0.5523；
- 评测：微调 0.5706 vs 预训练 0.591（Δ=-0.0204，95% CI [-0.0192,+0.0023] → 无显著差异）；
- 切片（v8 基线模型）：crowded Δ=-0.0406、kitchen Δ=-0.035 显著退化，small Δ=-0.0059 不显著；低光切片 n_gt=44；
- 挖掘：800 候选 → 300 难例（密集 133 / 类别 96 / 不确定性 45 / 低光 26）+ 300 随机对照；
- 定向补数（只扩充 train，test/val 固定）：test mAP50=0.5715；随机对照：0.5696（基线 0.5706）；
- 切片对照：定向 crowded Δ=-0.0222（CI 跨 0） vs 随机 crowded Δ=-0.0296（CI 显著为负）→ **定向比随机好约 +0.0074，但绝对提升未达显著**；
- 门禁（目标 crowded）：整体非劣性/目标切片显著提升/其它切片（kitchen -0.037）三项均失败 → **发布被阻断**，回流需求单 +400 张 crowded 候选；
- 结论：硬门禁按设计工作（不显著就不放行）；下一轮应扩样本/延长训练后再验。

要点：
- **统计口径**：100 张测试图测不出 +0.005 的差异（CI 半宽约 ±0.03）；默认把 test 扩到 300 张，短小切片（n_gt<20）标记 insufficient 不参与硬门禁；
- **口径对账**：训练 val 与评测 test 是不同集合（manifest split 可 SQL 验证），旧版本数据集标注「val=test，口径旧」；
- **作业卡标签**：每张卡带轨道 chip（主线/大模型数据/具身/基础设施），站点页支持「主线 / 主线·真实链路 / 实验室 / 全部」筛选，默认只显示主线；大模型数据、具身、流式与演示卡归入实验室，结论默认探索级。
- 业务上下文见 `docs/business.md`（车队规模、预算、OKR、验收标准）；
- 分层实验教程见 `docs/labs/coco-experiments-tutorial.html`（L1 配置探针 → L2 配置确认 → L3 定向 vs 随机 → L4 扩规模，含操作步骤、判定规则、日志模板与纪律）；
- 训练报告新增 `epochs_requested / epochs_ran / best_epoch / early_stopped / patience / lr0`（A1 修复，2026-11-22）：轮数上限默认 50 + 早停 10，结论卡直接显示「实际 X/Y 轮、最优第 N 轮」。


## COCO 闭环主线（2026-11-22 第三轮施工后）

一轮闭环 = 下面这条链路，每一步的输入都按**资产版本**钉选，结论可沿血缘追到数据集版本、权重版本和代码 commit：

```
dataset.coco / dataset.extend ─▶ lakehouse.ingest（版本化） ─▶ quality.dbt ─▶ lakehouse.read ─▶ train.yolo-ft
      ─▶ eval.coco-map（挑战者 vs 冠军/预训练，1000 轮配对 bootstrap）
      ─▶ eval.slices（面积/密集/低光/类别组） + eval.shift（低光/雾/运动模糊/压缩）
      ─▶ loop.badcase-ledger ─▶ loop.requirement ─▶ eval.regression（门禁） ─▶ release.promote（冠军）
      ─▶ loop.rounds ─▶ lakehouse.loop（闭环产物入 marts） ─▶ quality.dbt
      ─▶ mine.hard（按需求单挖掘，含域偏移） ─▶ dataset.extend / dataset.extend-rand（定向 vs 随机对照） ─▶ 下一轮
```

关键约定：
- **作业规约**：服务启动时校验 jobs.js（`${IN_X}` 与 inputs 双向一致、同角色输入互斥、输出目录不重叠），不合规拒绝启动。
- **运行绑定代码版本**：每次运行记录 commit / 未提交改动（patch 存 `data/runs/<runId>.patch`）/ 脚本指纹 / 服务是否需重启。
- **门禁**：不通过 = 退出码 3（运行成功、结果入账、判定不通过）；`release.promote` 只接受判定为通过的门禁版本（服务端强制）。
- **湖仓**：对象 `s3://warehouse/raw/<node>/v<N>/`，表带 `dataset_node / dataset_version`，同版本重复入湖幂等并打 Iceberg tag；训练使用湖仓导出数据时，服务端要求该数据入湖后有通过的 dbt 门禁。
- **dbt**：列级断言 + 8 条跨表断言（版本内唯一、表与对象一致、test 不泄漏进 train、Δ 点估计落在 CI 内、门禁可追溯到评测等）。
- **卡片性质**：`kind=demo/env/ops` 的卡片标注「模拟/演示 / 环境检查 / 运维」；站点页可筛「主线·真实链路」。

| 新增/改造作业 | 站点 | 作用 |
|---|---|---|
| `eval.shift` | 07 | 域偏移评测：测试集确定性退化（GT 不变），挑战者 vs 基线配对 CI，输出 `shift:<kind>` 切片 |
| `release.promote` | 08 | 门禁通过的权重晋升为冠军（champion.json + champion.pt + 发布历史），成为下一轮评测默认基线 |
| `lakehouse.loop` | 02 | 评测 / 切片 / 门禁 / 台账 / 难例池 / 需求单 / 轮次写入 `iceberg.marts.*` |
| `lakehouse.ingest` / `read` | 02 | 版本化入湖与按版本读取，支持扩展集 |
| `eval.regression` | 07 | 以评测/切片/域偏移/需求单版本为输入，校验同源后判定 |
| `mine.hard` | 03 | 需求单驱动；域偏移目标在退化候选图上挖不确定样本；随机对照独立抽样 |

## 2026-11-23 迭代：闭环主线与结论分级

- **闭环主线 `sdc-mainline-<项目ID>`（33 节点，工作流名按项目隔离）**：基础轮（入湖 → dbt → 导出 → 训练 → 评测 / 切片 / 域偏移 → 台账 → 需求单 → 门禁）→ 定向组（按需求单挖难例 → 扩展建集 → 入湖 → dbt → 导出 → 重训 → 再评测，基线 = 本实例第一轮权重）→ 随机对照组（同量随机补数，串行在定向组之后，同样流程）→ 定向 vs 随机配对比较 → 再门禁 → 轮次 → 发布（门禁未过或非生产级时跳过）→ marts → dbt → 流水线总报告。目标切片固定为业务 OKR 的 `small`（不再从测试集挑最弱切片）。实例内输入用 `instance`（本实例上游产出）、`instance:<节点名>`（本实例指定节点的产出，如第二轮基线取 `instance:train`）与 `pinned`（本实例入湖时解析一次的数据集版本），不会漂移、不会被手动运行插队。
- **配方对照 `sdc-recipe`**：同数据同种子，三组训练配方串行对比，出一份总报告。
- **流水线总报告**：每个实例一份带版本的报告（执行摘要、甘特时间轴、分阶段结论复用节点图表、Δ 分解、可信度矩阵、历次趋势、行动项），可下载 Markdown + 图表 zip，并写入 `iceberg.marts.pipeline_runs / pipeline_nodes`（有 dbt 断言）。
- **结论分级**：可信度 12 项检查 → 可信 / 部分可信 / 不可作结论；之上再做生产级认证（编排实例 + 同实例上游 + 上游都是生产级 + 代码干净 + 可信 + 专属规则，见 `lib/grade.js`）。门禁、发布、总报告总判定只认生产级；其余为探索级。
- **已删除的卡**：`eval.metrics`、`eval.compare`（模拟预测演示，已被真实评测取代）、`spark.minhash`（与 `quality.minhash` 重复）、`clean.yolo-smoke`、`loop.report`（被流水线总报告取代）。
- **测试**：`scripts/test_all.sh`（语法检查 + `tests/` 单元 / 契约测试）。端到端：`scripts/r10_verify.py`；历史轮次验证脚本归档在 `scripts/dev/`。

## 环境要求

| 依赖 | 版本 | 说明 |
| --- | --- | --- |
| Node.js | ≥ 18（建议 22.13+） | 零依赖，无需 `npm install`；`SDC_STORE=sqlite` 需 22.13+，否则自动回退 json |
| Python | 3.10+ | 仅在跑 `labs/` 下的实验脚本时需要 |
| 环境包 dataclose | — | 调度器与湖仓栈（DolphinScheduler / MinIO / Trino / Spark），路径由 `DATACLOSE_DIR` 指定 |

配置方式：复制 `.env.example` 为 `.env` 并按需填写。`.env` 已被忽略，不会入库。

```bash
cp .env.example .env
# 至少改掉 MINIO_ROOT_PASSWORD / DS_PASS / SDC_ORCH_TOKEN，再填 NOVEL_API_KEY
```

## 数据与资产声明

本仓库只包含代码、脚本与文档，**不包含**任何数据集、模型权重或运行产物：

- 小说原文、KITTI/NuScenes、COCO 等数据均在 `data/`（外置目录或软链接）下，已忽略；
- 训练权重（`*.pt` / `*.bin` / `*.safetensors`）、日志（`logs/`）、实验产出（`labs/*/out/`）均已忽略；
- 若你克隆后自己跑实验，请确认所用数据集（尤其是小说全文）的授权范围，不要将受版权保护的数据推到公开仓库。

## 许可证

[MIT](LICENSE)
