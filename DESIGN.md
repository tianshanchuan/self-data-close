# 设计计划与自检

## 定题

给谁：在本地环境包里跑闭环数据管线的人（学习路径学员、数据工程师）。
最重要的一件事：看清八站在哪、每站能跑什么、跑完留下什么、失败在哪一行。

## 设计计划

| 项 | 内容 |
| --- | --- |
| 色彩 | 底 `#F3EDE0` / 面 `#FBF7EE` / 主文 `#221B12` / 次文 `#6D5F4D` / 线 `#D8CFBC` / 强调 `#B23A1C`；语义 ok `#2E6B43`、warn `#8A5B00`、err `#A92A1C` |
| 字体 | 正文 PingFang SC 系统栈；数据与编号 SF Mono 栈；阶梯 12 / 13 / 14 / 16 / 20 / 28（正文 16px、行高 1.75） |
| 版式 | 概念：数据铸造厂的控制台。桌面 = 左侧常驻八站管线 + 右侧工位 + 右侧日志抽屉；移动 = 顶部横滑管线 + 单列内容 + 全屏抽屉 |
| 记忆点 | 「闭环管线轨」：八站常驻左栏，状态点来自真实探针与产物；有作业在跑时该点转为火漆红脉冲 |

自审一句：这套配色与结构套到任意 SaaS 看板上成立吗？不成立——暖纸底 + 火漆红信号 + 等宽读数 + 轨式导航是从「数据管线 / 仪表」这个题材里长出来的；通用看板是深蓝底白卡片。风险只押在管线轨一处，其余保持安静。

## 线框

桌面（≥1024px）：

```
┌──────────────────────────────────────────────────────────────┐
│ ▣ 数据铸造厂  self-data-close      探针 ●●○○○      刷新 帮助 │
├───────────┬──────────────────────────────────────────────────┤
│ 闭环管线   │  01 / 08 · 采集与摄取                            │
│ 01 采集与摄取 ● │  一句话说清这一站做什么                        │
│ 02 存储与湖仓   │  为什么重要（左侧火漆红线）                   │
│ 03 挖掘筛选     │  ── 运行作业 ─────────────────────           │
│ 04 清洗与标注   │  ┌作业卡┐ ┌作业卡┐ ┌作业卡┐                  │
│ 05 训练集构建   │  └──────┘ └──────┘ └──────┘                  │
│ 06 训练         │  ── 输入与产出 ── [输入面板] [产出面板]      │
│ 07 评测与仿真   │  ── 最近运行 ── 表格（时间/作业/状态/耗时）  │
│ 08 监控回流 ●   │  ── 如何验证 ── 编号步骤                    │
│ ─────────── │                                                  │
│ 编排调度 / 观测 / 关于                                     │
└───────────┴──────────────────────────────────────────────────┘
                        ▲ 运行作业 → 右侧抽屉：深色日志流 + 停止 / 下载
```

移动（375px）：

```
┌──────────────────┐
│ ▣ 数据铸造厂      │
│ 探针 ●●○○○  刷新 │
├──────────────────┤
│ 01采集 02存储 03…│ ← 横滑管线
├──────────────────┤
│ 01 / 08 · 采集   │
│ 标题与说明       │
│ [作业卡]         │
│ [输入] [产出]    │
│ 最近运行表格     │
│ 如何验证         │
└──────────────────┘
  抽屉：全宽、从底部占 100% 高度
```

## 增补：湖仓工作台（存储站）

在不新增视觉母题的前提下，存储站补三段功能，沿用同一套 token 与卡片语言：

1. **服务入口**：每个栈内服务一张卡——状态点（真实探针）、角色 chip、用途说明、入口按钮（外链新开）、端口与账号以等宽字压在卡脚。MinIO / Iceberg REST / Spark / Trino 各自能做什么写清楚。
2. **元数据浏览**：命名空间 chips → 表列表，每行带「查询此表」，点击把 `SELECT * FROM iceberg.<ns>.<table> LIMIT 20` 填进工作台。
3. **SQL 工作台**：深色等宽编辑器（与作业日志同一套墨色面板），示例 chip、Ctrl+Enter 执行、结果表（列名、行数、耗时、NULL 弱化）。

交互自洽：入口卡 →（内链）滚动到浏览或工作台；浏览 → 生成 SQL → 执行 → 结果留在页面；探针状态随 15 秒轮询更新。状态点、chip、按钮全部复用既有组件，不新增字体与色值。

## 增补：数据台账（项目与数据）

1. **项目即流水线**：顶栏常驻项目选择器；「项目与数据」页以项目卡呈现（资产、节点、版本、运行四个读数），进入台账后先看「闭环节点」——八站一行一站，点节点筛选资产，把「数据属于哪一步」一眼对上。
2. **资产台账**：行内是资产名、节点（站点编号 + 作业名）、版本徽标（火漆红描边 `vN`）、类型 chip、大小、入账时间；操作只有「预览」「SQL」两个动作，对应底层的两种查询引擎（文件走 DuckDB，表走 Trino）。
3. **预览抽屉**：沿用日志抽屉的墨色面板语言。上半部是数据预览（表格 / 图片画廊 / 视频 / 文本 / 数据集卡片），下半部是查询终端（深色等宽编辑器 + 执行 + 结果表），一份数据一个终端，SQL 默认由数据本身生成。
4. **站点联动**：每个站点页插入「本项目资产」，同一份数据在站点上下文里也能预览与查询，不强迫回台账页。

本轮新增组件全部复用既有 token 与卡片语言；唯一的新记号是版本徽标（描边火漆红），它承载真实版本信息，不是装饰。

## 增补：学习地图与概念提示

- **知识点即内容**：把 12 周路径的 56 个知识点建模为「概念卡」，绑定到真实页面元素（站点导航、作业卡、区块标题、湖仓服务卡、台账区块）。悬停/聚焦弹出：一周位置、覆盖状态、概念、关联作业与跳转——学习者在工作台里就地理解「这一步在学什么」。
- **学习地图**：按周分组的台账式列表，覆盖状态用既有语义色，已跑通知识点带真实运行徽标（数据驱动，不是静态声明）。
- **评测工作台**：四块证据卡（指标 / 对照 + CI / 污染 / 门禁），CI 用纯 CSS 画区间条；所有数值来自评测资产，不是写死的示例。

## 增补：仿真闭环卡

评测工作台第五块「仿真验证」：两行读数（MetaDrive 成功率、采集坏例、机械臂距离）加一句结论，把「仿真跑坏 → 采坏例 → 调整 → 再跑」的分数变化摆在同一张卡上；具体坏例明细在项目台账里按节点与版本可查。

## 增补：实战教程页

三个简历级项目做成步骤清单：每步显示编号、说明、检查点、去哪个页面；作业步骤的状态来自真实运行记录（当前项目内成功即亮「已跑通」），手动步骤（建项目、DS 编排）用本地勾选。顶部进度条按已完成步数填充，项目卡包含耗时/磁盘/数据源与面试讲法，让「学到哪、还差什么」一眼可见。

## 交互逻辑

- 左栏是唯一导航，站点状态由产物与运行记录推导，点击即进入；站点页从「做什么 → 为什么 → 跑作业 → 看输入产出 → 最近运行 → 怎么验证 → 上下游」固定顺序，八站同一套模板。
- 运行作业：轻量作业直接执行；带 `warn` 的作业先弹确认。执行中按钮变为「查看日志 / 停止」，抽屉自动打开并流式输出，失败行标红并可一键滚到首个错误。
- 编排页：会话状态 → 项目（可建）→ 工作流（可一键同步并启动）→ 实例（状态与耗时），空态给出「一键启动完整流水线」动作；DS 按工作流依赖自动串行 / 并行，复杂依赖仍可去官方控制台调整。
- 观测页：探针表 + 运行表（可筛选）+ 产物清单，三者都可点进日志。
- 轮询：15 秒静默刷新探针与运行；输入框聚焦或弹窗打开时跳过重渲染。

## 反模板清单（逐条）

