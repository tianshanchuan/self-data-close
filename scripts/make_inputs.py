#!/usr/bin/env python3
"""生成演示语料：corpus.jsonl（含重复与空样本）与 questions.jsonl（评测问题集）。"""
import argparse
import json
import os

TOPICS = [
    "环视相机图像如何做时间同步", "点云与相机外参标定的检查项", "长尾场景的采集触发条件",
    "多模态样本的存储格式选择", "训练集切分要避免的样本泄漏", "标注一致性抽检比例怎么定",
    "评测指标与业务场景的映射", "数据回流时的去重策略", "传感器故障样本的处理流程",
    "标注任务的分发与回收", "图像抽帧间隔对标注成本的影响", "点云体素化对训练速度的影响",
    "数据版本与模型版本的绑定", "场景切片到评测集的构建", "语料清洗中的重复检测",
    "长视频片段的采样策略", "标注平台与训练管线的对接", "数据缺口的量化表达",
    "仿真场景与真实数据的比例", "回流样本的置信度筛选",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    rows = []
    for i in range(120):
        t = TOPICS[i % len(TOPICS)]
        rows.append({"id": f"doc-{i:03d}", "text": f"{t}。样本编号 {i}，用于演示去重与清洗流程。"})
    # 注入近重复
    for i in range(8):
        rows.append({"id": f"dup-{i:02d}", "text": f"环视相机图像如何做时间同步。样本编号 {i}，用于演示去重与清洗流程。"})
    # 注入空样本
    for i in range(4):
        rows.append({"id": f"empty-{i:02d}", "text": "  "})

    corpus = os.path.join(args.out, "corpus.jsonl")
    with open(corpus, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    questions = [
        {"prompt": "数据闭环里，采集环节最容易被忽略的质量问题是什么？"},
        {"prompt": "为什么去重必须发生在标注之前？"},
        {"prompt": "训练集卡片应该记录哪些信息？"},
        {"prompt": "离线评测通过，仿真却失败的常见原因有哪些？"},
        {"prompt": "数据回流时如何决定哪些样本值得重新采集？"},
        {"prompt": "多相机时间同步对标注质量的影响有多大？"},
    ]
    qpath = os.path.join(args.out, "questions.jsonl")
    with open(qpath, "w", encoding="utf-8") as f:
        for q in questions:
            f.write(json.dumps(q, ensure_ascii=False) + "\n")

    print(f"写入 {corpus}：{len(rows)} 行（含 {8} 条近重复、{4} 条空样本）")
    print(f"写入 {qpath}：{len(questions)} 条问题")


if __name__ == "__main__":
    main()
