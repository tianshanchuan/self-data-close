"""第 0 步：预训练练习的环境自检。运行：python labs/pretrain/p0_check.py"""
import shutil  # shutil.which 用来查命令行工具是否已安装

import p_env as E


def ok(flag, msg):
    print(("✓ " if flag else "✗ ") + msg)  # 条件表达式：A if 条件 else B


for mod in ["datasets", "huggingface_hub", "datasketch", "xxhash", "transformers", "tiktoken", "fasttext", "nltk", "torch", "pandas", "pyarrow"]:
    try:
        __import__(mod)  # 按字符串名字导入模块，导入失败会抛异常
        ok(True, f"python 包 {mod}")
    except Exception as e:  # noqa: BLE001 —— 捕获任何异常，只为把失败原因打印出来
        ok(False, f"python 包 {mod}：{e}")
import sys

print(f"当前 Python：{sys.executable}（应在 .venv-nu 里）")  # sys.executable 是正在运行本脚本的 Python 解释器路径
try:
    import torch

    ok(torch.backends.mps.is_available(), "MPS 可用（第 4、7 步用 Mac GPU）")  # MPS 是 PyTorch 对 Mac GPU 的支持
except ImportError:
    ok(False, "torch 未安装：pip install torch")
ok(shutil.which("docker") is not None, "docker（入湖用）")  # which 找不到命令时返回 None
ok(shutil.which("dbt") is not None, "dbt（数据质量断言用，pip install dbt-trino）")
try:
    E.trino("SELECT 1")  # 能执行最简单的查询就说明 Trino 连得上
    ok(True, "Trino 可连接")
except Exception as e:  # noqa: BLE001
    ok(False, f"Trino：{e}（只影响入湖分析，不影响主流程）")
try:
    from huggingface_hub import HfApi

    HfApi().dataset_info("HuggingFaceFW/fineweb")  # 查一次数据集信息，测试网络能否访问 Hugging Face
    ok(True, f"能访问 Hugging Face（代理：{E.PROXY or '直连'}）")  # x or y：x 为空时取 y
except Exception as e:  # noqa: BLE001
    ok(False, f"访问 Hugging Face 失败：{e}（在 .env 设置 HTTPS_PROXY，或 export HF_ENDPOINT=https://hf-mirror.com）")
