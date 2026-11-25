#!/usr/bin/env python3
"""初始化项目说明文档（通过 PATCH 接口写入，不直接改 data/projects.json）"""
import json
import sys
import urllib.request
import urllib.parse

BASE_URL = "http://127.0.0.1:8400"

def patch_project(project_id, data):
    """通过 PATCH 接口更新项目说明"""
    url = f"{BASE_URL}/api/projects/{project_id}"
    headers = {"Content-Type": "application/json"}
    
    try:
        req = urllib.request.Request(url, data=json.dumps(data).encode('utf-8'), 
                                     headers=headers, method='PATCH')
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.load(resp)
            return result.get("ok", False), result.get("error")
    except urllib.request.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode()[:200]}"
    except Exception as e:
        return False, str(e)

def get_projects():
    """获取当前项目列表"""
    url = f"{BASE_URL}/api/projects"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            result = json.load(resp)
            return result.get("projects", []) if result.get("ok") else []
    except Exception:
        return []

def main():
    print("正在获取项目列表...")
    projects = get_projects()
    if not projects:
        print("❌ 无法获取项目列表，请确保控制台正在运行")
        sys.exit(1)
    
    print(f"找到 {len(projects)} 个项目:")
    for p in projects:
        print(f"  · {p['name']} ({p['id']})")
    
    # COCO 检测闭环
    coco_proj = next((p for p in projects if "COCO" in p.get("name", "") or "检测" in p.get("name", "")), None)
    if coco_proj:
        print(f"\n正在更新「{coco_proj['name']}」项目说明...")
        coco_data = {
            "background": "虚构公司星行智驾，200 辆测试车每天回传约 3TB 路采数据，用 COCO val2017 模拟车端回传。",
            "goal": "小目标(<32²)与夜间场景检出率各 +5pt，整体 mAP 不回退，用定向补数 vs 随机对照证明定向有效。",
            "features": "预标注/质检/人工标注、入湖+dbt 门禁、YOLOv8n 微调、COCO mAP+切片+域偏移评测、难例挖掘、定向/随机扩展、带 CI 的发布门禁、冠军晋升、回流台账、DolphinScheduler 编排。"
        }
        ok, err = patch_project(coco_proj["id"], coco_data)
        if ok:
            print(f"✅ {coco_proj['name']} 项目说明已更新")
        else:
            print(f"❌ {coco_proj['name']} 更新失败: {err}")
    else:
        print("⚠ 未找到 COCO 检测闭环项目")
    
    # 环视数据闭环
    surround_proj = next((p for p in projects if "环视" in p.get("name", "")), None)
    if surround_proj:
        print(f"\n正在更新「{surround_proj['name']}」项目说明...")
        surround_data = {
            "background": "基于 nuScenes mini 真实路采（6 路相机+激光雷达+毫米波雷达），面向自动驾驶多传感器感知，并为端到端规划打基础。",
            "goal": "建成多传感器 3D 感知数据飞轮：多传感器同步与质量门禁、场景切片标签、3D 框投影 2D 训练集、NDS/3D mAP 评测、时序/跨相机一致性难例挖掘、对照与门禁，最后抽取自车轨迹做开环规划基线。",
            "features": "目前已有 nuScenes 下载、CAM_FRONT 归一化分区 Parquet、感知哈希去重、点云统计（其余待建）。"
        }
        ok, err = patch_project(surround_proj["id"], surround_data)
        if ok:
            print(f"✅ {surround_proj['name']} 项目说明已更新")
        else:
            print(f"❌ {surround_proj['name']} 更新失败: {err}")
    else:
        print("⚠ 未找到环视数据闭环项目")
    
    print("\n完成！")

if __name__ == "__main__":
    main()