| # | 条目 | 本设计 |
|---|---|---|
| 1 | 紫蓝渐变 / 紫色 accent | 无；暖纸底 + 火漆红 |
| 2 | 毛玻璃 + 大圆角 + 柔和阴影三件套 | 无；平面 + 发丝线 + 圆角 3/6px |
| 3 | 居中 hero + 双按钮 | 无；左对齐的控制台头部 |
| 4 | 每节 fade-up | 无；仅抽屉滑入、toast 出现、运行中状态点脉冲 |
| 5 | emoji 图标 / 全大写 eyebrow | 无；内联描边 SVG；中文小标签 |
| 6 | 非序列内容用 01/02/03 | 管线本身是序列，编号承载真实位次，保留 |
| 7 | Inter / Roboto 当标题 | 无；系统中文无衬线 + 等宽数据 |
| 8 | 卡片 hover 上浮发光 | 无；hover 只改边框色，主按钮反白 |
| 9 | AI 味文案 | 无；用「采集 / 去重 / 卡片 / 回流」这类工序词 |
| 10 | `A · B · C` 元信息行 | 无；元信息以 chip 承载 |

记忆点唯一性：全页只押「左栏管线轨」；其余组件（卡片、表格、日志）保持标准与安静。

## 自检表（实测，非声明）

| 检查项 | 结果 | 测量方式 |
| --- | --- | --- |
| 正文对比度 | 14.59:1 | WCAG 公式，ink/paper |
| 次要文字 | 5.30:1 | muted/paper |
| 强调文字 | 5.12:1 | signal/paper |
| 反白按钮文字 | 5.12:1（火漆底）/ 14.59:1（墨底） | paper/signal、paper/ink |
| 深色日志面板 | 12.88:1（正文）/ 6.16:1（暗字）/ 8.25:1（错误红） | log 面板实测 |
| 全站对比度违规 | 0 处 / 29 个「页面 × 宽度」组合 | CDP 审计脚本逐文本节点计算，阈值 4.5 / 大字 3 |
| 字体家族 | 2 个（正文栈、等宽栈） | 计算样式统计 |
| 字号阶梯 | 6 级：12 / 13 / 14 / 16 / 20 / 28 | 计算样式去重 |
| 正文行高 | 1.75，正文 16px | CSS token |
| 间距 | token 全为 4 的倍数（4/8/12/16/20/24/32/40/48/64） | 计算样式统计；唯一分数值来自 `margin-left: auto` 对齐解析，非设计间距 |
| 圆角 | 3px / 6px 两档 + 状态点 50%（功能圆） | 计算样式去重 |
| 375 / 768 / 1280 横向滚动 | 无，14/14 组合 `scrollWidth == innerWidth` | CDP 实测 |
| 触控目标 | ≤1023px 全部控件 ≥44px；桌面指针目标 36–38px（有意，非触屏） | CDP 实测 |
| 键盘焦点 | `:focus-visible` 2px 火漆红轮廓 + 2px 偏移；原生可聚焦元素 | CSS + 语义标签 |
| 标题层级 | h1 唯一；无 h1→h3 跳级 | CDP 统计各页标题顺序 |
| reduced-motion | 动画/过渡降为 0.01ms | CSS media query |
| JS 运行错误 | 0（全页面无 exception / console.error） | CDP 监听 |
| 交互验证 | 点击「运行」→ 抽屉打开 → 日志流式输出 → 状态成功 → 可关闭 | CDP 模拟点击 |

## 交付

- 可运行：`node server.js` → http://127.0.0.1:8400
- 设计说明：本文件
- 自检：上表

## 追加（作业运行参数）

- 作业参数统一为「声明式」：`jobs.js` 的 `params: [{key,label,default,min,max,hint,type}]`，命令用 `${VAR:-默认}` 引用；服务端只注入声明过的键，数字做 min/max 校验，文本清洗引号/换行。
- 前端在作业卡渲染参数输入框（数字/文本），点「运行」时随请求传 `{projectId, ...params}`；输入为空按默认值跑。
- 当前 50 个作业中 29 个暴露参数（阈值、比例、轮数、尺寸、种子数、张数等），其余为固定管道/下载/报表类。
- 自检：32 组合（页面 × 宽度）0 对比度违规、0 溢出、0 JS 错误；参数端到端验证 limit=5/12/30/50 均按值生效。

## 追加（参数审计第二轮）

全量对比「脚本 argparse 默认值 vs 作业 cmd / params」后发现 19 个作业仍有隐藏默认值，补齐 13 个（种子、置换数、比例、批大小、topic、分片大小、余量），其余为输出路径与 dry-run 无效项。同时修复合并时产生的「重复 params 行导致后者覆盖前者」缺陷（eval.metrics/regression/kappa/train.yolo-ft 等 9 个作业）。最终 32/51 作业、61 个可调项；参数类型支持数字（含 min/max）、文本（清洗）、布尔（复选）。UI 与 32 组合审计（0 违规）通过。

## 追加（僵尸运行与项目注册表自愈）

- 僵尸运行：服务启动时把残留 `running` 运行标记为「已中断（服务重启或进程丢失）」；停止接口对未跟踪的运行直接标记中断并返回 `marked`；卡片显示「失败 · 已中断（原因）」。
- 项目注册表：`projects.json` 改为临时文件 + rename 原子写入；启动时扫 `data/projects/*/assets.json` 自动补回缺失项目，避免注册表被写坏后项目"消失"。
- 事件记录：一次 `clean.yolo` 运行在服务重启前被人为停止，修复前卡片永远显示"正在运行"；修复后状态为 `error`（已中断），`clean.yolo` 在 p-4b7204 的 lastRun 正确指向该次运行。

## 修复记录（代码审查 A+B+C+D，2026-11-22）

### A · 服务器安全与正确性
- `serveAssetFile`：Range 非法区间（start>end）不再抛 `ERR_OUT_OF_RANGE` 崩进程，返回 416；Range 正则锚定、支持后缀区间、流错误兜底。
- 资产文件路径包含判定改为 `realpathSync + path.relative`（替代字符串前缀），兄弟目录/出 ROOT 均 403。
- `scanFiles` 跟随符号链接（visited 防环 + 深度上限），快照用 `fsp.cp dereference` 拷真实文件；资产记录带 `跳过 N 个不可读/环链接文件` 说明。实测 `train.yolo-ft` 快照从 0 张 jpg → 50 张 jpg。
- 同作业并发：`readBody` await 后复核 running（补 TOCTOU）；超时/停止 SIGTERM 后 8s 升级 SIGKILL。
- Host/Origin 校验（非 localhost 403）、POST 非 JSON 415、安全头、/api 未知路径 404 JSON。

### B · 数值与指标可信
- 中文 shingle：`\w+` 分词 → 字符 n-gram（与 spark_minhash 一致），空签名显式跳过；污染扫描由「100% 假阳性」修正为真实 0%。
- Reacher obs 修正为 `obs[8:10]`（tip-target），专家 PD 用 `-obs[8:10] + qvel 阻尼`；成功率阈值 0.1。实测 sim.arm：随机 16.7% → PD 100%（距离 0.162→0.07）。
- sim.bc_arm：训练/评测/独立测试 seed 分离 + 真 DAgger（策略状态 + 专家标签），并记录专家天花板；实测 67%→67%（持平，天花板 67%），如实报告。
- coco_build 汉明距离用 `unpackbits` 求和（实测 255→8），去重真正生效。
- 门禁 `eval_regression` / `dbt_gate` 失败 `sys.exit(1)`；PII 报告样例掩码；token id `hash()` → `crc32`；`inspect_dataset` 兼容单行卡片并缺卡即失败；`eval_coco_map` 未知类跳过、无预测报错；`stream.spark` 参数 `SECONDS`→`DURATION`（bash 保留变量）。
- 原子写：`scripts/_common.py` + coco_build/pii_scan/semantic_dedup/sampling/hf_pack/sim_arm/sim_bc_arm 报告改为 tmp+replace；hf_pack 修复 docs 累计与 fill_ratio。

