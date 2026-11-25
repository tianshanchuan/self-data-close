"""第 0 步：环境与数据自检。逐项打印 ✓ / ✗，有 ✗ 先修好再往下做。

运行：python labs/surround/s0_check.py
"""
import os
import shutil
import subprocess

import lab_env as E


def ok(flag, msg):
    print(("✓ " if flag else "✗ ") + msg)
    return flag


# 1) nuScenes 数据
ok(os.path.isdir(E.NU_META), f"nuScenes 元数据目录 {E.NU_META}")
for t in ["scene", "sample", "sample_data", "calibrated_sensor", "sensor", "ego_pose", "sample_annotation", "instance", "category", "log"]:
    ok(os.path.isfile(os.path.join(E.NU_META, t + ".json")), f"  {t}.json")
for d in ["samples", "sweeps"]:
    p = os.path.join(E.NU_ROOT, d)
    ok(os.path.isdir(p), f"{p}  {sorted(os.listdir(p)) if os.path.isdir(p) else ''}")
if os.path.isfile(os.path.join(E.NU_META, "scene.json")):
    print(f"  规模：场景 {len(E.table('scene'))} · 关键帧 {len(E.table('sample'))} · "
          f"传感器文件 {len(E.table('sample_data'))} · 3D 标注框 {len(E.table('sample_annotation'))}")

# 2) Python 包（在 .venv-nu 里运行本脚本）
for mod in ["numpy", "scipy", "pandas", "pyarrow", "PIL", "matplotlib", "trino", "nuscenes", "rerun",
            "open3d", "av", "faiss", "open_clip", "torch", "mlflow", "pyspark"]:
    try:
        __import__(mod)
        ok(True, f"python 包 {mod}")
    except Exception as e:  # noqa: BLE001
        ok(False, f"python 包 {mod}：{e}")

# 3) 命令行工具
ok(shutil.which("ffmpeg") is not None, "ffmpeg（阶段 1 视频练习）")
ok(shutil.which("java") is not None, "java（阶段 5 本地 PySpark 需要 JDK 17）")
ok(shutil.which("docker") is not None, "docker")

# 4) 湖仓服务
r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", E.SPARK_CT], capture_output=True, text=True)
ok(r.stdout.strip() == "true", f"容器 {E.SPARK_CT} 在运行（没起来：dataclose 目录运行 ./start.sh）")
ok(os.path.isdir(os.path.dirname(E.EXCHANGE_HOST)), f"交换目录上级存在：{os.path.dirname(E.EXCHANGE_HOST)}")
try:
    E.trino("SELECT 1")
    ok(True, f"Trino {E.TRINO_HOST}:{E.TRINO_PORT} 可连接")
except Exception as e:  # noqa: BLE001
    ok(False, f"Trino：{e}")
try:
    E.s3().get_file_info(E.BUCKET)
    ok(True, f"MinIO {E.MINIO_ENDPOINT} 可连接")
except Exception as e:  # noqa: BLE001
    ok(False, f"MinIO：{e}")
