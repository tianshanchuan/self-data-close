# 项目 B · COCO 检测数据闭环

> 平台内对应页面：`http://127.0.0.1:8400/#/labs`
> 耗时约 6–10 小时（2–3 天）；磁盘约 2GB（COCO 1.2GB + 产物）；不需要 GPU。

## 1. 目标与交付物

从 COCO val2017 构建一份去重后的检测数据集，走通标注质检、指标计算与对照实验，产出**可复现的检测训练集 + data card + 质检报告**。

**交付物**：COCO 格式 train/test（images + annotations）+ 清单 Parquet + 数据集卡片 + 标注一致性报告 + 指标/对照结论。

## 2. 数据与许可证

- 数据源：[COCO val2017](https://cocodataset.org/#download)（5000 张，1GB）+ 标注（241MB）。
- 标注 CC BY 4.0；图像版权归原 Flickr 作者，仅用于学习与内部分析。
- 作业幂等：`data.coco` 会检测已下载文件并跳过。

## 3. 步骤

### 步骤 1 · 创建项目
「项目与数据」新建「COCO 检测闭环」并切换为当前项目。

### 步骤 2 · COCO 数据下载
采集站 → 「COCO 检测数据下载」（首次约 1.2GB，走代理可能较慢）。
输出：`coco_inventory.json`（图像 5000 / 标注 36781 / 80 类）。
检查点：盘点数字与 COCO 官方一致。

### 步骤 3 · 检测建集
建集站 → 「COCO 检测建集」。
输出（`data/artifacts/coco_dataset/`）：`images/`、`annotations/instances_train.json`、`instances_test.json`、`manifest.parquet`、`DATASET_CARD.md`。
检查点：卡片里的去重张数、train/test 图像数与框数；切分 seed 固定。

### 步骤 4 · 预览与查询
「项目与数据」→ 打开 `coco_dataset` 资产：
- 图片画廊看样本质量；
- 标注 JSON 看框结构；
- SQL 终端查 manifest：
```sql
SELECT split, count(*) AS images, sum(n_boxes) AS boxes
FROM read_parquet('data/projects/<项目ID>/artifacts/coco_dataset/manifest.parquet')
GROUP BY split;
```
检查点：train/test 的图像数与框数能对上卡片。

### 步骤 5 · 预标注（YOLO 冒烟）
清洗站 → 「YOLO 预标注」；对 COCO 图像用终端：
```bash
cd "<repo>"
python3 projects/pyspark-special/yolo_prelabel.py \
  --images data/projects/<项目ID>/artifacts/coco_dataset/images \
  --out data/projects/<项目ID>/artifacts/coco_prelabels.jsonl --smoke
```
检查点：每张图有候选框；去掉 `--smoke` 并指定 `--model yolov8n.pt` 可跑真实模型（首次会下载权重）。

### 步骤 6 · 标注一致性质检
清洗站 → 「标注一致性（Kappa）」。
输出：`kappa.json`（逐类 agreement / kappa）+ 质检与仲裁流程。
检查点：能说出 kappa 低于 0.6 的类别该怎么返工。

### 步骤 7 · 指标计算方法论
评测工作台 → 「手算 mAP / IoU」。
输出：`eval/metrics.json` + `METRICS_REPORT.md`（mAP@0.5、mAP@0.5:0.95、mean IoU、逐类 AP）。
用途：先把 IoU / AP 的计算过程吃透，后面真实 mAP 才有解释力。

### 步骤 8 · YOLOv8n 微调（MPS）
训练站 → 「YOLOv8n 检测微调（MPS）」。
输出：`yolo_out/`（YOLO 格式数据、`run/weights/best.pt`、`train_report.json`）。
说明：COCO 建集产物自动转 YOLO 格式；MPS 失败自动回退 CPU；首次会下载 yolov8n.pt（约 6MB）。

### 步骤 9 · COCO 真实 mAP 对比
评测工作台 → 「COCO 真实 mAP 评测」。
输出：`eval/coco_metrics.json`：mAP@0.5、mAP@0.5:0.95、预测框数，以及微调 vs 预训练的 ΔmAP。
检查点：COCO 卡显示两个指标 + Δ；这就是「数据改动让模型变强」的硬证据。

### 步骤 10 · 对照实验 + 污染扫描
评测工作台 → 「对照实验 + 置信区间」「评测集污染扫描」。
检查点：Δ 与 95% CI 能解释；污染率有数。

### 步骤 11 · 仿真对照（可选）
评测站 → 「MetaDrive 驾驶仿真闭环」：看「评测 → 仿真 → 回流」的衔接。

## 4. 验收标准

- [ ] `coco_dataset` 资产含 images / annotations / manifest / 卡片
- [ ] SQL 能按 split 统计图像与框数
- [ ] 预标注 JSONL 每图有框
- [ ] kappa 报告逐类可读
- [ ] 指标、对照、污染、门禁四张卡都有数字

## 5. 面试讲法

「COCO val2017 子集做感知哈希去重，按固定 seed 切 train/test，产出 COCO 标注 + 清单 Parquet + data card；双人标注算 Cohen's kappa 0.69，低于 0.6 的类别回标注规范；用 mAP@0.5/0.95 与置信区间验证清洗效果。」

## 6. 常见问题

- **下载慢**：作业幂等，中断后重跑；确认代理设置。
- **去重把相似图都删了**：dHash 阈值在 `coco_build.py` 里（汉明距离 ≤5），可按需调整。
- **真实 COCO mAP**：需要把 `eval_metrics.py` 的标注来源换成 COCO，或直接用 pycocotools；这是下一个扩展作业。

## 7. 扩展

- 用 pycocotools 在真实 GT 上算 mAP（替换模拟预测）；
- 把 YOLO 真实预测接入指标作业，形成「预标注 → 评测」闭环；
- 把 nuScenes 的 2D 投影标注接进同一套建集流程。