### C · 平台一致性
- 评测工作台：按节点读取各自最新资产（metrics/compare/contamination/regression/coco/sim），切项目清空 `evalData`，资产签名变化自动刷新；实测 6 张卡全部有数、空项目自动清空。
- 站点状态/最近运行/成功次数改为按当前项目过滤；修正"最近运行"倒序 bug。
- 日志 SSE：详情返回 `logTailFrom`，已结束运行不再重放；抽屉显示实际参数与已解析命令；日志 DOM 上限 3000 行。
- 快照提交改为「暂存目录 + 同步提交」：版本号在提交时取、跳过磁盘陈旧版本目录、合并写台账；解决并发完成时资产互相覆盖（实测同时跑 sim.arm/sim.bc_arm 两个资产均入账）。版本保留最近 3 个。
- `writeAssets`/`saveState` 原子写 + 退出时 flush；SIGINT/SIGTERM 优雅退出（先停作业再落盘）。
- jobs.js：补 needs/produces（clean.yolo→dataset.coco、eval.coco-map→train.yolo-ft、KITTI 类作业→collect.kitti、pointcloud→collect.nuscenes、下载作业补 produces）；代理改为可被环境变量覆盖；参数量程收敛到 timeout 量级。

### D · 前端加固与自检
- 全局 `num()/pct()/safeHref()` 守卫评测 JSON；`setMain` 错误边界；`openDialog` Esc + aria-modal；skip link 只移焦点不再劫持路由；`<ol>` 包 `<li>`；CSS 补 `--signal-ink/--ink-2`；本地存储安全包装；ResizeObserver 重渲染断开；删除空转 `data-elapsed` 定时器；`refreshAll` 竞态令牌 + 失败提示去抖；`/api/runs?project=` 过滤。

自检：32 组合（页面 × 1280/768/375）0 对比度违规、0 横向溢出、0 JS 错误；Range 416 / 兄弟目录 403 / Host·Origin 403 / 非 JSON 415 / /api 未知 404 实测；并发提交两资产均入账；eval 页空项目清空、六卡有数。

## 追加（作业代码查看/编辑 + Flink，2026-11-22）

**设计计划（≤12 行）**
- 色彩：沿用平台 token（纸底 / 面 / 墨 / 次文 / 火漆红信号）；代码区独立暗底主题（墨色 #1c1914，语法色：关键字火漆橙、字符串苔绿、注释灰）。
- 字体：正文 PingFang SC（16px/1.8），代码 SF Mono 13px/1.65，行号 11px。
- 版式：卡片内 `代码徽标 + 查看/编辑` → 右侧 860px 抽屉（移动端全宽）：顶部路径/语言/行数/只读标记 → 中部 CodeMirror → 底部保存/恢复/关闭；总览页为「搜索 + 按三档分组表格 + 查看/编辑」。
- 记忆点：抽屉内代码左缘不做花哨装饰，只有真实信息（语言徽标、只读标记、备份提示）——工具就该像工具。
- 反模板：无渐变、无毛玻璃、无居中 hero；编辑器主题与全站纸墨体系一致。

**实现**
- 服务端：`buildCodeCatalog`（jobs.js 解析 + 手工补充 dbt/flink 文件）、`codeAbs/codeEditable` 白名单、`/api/code/list|?path=|save|backups|restore`；保存前语法检查、tmp+rename 原子写、`data/code-backups` 备份；只读拒绝（教学脚本/胶水/固定管道）。
- 前端：卡片代码徽标与按钮、代码抽屉（CodeMirror 5 本地 vendor、只读/编辑两态、语法错误回显、恢复备份）、代码总览页（三档分组 + 搜索）、“作业代码” rail 入口。
- Flink：`streaming/flink/{docker-compose.yml,jobs/jobs.sql}` + `scripts/stream_flink.py`（compose 起集群、sql-client -f 提交、解析 `[ERROR]` 判失败、结果拷回、清理旧输出）。

**自检**：33 组合（含作业代码页 × 三宽度）0 对比度违规、0 横向溢出、0 JS 错误；代码保存/语法检查/只读拒绝/恢复备份实测；Flink 作业实测 300 事件 → 5 个传感器分组计数与均值入账。

**质量把关**：code-review-assistant 审查（见下条）。

**质量把关（code-review-assistant 复审后修复）**
- 备份命名带路径指纹（sha1(rel)），列表/恢复严格匹配；跨文件恢复被拒（实测 403 之外返回明确错误）。恢复前自动备份当前内容，恢复内容先过语法检查，失败回滚。
- 检查器扩展：`.py`（py_compile，编译产物落临时 .pyc 后删除，不再留 `__pycache__`）、`.sh`、`.yaml`、`.json`、`.js`、`.toml`、`.sql`（引号/括号配平 + 语句存在性；真实执行交给作业）；解释器缺失时明确报错，不再回显 `undefined`。
- 保存用唯一临时文件名（UUID）并保留原权限；每个文件备份裁剪到最近 20 个；`/api/code` 读文件加 2MB 上限；目录清单按 mtime/size 缓存行数。
- `docker-compose.yml` 移出可编辑档（编排文件只读）；`streaming/flink/jobs/jobs.sql` 保持可编辑。
- 前端：`disposeCodeEditor()` 在渲染/关闭/打开其它抽屉时统一释放 CodeMirror；搜索改为只更新 `#code-sections` 容器（防抖 + 输入法保护，不再整页重建）；恢复备份改用 `openDialog` 确认；保存后行数与 meta 即时刷新。
- Flink 脚本：行数注入失败即报错（不再静默跑默认/无界源）、`subprocess` 超时转为可读错误、REST（8081/overview）判断集群就绪、宿主机结果目录先清理再复制、`rm` 失败给 warning；jobs 超时提高到 1800s；生成物进 `.gitignore`。
- 复核说明：审查员提出的“sql-client 走 embedded MiniCluster、TaskManager 闲置”一条经实测否定——集群 REST `/overview` 显示 `taskmanagers:1`、`jobs-finished:4`，作业确实跑在 compose 起的集群上。

## 追加（输入版本钉选，2026-11-22）

- 机制：`jobs.js` 声明 `inputs:[{key,node,fallback,file?,optional?}]`；`/api/jobs` 为每张卡附带 `inputOptions`（版本列表 + latest）；`POST /api/jobs/:id/run` 接受 `inputs:{dataset:"v4"}`；`resolveRunInputs()` 在启动时校验并解析为快照目录，注入 `IN_*=路径` 环境变量，`run.inputs` 与资产 note 记录版本；无快照回退实时产物并显式标注；显式钉选已清理版本直接 400。
- 覆盖：train.yolo-ft、eval.coco-map（dataset + weights）、clean.yolo / clean.yolo-smoke。
- 验证：训练钉选 dataset=v4 → 命令使用 `assets/dataset/dataset.coco/v4/coco_dataset`，run.inputs 记录 {version:4, assetId, source:snapshot}；评测钉选 dataset=v4 + weights=v3 → 命令同时使用两份快照并成功出数；非法版本返回 400 并列出可用版本；被保留策略清理的 v1 显式钉选返回明确错误；UI 下拉渲染正常（0 JS 错误）；33 组合审计 0 对比度/0 溢出/0 JS 错误。

## 追加（数据集入湖：MinIO → Iceberg REST → Spark → Trino → dbt，2026-11-22）

**目标**：把「湖仓接入」从演示表升级为真实闭环——建集产物和评测结果真实写入对象存储 + Iceberg 表，经 Trino 回查，再进 dbt 质量门禁，和采集/清洗/训练/评测一样可在平台里跑、可入账、可预览。

**分层与落地（对齐企业 bronze/silver/gold）**
- Bronze `iceberg.raw.dataset_manifest`：manifest.parquet 每图一行（image_id/file_name/width/height/n_boxes/split），`PARTITIONED BY (split)`；数据文件 `s3://warehouse/raw/...`。
- Silver `iceberg.staging.dataset_split_stats`：按 split 聚合 images/boxes/avg_boxes/max_boxes；`iceberg.staging.eval_metrics`：评测 JSON 摊平成 (source, metric, value) 长表（mAP/污染/回归）。
- Gold `iceberg.marts.dataset_quality`：分片样本占比/标注框占比，供看板与门禁。
- 写入引擎：容器内 Spark（tabular spark-iceberg）经 REST catalog `demo` 写表；查询引擎：Trino（catalog `iceberg`，同一个 REST）跨引擎直查；两者共享 MinIO `warehouse` 桶。
- 平台作业 `lakehouse.ingest`（存储站）：`needs: storage.up + dataset.coco`，`inputs: dataset`（可钉版本），产物 = 入湖报告 JSON + 4 张表资产（kind=table，预览走 Trino）。报告记录每层 rows/files/location（`s3://...` 真实对象路径）。
- dbt 门禁升级：sources 扩展到 raw/staging/marts（28→21 断言中 20+ 条源于新表），`quality.dbt` 改为在入湖后运行；实测 PASS=21 ERROR=0。

