#!/usr/bin/env python3
"""评测与仿真环境检查：MetaDrive、评测脚本、问题集是否就绪。"""
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUTS = os.path.join(PROJ, "data", "inputs")
DATACLOSE = __import__("_common").dataclose_dir()
rows = []


def check(name, ok, detail=""):
    rows.append((name, ok, detail))


def can_import(mod):
    try:
        importlib.import_module(mod)
        return True
    except Exception:  # noqa: BLE001
        return False


check("MetaDrive 仿真库", can_import("metadrive"), "pip install metadrive-simulator 后可运行场景")
check("评测脚本", os.path.isfile(os.path.join(DATACLOSE, "projects/stage3-eval-sim/eval_small_model.py")), "stage3 评测入口")
check("评测问题集", os.path.isfile(os.path.join(INPUTS, "questions.jsonl")), "先运行「生成演示语料」")
check("训练集产物", os.path.isdir(os.path.join(PROJ, "data/artifacts/dataset")), "先运行「构建训练集」")

print("评测与仿真环境检查")
for name, ok, detail in rows:
    mark = "✓" if ok else "✗"
    print(f"  {mark} {name}" + (f" —— {detail}" if detail and not ok else ""))

missing = [r for r in rows if not r[1]]
if missing:
    print()
    print(f"结论：{len(missing)} 项未就绪（仿真缺失不阻断评测闭环，仅影响仿真验证）。")
    sys.exit(0)
print("结论：全部就绪，可以进入仿真验证与评测闭环。")
