"""LeRobot 具身闭环环境检查（只读，不安装任何东西）。用法：python3 scripts/dev/env_check_lerobot.py"""
import importlib.util
import platform
import shutil
import subprocess
import sys

print("系统  :", platform.platform(), platform.machine())
print("Python:", sys.version.split()[0], "@", sys.executable)
print("venv  :", sys.prefix != sys.base_prefix, sys.prefix)

for m in ["torch", "torchvision", "lerobot", "mujoco", "gymnasium", "gym_aloha", "gym_pusht", "av", "huggingface_hub", "datasets"]:
    spec = importlib.util.find_spec(m)
    ver = "—"
    if spec:
        try:
            mod = __import__(m)
            ver = getattr(mod, "__version__", "已安装")
        except Exception as e:  # noqa: BLE001
            ver = f"导入失败: {e}"
    print(f"  {m:16s} {ver}")

try:
    import torch

    print("MPS 可用:", torch.backends.mps.is_available(), "| 已编译 MPS:", torch.backends.mps.is_built())
    if torch.backends.mps.is_available():
        x = torch.ones(256, 256, device="mps")
        print("MPS 计算测试:", float((x @ x).sum()) == 256 * 256 * 256)
except Exception as e:  # noqa: BLE001
    print("torch 检查失败:", e)

try:
    import mujoco

    m = mujoco.MjModel.from_xml_string("<mujoco><worldbody><body><geom size='0.1'/></body></worldbody></mujoco>")
    mujoco.mj_step(m, mujoco.MjData(m))
    print("MuJoCo 物理步进: OK")
except Exception as e:  # noqa: BLE001
    print("MuJoCo 检查:", e)

print("ffmpeg:", shutil.which("ffmpeg") or "未找到")
if shutil.which("ffmpeg"):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    print("  libsvtav1 编码器:", "libsvtav1" in out, "| libx264:", "libx264" in out)

du = shutil.disk_usage(".")
print(f"磁盘剩余: {du.free // 2**30} GB")
try:
    mem = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) // 2**30
    print(f"内存: {mem} GB")
except Exception:
    pass