**Spark 踩坑（记录给后来者）**
- `DROP TABLE IF EXISTS` 对不存在的表在旧版 REST 上会因错误体解析失败 → 改用 `CREATE OR REPLACE`。
- `SELECT * FROM parquet.\`/path\`` 会被当成 catalog 解析 → 先 `CREATE OR REPLACE TEMPORARY VIEW ... USING parquet OPTIONS (path '...')`。

**自检（实测）**
- 平台内运行 `lakehouse.ingest`（钉 dataset=v4）：raw 50 行 / 2 文件、staging 统计 2 行、marts 2 行、eval_metrics 17 行；Trino 回查一致，`$files` 元数据表给出 s3:// 路径；`SELECT split,count(*) ... GROUP BY` → test 10 / train 40；表资产预览返回 50 行 × 6 列、17 行 × 3 列。
- dbt：21 PASS / 0 ERROR / 0 WARN。
- UI：42 组合（14 页 × 1280/768/375）0 对比度违规、0 横向溢出、0 JS 错误（存储站含入湖卡片；CDP 审计，Chrome headless 需 `--disable-crash-reporter` 才能在沙箱内稳定运行）。

## 追加（图片入湖 + 下游 PySpark 并行读取，2026-11-22）

**问题**：首版入湖只把 manifest 元数据写进 Iceberg，图片仍在本地磁盘，下游（训练/清洗/评测）读的还是本地目录——上下游生产代码并没有真正切到湖仓。

**改动**
- 上游接入（`lakehouse.ingest` 扩展）：图片与标注作为对象并行上传 MinIO（`s3://warehouse/raw/<vN>/images/<split>/`、`annotations/`），只上传 manifest 引用的样本；新建 `iceberg.raw.dataset_images` 指针表（image_id/file_name/split/s3_uri/bytes/sha16）。报告新增 objects 段（prefix/uploaded/images/annotations/totalBytes）。
- 下游消费（新增 `lakehouse.read`）：容器内 PySpark 任务读 Iceberg 表，分区内用 pyarrow 原生 S3 客户端 8 线程直读 MinIO 对象并校验字节数，宿主再 8 线程并行物化导出目录（images/、annotations/、manifest.parquet、数据卡）；`read_report.json` 记录 sparkRead（manifestRows/imageRows/objectsRead/bytesVerified/splits）与 materialized。
- 下游接入：`clean.yolo` / `clean.yolo-smoke` / `train.yolo-ft` / `eval.coco-map` 的 inputs 增加可选 `lakehouse`（node `lakehouse.read`，asset 指定 `coco_dataset`），cmd 优先用 `${IN_LAKEHOUSE}`；输入解析新增 `inp.asset` 指定资产名（同一节点多资产时不再误选报告 JSON）。

**为什么不是 Spark 直接 binaryFile 读 S3**：镜像内只有 hadoop-client，没有 hadoop-aws/aws-java-sdk-bundle（容器无外网装不进来）；且 Iceberg S3FileIO 只服务于表。当前做法是 PySpark 分布式调度 + 分区内 pyarrow 并行直读对象，语义上仍是"PySpark 并行读取"，且无需改镜像。若企业环境具备 S3A，可替换为 `spark.read.format("binaryFile")`。

**实测**
- 入湖：52 个对象（50 图 + 2 标注）8.85MB；表 `raw.dataset_images` 50 行，`$files` 路径可查；Trino 回查一致。
- 并行读取：Spark 3.5.5，50 个对象全部读回、字节校验 8.60MB、0 失败（约 3.2s）；导出 50 图 + 2 标注 + manifest + 数据卡。
- 下游消费：`eval.coco-map` 钉 `lakehouse=v1` 成功出数（test 分片 10 图，fine_tuned vs pretrained mAP 对比）。
- dbt：24 PASS / 0 ERROR。
- 说明：`dataset.coco`（上游生产者）仍先落本地再经入湖网关进对象存储（COCO 下载/建集阶段在本机完成）；这是刻意的网关模式，避免把下载器直接耦合对象存储。

## 追加（训练任务形态：单机 GPU 训练 + Spark 只做数据工程，2026-11-22）

**结论**：训练走单机 GPU（MPS/CUDA），不让 Spark 参与梯度计算。Spark/Flink 的职责是 ETL、样本索引、预处理与缓存预热（平台里的 `spark.tokenize`、`lakehouse.read`），Iceberg 表只做元数据/版本/统计与指针。

**原因**
- YOLO/Transformer 训练是迭代式、高占用 GPU 的负载，Spark 的批式执行模型不适合；
- 对象检测 fine-tune 的瓶颈在 GPU 与数据加载，单机 1–8 卡用 PyTorch/DDP 即可；多机才上 torchrun/Ray/Horovod，仍与 Spark 无关；
- 大数据场景下 DataLoader 直读对象存储（fsspec/WebDataset/Parquet shard）足够，平台小数据用「先物化到本地缓存再训练」更稳。

**数据路径**：Lakehouse（MinIO 对象 + Iceberg 指针）→ `lakehouse.read` 物化/校验 → 训练器本地读缓存；版本钉选保证训练数据可复现（train.inputs 记录 lakehouse 版本）。

**实测**：train.yolo-ft 钉 `lakehouse=v1`（湖仓导出，40 train/10 val、46 类），1 epoch MPS 训练 26.4s，mAP50=0.1017（1 epoch 属正常水平），产物 yolo_out v5 入账。

## 追加（运行结论层 + 可视化图表 + 双语 + DeepSeek 解读，2026-11-22）

**设计计划（≤12 行）**
- 色彩：沿用纸墨 token；新增 `--chart-1..5`（冷蓝/赭石/苔绿/砖红/灰紫）作为图系列色，无渐变、无阴影。
- 字体：PingFang SC 正文 16；数字一律 tabular-nums；中英双语用同字体、字号与颜色分层（中文主、英文次）。
- 版式：报告页 = 结论头（verdict 徽章 + 双语 headline）→ KPI 数字带 → 1–2 张主图 → 解读 → AI 区块 → 边界/下一步 → 证据；卡片 = 折叠结论条（徽章 + 双语 headline + 入口按钮）。
- 记忆点：整页只保留一个视觉重音 —— 火漆红左缘的「结论/解读」条，图表本身保持安静的数据版式。
- 反模板自检：无紫蓝渐变、无毛玻璃、无居中 hero、无入场动画堆砌；图表样式完全来自平台 token。

**架构**
- `web/charts.js`：零依赖 SVG 图表内核，`renderSVG(spec, lang)` 浏览器/Node 双端可用（导出 HTML 复用），12 种图型；每根 mark 带 `<title>` 原生 tooltip，`role="img"` + aria-label。
- `conclusions.js`：确定性规则层，12 个核心节点的 builder（读产物 → verdict/双语结论/metrics/charts/nextActions），失败与无数据兜底；同一 run 重放稳定。
- `llm.js`：DeepSeek 调用（OpenAI 兼容），facts-only prompt、JSON 校验、**数字一致性校验**（允许事实取整/百分比变形，拒绝编造数字）、超时与降级。
- `server.js`：运行结束自动生成结论并落盘 `data/conclusions/<runId>.json` + `run.conclusion`；启动回填历史确定性结论（不触发 LLM）；API：conclusion / report.html / conclusions / 重新生成 LLM。
- `web/app.js` + CSS：卡片结论条、观测中心结论列、独立报告页（`#/run/<id>`，图表用 SDCCharts 渲染）、导出入口。

