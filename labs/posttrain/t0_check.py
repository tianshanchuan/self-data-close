"""第 0 步：后训练练习的环境自检。运行：python labs/posttrain/t0_check.py"""
import shutil
import sys

import t_env as E


def ok(flag, msg):
    print(("✓ " if flag else "✗ ") + msg)


for mod in ["datasets", "huggingface_hub", "datasketch", "transformers", "peft", "accelerate", "sentence_transformers", "sklearn", "torch", "pandas", "pyarrow", "matplotlib"]:
    try:
        __import__(mod)  # 按名字导入，失败会抛异常
        ok(True, f"python 包 {mod}")
    except Exception as e:  # noqa: BLE001
        ok(False, f"python 包 {mod}：{e}")
print(f"当前 Python：{sys.executable}（应在 .venv-nu 里）")
try:
    import torch

    ok(torch.backends.mps.is_available(), "MPS 可用（第 4、7 步用 Mac GPU）")
except ImportError:
    ok(False, "torch 未安装")
ok(shutil.which("docker") is not None, "docker（入湖用）")
ok(shutil.which("dbt") is not None, "dbt（pip install dbt-trino）")
try:
    E.trino("SELECT 1")
    ok(True, "Trino 可连接")
except Exception as e:  # noqa: BLE001
    ok(False, f"Trino：{e}（只影响入湖分析，不影响主流程）")
try:
    from huggingface_hub import HfApi

    for m in (E.BASE_MODEL, E.RM_SELECT, E.RM_EVAL, E.EMB_MODEL):
        HfApi().model_info(m)  # 查一次模型信息，测试网络和模型名
    ok(True, f"能访问 Hugging Face，4 个模型都存在（代理：{E.PROXY or '直连'}）")
except Exception as e:  # noqa: BLE001
    ok(False, f"访问 Hugging Face 失败：{e}（设置 HTTPS_PROXY，或 export HF_ENDPOINT=https://hf-mirror.com）")