**验证（实测）**
- 12 个核心节点全部产出含图表的结论：如 `eval.coco-map` → verdict fail，图 grouped-bar + waterfall；`clean.kappa` → fail，图 grouped-bar；`stream.flink` → pass，图 bar（5 组窗口）。
- LLM：DeepSeek 返回通过数字校验的双语解读（示例："预标注通过，300图产出1530框，均值0.59，低置信占10.9%"）；构造伪造数字 0.999 的 mock 输出被拒绝并降级（`数字未在事实中出现：0.999`）。
- 回填：启动后为 143 条历史运行补确定性结论（0 次 LLM 调用），storage 站卡片出现 4 个 PASS 徽章。
- 浏览器：存储站卡片徽章、评测站 fail/pass 徽章、报告页 2 张 SVG 图表、无 JS 错误、无横向溢出；57 组合（19 页 × 3 视口）审计 0 对比度违规/0 溢出/0 JS 错误。


## 追加（可信度修复 P0-A，2026-11-22）

起因：溯源 `eval.coco-map` 运行 4f8b1249 发现「微调比基线差 0.325」的结论不可信（输入标注与实际不符、对比不公平、口径不一、卡片失真）。

- **命令即证据**：`expandShellVars` 按 bash 语义展开 `${VAR:-默认}`（支持嵌套、空串视为未设置），日志与 `run.resolvedCmd` 记录实际生效命令；修复旧正则在嵌套默认值下多出 `}`、遗留 `${LIMIT:-5000}` 的问题。
- **输入血缘**：可选输入默认「不使用」（权重类 `defaultLatest` 例外）；`supersedes`（lakehouse → dataset）生效时把 dataset 改写为湖仓导出的上游真实版本（`dataset=v4（经 lakehouse=v1 生效）`），显式版本冲突直接 400。日志/报告/资产 note 只显示生效输入。
- **公平对比**：`train_yolo_ft.py` 默认 `coco80` 类别映射（检测头沿用预训练，旧行为保留为 `subset` 对照）、`--freeze 10`、默认 640px；`eval_coco_map.py` 两模型同一推理分辨率（0=跟随训练），逐类 AP50、AP_small/medium/large，读取 `train_report.json` 做口径对账（训练站 ultralytics val vs 本站 pycocotools）。
- **数据卡片**：类别分布只统计本数据集样本；去重开关按实际状态写；新增 train×test 近重复检查 `cross_split_near_dups`。
- **结论语义**：每个核心结论带 `gate` 判定规则；徽章「未通过」改为「不达标」，并与「运行成功/失败」分开显示；报告显示「运行于 / 结论生成于」与站点中文名；COCO 评测的下一步改为「按 coco80 重训 / 扩大建集」，不再推荐文本污染扫描。
- **界面**：非当天运行时间带日期；产出面板不再显示 `${ARTIFACTS}` 占位符；LLM 解读输入加入 caveats 与判定规则，要求先判断方法学可信度。
- 需要重启 `node server.js` 生效（jobs.js / server.js / conclusions.js / llm.js 在启动时加载；scripts/ 改动即时生效）。备份：`data/code-backups/review-20261122-170511/`。

## 追加（COCO 闭环第二轮：数据切分、CI、切片、定向补数、真实门禁，2026-11-22）

**决策记录**：①门禁直接改造 `eval.regression` 为真实模型门禁（不新增演示重复卡，教学要有真东西）；②硬门禁（CI 判据），先把 test 扩到 300 张；③v8 重建固定 test（旧 v6/v7 结论标口径旧）；④C1/C6/stageIO + E1/E2 先行，补卡 01/02/04/06 记 TODO。

**实现**
- `coco_build.py`：三切分（train/val/test）、随机抽样式 `--pick`、`--val-ratio`、`--base-dataset`+`--add-pool` 定向扩展模式、`test_ids_hash`/`val_ids_hash`、跨切分近重复、报告与数据卡齐全。
- `train_yolo_ft.py`：train/val 分离；旧数据集自动从 train 切 10% 作 val（`val_source` 标注），test 不再参与训练。
- `_coco_shared.py`：预测缓存（一次推理多次评测）、逐图配对 bootstrap CI、切片定义（面积/密集/低光/类别组）、`eval_slice`。
- `eval_coco_map.py`：缓存复用 + `--boot` 300 轮 CI + 成本字段（images/s）。
- `eval_slices.py`：切片评测 + 逐图坏例（漏检/误检/低置信）+ 逐切片 Δ 与 CI。
- `mine_hard.py`：候选池反选（未入集 COCO 图）+ 规则/不确定性/随机对照三路挖掘。
- `eval_regression.py`：真实门禁三规则（整体非劣性/目标切片显著/其它切片不退化），样本不足 insufficient，失败 exit 1。
- `loop_ledger.py` / `loop_rounds.py`：台账 + 需求单 + 轮次看板。
- `jobs.js`：新增 6 个作业（61 个），作业 track 标签；`dbt` accepted_values 增加 val。
- 结论层：dataset（val 展示）、eval.coco-map（CI + 无显著差异语义）、eval.regression（规则明细）、eval.slices/mine.hard/dataset.extend/loop.* 新 builder；`conclusions.cost`（耗时/图每秒）。
- 前端：作业卡轨道 chip + 站点「全部/主线/扩展」筛选 + 演示卡标注 + 站点输入区改为展示上游节点与最新版本。

**验证（本轮）**
- v8 建集：1500 图 → train 1080 / val 120 / test 300，test_ids_hash 固定。
- v8 训练：12 epoch，val mAP50=0.5523（1080/120，val_source=dataset-val，独立于 test）。
- 评测缓存 + bootstrap CI 实测（v7 100 图：Δ=+0.0049，CI [-0.0109,+0.0130]，跨 0 判“无显著差异”）。
- 切片评测实测（v7）：traffic Δ=-0.0352、crowded Δ=-0.0150、small Δ=-0.0054；low_light n_gt=16 判 insufficient。
- 挖掘实测：60 候选池 → 20 张难例（密集 13/低光 3/类别 4）+ 20 张随机对照。
- dbt：accepted_values 已含 val，24 PASS。

## 追加（第一轮闭环实测结果，2026-11-22）

- v8（1500 图，test 300 固定）：基线模型 test mAP50=0.5706 vs 预训练 0.591（Δ=-0.0204，CI [-0.0192,+0.0023]，无显著差异）；val 0.5523。
- 切片：crowded -0.0406 / kitchen -0.035 显著退化（CI 上界<0）；small -0.0059 不显著。
- 定向扩展（+300 难例，test/val 固定）vs 随机对照（+300 随机）：test mAP50 0.5715 vs 0.5696（Δ差 +0.0019）；crowded 切片 Δ=-0.0222（CI 跨 0） vs -0.0296（CI [-0.0354,-0.0024] 显著退化）→ 定向比随机好 +0.0074，但目标切片未达显著提升。
- 硬门禁（eval.regression，target=crowded）：整体非劣性 FAIL（CI 下界 -0.0189 < -0.01）、目标切片 FAIL（CI 下界 -0.0298 ≤ 0）、其它切片 FAIL（kitchen -0.037）→ 发布阻断。
- 回流：坏例台账 167 条（评测坏例）+ 5 条仿真坏例；需求单目标 crowded、需补 400 张、关联坏例 43；轮次看板第 1/2 轮记录已写入 rounds.json（含 requirement 目标切片对齐）。
- 说明：这一轮没有“通过”，恰好证明门禁有效——样本量（test 300）下 0.0019 量级差异不可显著区分；下一轮增大训练轮数/样本后重跑。

## 追加（A1 缺陷修复：训练可观测性与默认值，2026-11-22）

- 缺陷定义：报告只写请求轮数，不知道实际跑了几轮/哪轮最优；默认 20 轮且无早停（ultralytics 默认 patience=100≈不早停）——属于“结论不可解释 + 坏默认值”，不是调参。
- 修复：`train_yolo_ft.py` 增加 `--patience`（默认10）、`--lr0`（默认0.01 暴露可调），`model.train(patience=, lr0=)`；从 results.csv 计算 `epochs_ran / best_epoch / best_fitness`（fitness=0.1·mAP50+0.9·mAP50-95，与 ultralytics 选权重一致）与 `early_stopped`；`jobs.js` epochs 默认 50、新增 patience/lr0 参数；`conclusions.js` train builder 显示「实际 X/Y 轮·最优第 N 轮·早停」，`best_epoch<=1` 提示“轮数不是瓶颈”，`best_epoch` 远早于 ran 提示过峰；`loop_rounds.py` 记录 epochs_ran/best_epoch/lr0/freeze。
- 验证：真实短跑（v7 数据集，2 epoch，patience=5，lr0=0.001）→ 报告 `epochs_requested=2, epochs_ran=2, best_epoch=2, best_fitness=0.281, early_stopped=false, lr0=0.001`；结论层模拟输出「实际 2/2 轮（最优第 2 轮，未早停），mAP50=0.4189」并带 line+bar 图。
- 实验与缺陷分离：L1 探针（lr0×freeze）、L3 定向 vs 随机、L4 扩规模属于实验设计（见教程），不混入缺陷清单。

## 追加（作业卡参数折叠栏 + 卡片高度解耦，2026-11-22）

**问题**：评测站同一行里「COCO 真实 mAP 评测」参数多、卡片高，`job-grid` 默认 stretch 把同排两张卡（lm-eval、切片评测）也撑到一样高，留下大片空白；参数行也把内容行挤满。

**设计（纸面体系内的一个记忆点）**：参数收成“一行摘要 + 可展开列表”——默认只露前 3 项，摘要用等宽字体显示 `conf=0.001 · iou=0.6 · imgsz=0`；展开后全部参数进入限高（240px）可滚动区域；折叠状态记在内存，刷新不丢。

**实现**
- CSS：`.job-grid { align-items: start }` 让每张卡按自身内容取高，消除同排被动拉高；`.job-params` 折叠头（标题/计数/摘要/展开按钮）+ 体（前 3 项可见，展开后 `max-height:240px; overflow:auto; overscroll-behavior:contain`）；≤3 个参数走 compact 形态（无边框、无折叠头）。
- JS：`jobParamsHTML()` 生成折叠结构（`aria-expanded` / `aria-controls` / `type=button`）；展开/收起按钮与摘要联动（编辑前 3 项时摘要实时更新）；`state.paramsOpen` 保存每张卡的展开状态；隐藏参数仍留在 DOM（`runJob` 的 `[data-param]` 收集不受影响）。
- 交互：按钮 `:focus-visible` 2px 信号色描边；隐藏项 `display:none` 不进 Tab 序列；无动画（符合 reduced-motion 立场）。

**自检（实测）**
- 同排卡片高度恢复内容自身：lm-eval 526px / COCO 573px / 切片 439px（`align-items:start`，不再被拉齐）；
- 折叠默认：train 卡 7 项 → 可见 3 项 + 摘要 + “展开全部 7 项”；展开后 7 项全部可见、限高 240px 可滚动；按钮 `aria-expanded` 切换、文字“收起/展开全部 N 项”；
- 改参数后摘要实时更新（conf 0.001→0.05 显示 `conf=0.05 · iou=0.6 · imgsz=0`）；
- 键盘：Tab 到按钮时出现 2px 信号色 outline（实测 computed outline 为 `solid 2px rgb(178,58,28)`）；
- 57 组合（19 页 × 1280/768/375）审计：0 对比度违规、0 横向溢出、0 JS 错误。

## 追加（作业卡对齐重构：参数栏/配置栏占位 + 结论弹窗 + 编辑入抽屉，2026-11-22）

**问题**：第一版把参数收进折叠栏后，卡片仍不等高——配置项（输入版本）与「本轮结论」块只在部分卡片存在，导致同排卡片高度参差、留白。

**方案（按要求逐条落地）**
1. **统一两栏**：每张卡固定渲染「参数」与「配置」两栏；有则折叠成一行摘要（首 3 项值 + 展开按钮），无则同高占位（“无运行参数，直接运行”/“无输入配置（使用默认/上游版本）”）。
2. **结论进弹窗**：卡片下方动作区与「查看代码」并列「本轮结论」按钮；弹窗展示 verdict、双语结论、KPI、输入版本与 AI 解读状态，并提供「查看完整报告 →」「导出 HTML」；无运行/无结论时按钮禁用占位。
3. **编辑入抽屉**：卡片只保留「查看代码」；编辑按钮移到代码抽屉底部（只读态显示「编辑」，点击切换编辑态，保存/恢复备份逻辑不变）。
4. **等高对齐**：标题/描述两行截断加最小高度、meta 单行、两栏各一行、动作两行、last-run 单行，`grid align-items:start`。

**自检（实测）**
- 训练站三张卡高度 390/386/388px；评测与仿真站 11 张卡 386–390px（4px 内），参数/配置栏均在位（空栏目显示占位摘要）。
- 参数展开：train 卡 7 项全部可见、按钮变「收起」；配置展开后改 dataset → 摘要实时变 `dataset=v7 · weights=latest · lakehouse=不使用`。
- 结论弹窗：标题「本轮结论」+ verdict 徽章 + 双语 headline + KPI + 「查看完整报告 →」「导出 HTML」，Esc/关闭可退；
- 代码抽屉：只读态底部出现「编辑」，点击后出现「保存/恢复备份」，语法检查与备份逻辑复用；
- 57 组合（19 页 × 1280/768/375）审计 0 对比度违规、0 横向溢出、0 JS 错误；键盘焦点可见（outline 2px 信号色）。


## 追加（第三轮施工：可信性 + CI 方法，2026-11-22 晚）

依据：第二轮评审 + 合并后的四档顺序（可信性 → 方法 → 闭环 → 穿插）。本节为第一、二档。

### 第一档 · 可信性
- **运行绑定代码版本**：每次运行写 `run.code`（commit、未提交文件、`data/runs/<runId>.patch`、脚本 sha、jobs.js sha、服务启动 commit、`serverStale`）；日志首行 `[web] 代码：…`、资产 note `代码=xxxxxxx(*)`、报告证据区展示；服务过期/有未提交改动时结论自动加提醒。
- **作业目录规约（启动校验，不合规拒绝启动）**：①命令里的 `${IN_X}` 与 inputs 双向一致；②同角色（`role`）最多一个必选输入，可选输入运行时互斥、生效者取代必选输入并按上游真实版本记账（替代逐个打 `supersedes` 补丁，一次覆盖 lakehouse/ext/extrand）；③不同作业的 produces 不得相同或互为前缀。实测 61 作业 0 违规。
- **输出隔离**：`eval.coco-map → eval/coco/`、`eval.slices → eval/slices/`、`eval.regression → eval/gate/`、`loop.* → loop/{ledger,requirement,rounds}/`；演示/仿真作业只声明自己写的文件，快照不再互相夹带。
- **血缘**：输入记录 `upstream`（产出运行的生效输入，2 级）；运行前写 `data/runs/<runId>.lineage.json`（6 级）并经 `SDC_LINEAGE` 传给脚本。
- **切片/门禁/回流不再读实时目录**：`eval.slices` 以 coco-map 版本为输入，从该快照读数据集与预测缓存并校验 meta_key；`eval.regression` 以 metrics/slices/req 版本为输入，用 `source_metrics_sha1` 校验两者出自同一次评测（不一致 exit 2）；目标切片默认取需求单。
- **门禁语义**：不通过 = 退出码 3 → 运行成功、结果入账、结论 verdict=fail；界面显示「完成 · 门禁判定不通过」，与运行失败区分。
- **扩展集结论**：读 `coco_dataset_ext/rand` 的 build_report，headline 写清基准版本、追加张数与来源池。
- **轮次看板**：以门禁版本为终点，经权重旁 train_report.json 找到训练时真实使用的数据集；以评测指纹为幂等键（重复执行只覆盖）；丢弃旧口径记录。
- **回流**：台账与需求单拆成两个子命令、各写各的目录；台账跨轮累积（新增/复现计数）；仿真坏例不混入 COCO 台账。
- `clean.yolo` 删除未使用的 ext/extrand 输入（规约校验会拦下这类问题）。

### 第二档 · CI 方法与性能
- **旧 bootstrap 的根因**：每轮重建 COCO 时复制了 GT 标注 id；同一张图被抽中两次时 pycocotools 按 id 取标注，两份 GT 都归到后一份——前一份预测全变误检、后一份 GT 翻倍漏检。这就是 Δ=-0.0195 落在 CI [-0.0189,+0.0048] 外的原因。
- **新实现**：COCOeval.evaluate() 一次拿逐图逐类匹配，重抽样只按抽中次数加权重算 PR（与 accumulate 同算法）。离线验证：点估计与参考实现完全一致；无并列分数时任意重抽样与「重复图 COCOeval」完全一致（并列时仅排序约定不同）。默认 1000 轮；百分位区间不含点估计时改用 basic 并标注；输出偏差与 COCOeval 自检。
- **切片口径**：面积切片用 areaRng（只评该面积段目标）、类别组用 catIds；crowd 标注保留为忽略区域；点估计与 CI 同一实现。坏例按同类匹配并统计分类混淆。
- 推理批量化（评测、挖掘）；bootstrap/切片里的 COCOeval 输出静默（日志从 MB 级回到 KB 级）。

### 第三档提前完成的部分
- 需求单接入挖掘（目标切片规则优先）；随机对照从全部候选独立抽样并输出两组切片分布；挖掘/扩展可基于上一轮扩展集（多轮）。

### 更正（与真实数据对齐）
- 「第一轮闭环实测结果」中的「两轮闭环」实为同一次评测被记录两次（rounds.json 两条记录数据完全相同）；「定向比随机好 +0.0074」是两次独立评测相对基线的 Δ 相减，未做配对检验，不能作为显著结论。上述旧 CI 均受 bootstrap 缺陷影响，需按新链路重跑。

### 仍待施工（第三档其余 + 穿插）
湖仓版本化（对象前缀按节点、表带版本列/Iceberg tag）、闭环产物入湖、dbt 作为训练前置；冠军/挑战者 + 发布 + 配对比较；域偏移切片；卡片 kind 标签；README 同步。


## 追加（第三轮施工：第三档闭环 + 穿插项，2026-11-22 晚）

- **湖仓版本化**：`_lake.py` 统一 Spark/Trino 访问；对象前缀按节点与版本隔离（修复 dataset.extend v1 覆盖 dataset.coco v1）；raw 表带 `dataset_node/dataset_version/ingest_run` 并按其分区，同版本先删后写（幂等），旧口径表首次自动重建；每次入湖打 Iceberg tag `ds_<node>_v<N>`；`lakehouse.read` 只读所选版本，未入湖直接失败；入湖支持扩展集。评测指标不再从实时目录摊平入湖。
- **闭环产物入湖**：`lakehouse.loop` → `iceberg.marts.{eval_runs, eval_slices, gate_decisions, badcase_ledger, hard_examples, requirements, rounds}`，按业务键幂等写入，Trino 回查。
- **dbt 前置**：dbt 去掉 demo 表依赖；新增 8 条 singular tests（版本内唯一、表-对象一致、split 占比和=100、test 不泄漏、Δ∈CI×2、门禁可追溯）；`train.yolo-ft` 使用湖仓导出时，服务端检查「该数据入湖之后有通过的 dbt 门禁」，否则 400。
- **冠军/挑战者**：`release.promote`（`requiresPass: ["gate"]`，服务端检查门禁判定=pass 才允许执行）；`eval.coco-map` 新增 `champion` 输入（默认最新发布），结果写 `baseline`，同内容权重拒绝自比；门禁/轮次/marts 记录基线类型。
- **域偏移切片**：`_shift.py`（低光/雾/运动模糊/JPEG，强度 1–5，确定性）；`eval.shift` 产出 `shift:<kind>` 切片；门禁与需求单可纳入 shift 切片（来自另一次评测时忽略并提示）；`mine.hard` 对 shift 目标在退化候选上按不确定性挖掘，难例与对照都带同样退化；`coco_build` 扩展时按 `degrade` 写退化图（GT 复用）。
- **服务端**：同角色输入「显式选择优先于默认 latest」（避免 defaultLatest 的可选输入与显式选择冲突）；前置条件写入日志 `[web] 前置：…`；文本参数允许逗号。
- **卡片性质**：jobs.js `kind`（demo/env/ops/real），卡片 chip + 站点筛选「主线·真实链路」。
- 64 个作业通过启动规约校验；README 增补主线链路。

### 验证计划（重启后）
1. 规约：服务能启动（不合规会直接退出并列出问题）。
2. 湖仓：`dataset.coco v8` 入湖 → `quality.dbt` → `lakehouse.read`；Trino 能按 `dataset_version` 查到 v8；旧 v4 表被重建。
3. 前置：不跑 dbt 时用湖仓导出训练应被 400 拒绝；门禁不通过时 `release.promote` 应被 400 拒绝。
4. 域偏移：`eval.shift`（eval v12）→ 预训练在 low_light/fog 上应明显掉点；门禁纳入 shift 切片。
5. marts：`lakehouse.loop` 后跑 dbt，`assert_ci_contains_point` 等全部通过。

### 验证结果（2026-11-22 22:18–22:37，代码 60db36e）
| # | 项 | 结果 |
|---|---|---|
| 1 | 规约 | 服务启动，64 作业；运行记录 commit 60db36e、干净、serverStale=false |
| 2 | 湖仓版本化 | ingest `4523623b`：v8 写 1500 行，tag `ds_dataset_coco_v8`；Trino 按版本分开（v7 500 / v8 1500，v8 三切分 1080/120/300）；read `da8234f1` 只导出 v8 |
| 3a | dbt 前置 | 未跑 dbt 时用湖仓导出 v2 训练 → 400「入湖运行 4523623b 之后没有通过的 dbt」 |
| 3b | 发布前置 | 门禁 v4（不通过）→ release.promote 显式 v4 与 latest 均 400 |
| 4 | 域偏移 | `aef95cb6`（4 种×300 图，248s）：基线掉点 motion_blur 0.368 > jpeg 0.281 > low_light 0.160 > fog 0.031；挑战者显著更差：fog Δ-0.016 CI[-0.027,-0.006]、jpeg Δ-0.007 CI[-0.016,-0.001] |
| 4b | 门禁 | `8d499f8d` exit 3 → 成功 + 门禁不通过；slices_table 含 4 个 shift 切片 |
| 5 | marts + dbt | 修复后 `82602408` 7 张表全写且回查一致；dbt 37/37 通过（新增 assert_rounds_valid） |

验证中发现并已修复：
- **lakehouse.loop 静默漏表**：旧版本台账/轮次资产是单个文件（v1/ledger.jsonl），脚本再拼一次文件名 → 找不到 → 静默跳过，运行仍显示成功（badcase_ledger、rounds 未写）。同类问题规约化：`_common.normalize_input_dirs()`——`*_dir`/`prev` 指向文件时按所在目录读并打印说明，不存在时警告；已接入 loop_ledger / loop_rounds / release_promote / eval_slices / eval_shift / mine_hard / coco_build；lakehouse_loop 显式给了输入却找不到文件直接 exit 2。（loop.badcase-ledger / loop.rounds / release.promote 的 `--prev` 同样会被静默当成「无历史」。）
- **旧口径轮次入湖**：rounds v2 的 2 条旧记录（无评测指纹、两轮数字完全相同、点估计 -0.0195 落在 CI [-0.0189, 0.0048] 外）被原样写进 marts，dbt 没拦住。新增 `assert_rounds_valid`（必须有 round_key；Δ 与目标切片 Δ ∈ CI），先确认它对旧数据报 2 行失败，再让 lakehouse_loop 与 loop_rounds 同口径丢弃无 key 记录、rounds 全量覆盖；重跑 loop.rounds（v3，1 轮新口径）。
- **血缘字段名**：upstream 里的 `producedBy` 实际填的是「使用方」作业；改为 producedBy=产出该资产的作业、新增 consumedBy（server.js，需重启生效）。
- 遗留数据：marts.eval_runs/gate_decisions 里有一条 22:11 手工运行留下的记录（metrics_sha1 8126c48c，weights v9，eval_run 为空），CI 自洽，暂保留；raw 表里 v7 的 500 行 ingest_run 为空（早于本轮的入湖）。


## 追加（第三轮整体评审 · P0 修复 + 可信度检查，2026-11-22 23:00）

评审全文：会话产物「self-data-close_第三轮整体评审.md」。本次修复：

| # | 问题 | 修法 | 位置 |
|---|---|---|---|
| B1 | dbt 失败后，训练仍能拿更早那次通过的 dbt 放行 | 取入湖之后**最近一次** dbt（不论成败），必须是 pass；dbt 正在跑时拒绝 | server.js checkPreconditions |
| B2 | 只有训练检查湖仓质量门禁 | 凡是输入里用了湖仓导出的作业都检查 | 同上 |
| B3 | 没有训练/测试泄漏检查 | 训练写 `train_ids.json`（train+val 文件清单）；评测按文件名前导数字（= COCO image id，退化副本也映射回原图）求交集，非空直接失败；旧权重退回读训练报告里的数据集或 yolo 标签文件名。实测 dataset v7 + weights v7 → 重叠 22 张，被拒绝 | train_yolo_ft.py、eval_coco_map.py |
| B4 | 主结论只检查最后一跳的代码版本 | 可信度检查沿血缘检查整条链 | server.js trustAudit |
| B6 | 挖掘用的模型可能不是暴露弱点的那个模型 | 需求单记录来源评测/权重/数据集；mine.hard 内容哈希比对，不一致 exit 2；旧需求单打警告 | loop_ledger.py、mine_hard.py |
| B8 | 43 个无规则作业一律判「通过」 | 判为「仅执行」（done），不进通过统计、不调 LLM；旧的通用结论读取时自动重建 | conclusions.js、server.js |
| B11 | 权重不存在时静默只评基线 | 直接失败 | eval_coco_map.py |

**可信度检查（每次打开报告重新核对）**：① 输入版本绑定 ② 代码可追溯（整条链） ③ 数据质量门禁（消费数据集的链路必须经入湖 + dbt） ④ 训练/测试泄漏 ⑤ 方法与数据真实性（链路含演示卡 → 不可作结论；挖掘用真值 → 警告） ⑥ 结论规则。
等级：可信 / 部分可信 / 不可作结论 / 无数据结论。报告页、运行列表、结论弹窗、导出 HTML 都显示；DeepSeek 解读拿到可信度，被要求不得写出更高的可信度表述。
离线按真实运行记录试算（COCO 项目）：可信 1（dbt）、部分可信 79、不可作结论 16、无数据结论 15。主结论「微调显著更差」= 部分可信（上游 2 次运行无代码版本、数据未过湖仓门禁、评测早于泄漏检查）。

其他：
- 卡片性质：`quality.inputs` 改为 demo（脚本自述生成演示语料），下游 LLM 卡因此判「不可作结论」；`dataset.inspect` 轨道改为 llm。
- SQL 工作台默认只读（SELECT/WITH/SHOW/DESCRIBE/EXPLAIN，一次一条）；需要写入时以 `SDC_SQL_WRITE=1` 启动。
- 湖仓清理：删除 `raw.t`（2 行测试表）、`staging.eval_metrics`（17 行 KITTI 模拟指标，旧「摊平评测」残留）。`warehouse.demo` 是演示卡 storage.seed 的产物，保留。
- 孤儿记录：`scripts/prune_orphans.py`（停服务后执行，先备份）——清掉已删除作业 clean.yolo-real 的 2 次运行、2 个资产版本。

未在本次处理：B5（旧需求单 / 挖掘 / 扩展集需按新链路重跑）、B7（运行历史截断 300 条）、B9（湖仓导出部分文件读本地）、B10（切片卡用 Δ<0 判 warn）、DS 代理缺 CSRF 防护、卡片收纳。


## 追加（参数审计 + 链路导航，2026-11-22 23:30）

**更正**：上一节「学习率 0.01 太高」是错的。所有训练日志都显示 `optimizer=auto ... ignoring lr0`，实际用的是 AdamW、学习率 0.000119。卡片上的 lr0 从未生效。

参数修复：
- 训练：新增 optimizer（auto/SGD/AdamW）、warmup、seed；训练报告记录 optimizer_effective / lr0_effective。
- 服务端：非法参数返回 400，不再静默丢弃；未传参数注入卡片默认值（默认值只有一个来源）；run.params 记录全部实际生效参数，run.paramsDefaulted 标出用了默认值的项；source env.sh 之后再 export 一次参数，防止同名环境变量覆盖。
- 页面：小数参数 step=any；新增 choice 类型（下拉选择）。
- 新增参数：coco-map 的 seed；slices 的 minngt（→ --min-n-gt）；mine.hard 的 seed；requirement 的 margin / marginother（数值化写入 acceptance，门禁核对一致性，写 threshold_vs_requirement）。
- 默认值对齐：建集 LIMIT 改为 1500，预标注 LIMIT 改为 300；扩展建集删掉不生效的 --limit / --val-ratio。
- 规则阈值统一：CROWDED_MIN_GT=15、LOWLIGHT_MAX_V=70 定义在 _common.py，切片、挖掘、需求单共用。
- 启动校验新增：命令变量与参数双向一致；数字参数必须有范围、默认值在范围内；choice 默认值在 options 里；next / needs / inputs 引用的作业必须存在。当前 0 处违规；负向测试 7 类全部拦下。

链路导航：jobs.js 新增 NEXT_OF（19 张主线卡，带原因和 when=pass/fail 条件）；上一步由 needs / inputs 与 NEXT_OF 反推。卡片、报告、日志抽屉都显示上一步 / 下一步，可点击跳转并高亮目标卡片。详见会话产物「self-data-close_参数审计与链路导航.md」。

未改（建议配置化）：挖掘的置信度 / 分辨率 / 不确定区间、训练增强、预标注模型、湖仓连接参数、FineWeb 代理、写死的本机路径。


## 追加（第四轮评审修复，2026-11-23 11:00）

| # | 问题 | 修法 |
|---|---|---|
| P0 | 资产保留每节点只留最近 3 版、不看引用，删掉了被评测引用的权重（第一轮 v10 在第二轮训练时被删） | 保留「最近 SDC_KEEP_VERSIONS（默认 3）个 + 被任何运行当作输入引用过的所有版本」，删除时写日志说明。v10 已从 data/code-backups/keep-train.yolo-ft-v10 恢复 |
| P0+ | 可信度检查不看文件是否还在 | 新增第 7 项「可复现（输入文件仍在）」：链路上任一运行的输入文件被清理 → fail →「不可作结论」。离线实测：旧主结论 8bbd7efd（引用已删的 weights v7）→ 不可作结论 |
| N1 | 挖掘报告只认 4 种固定策略，域偏移挖掘（shift-fog 300 张）显示为 0 | 按 byStrategyAll 动态统计；新增难例/对照平均真值框、重叠数、需求单血缘、策略分布图；重叠时提示「两组实际只差 N 张」 |
| N2 | 运行历史截断到最近 300 条 | 不再截断 |
| N3 | 切片卡按 Δ<0 判「关注」，与门禁口径不一致 | 改为 CI 上界 < 0 才算显著退化（无 CI 时退回点估计） |
| N4 | 湖仓导出的 manifest / 数据卡片 / 建集报告从本地目录拷贝 | 入湖时写到 raw/<node>/v<N>/meta/；导出从湖读取，旧版本退回本地并在报告 metaSource 里标 local-fallback |

未处理：DS 代理 CSRF、预标注模型参数化、定向 vs 随机直接配对、预标注接入建集、marts 看板。

## 附：已删除的作业卡（2026-11-23）

上文提到的 `eval.metrics`、`eval.compare`、`spark.minhash`、`clean.yolo-smoke`、`loop.report` 已从作业目录删除：前两者为模拟预测演示，被 `eval.coco-map` / `eval.slices`（真实 mAP + 配对 bootstrap CI）取代；`spark.minhash` 与 `quality.minhash` 重复；`clean.yolo-smoke` 从未运行；`loop.report` 被流水线总报告（`pipeline.report`）取代。上文的历史记录保持原样，便于追溯。
