"""self-data-close 脚本公共工具：原子写。

写入失败/中断时不留半截文件；os.replace 在同目录内原子完成。
"""
import json
import os
import tempfile

# ── 统一配置：项目根目录 .env（与 server.js 同一份；不覆盖已存在的环境变量）──
def _load_dotenv():
    import os as _os
    f = _os.environ.get("SDC_ENV_FILE") or _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), ".env")
    try:
        lines = open(f, encoding="utf-8").read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.replace("export ", "").strip()
        v = v.strip().strip('"').strip("'")
        _os.environ.setdefault(k, v)


_load_dotenv()


def dataclose_dir():
    """dataclose 环境包目录：DATACLOSE_DIR（.env）→ 同级/上两级的 dataclose 目录。不写死某台机器的路径。"""
    import os as _os
    v = _os.environ.get("DATACLOSE_DIR")
    if v:
        return v
    here = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    for c in (_os.path.join(here, "..", "dataclose"), _os.path.join(here, "..", "..", "dataclose")):
        if _os.path.isfile(_os.path.join(c, "start.sh")):
            return _os.path.abspath(c)
    return _os.path.abspath(_os.path.join(here, "..", "dataclose"))

# 切片 / 挖掘 / 需求单共用的规则阈值（只在这里定义，三处同口径）
CROWDED_MIN_GT = 15   # 每图真值框 ≥ 该值 = 密集
LOWLIGHT_MAX_V = 70   # HSV V 通道均值 < 该值 = 低光


def normalize_input_dirs(args, names=None):
    """平台按资产把输入解析成「目录」或「文件」都有可能（旧版本资产常是单个文件，如 v1/ledger.jsonl）。
    脚本统一按目录读：*_dir 与 prev 参数若指向一个已存在的文件，就改成它所在目录，并打印一行说明。
    给了路径却不存在 → 打印警告（之前这里会静默当作「没有历史」，运行仍显示成功）。"""
    keys = names or [k for k in vars(args) if (k.endswith("_dir") or k == "prev") and not k.startswith("out")]
    for k in keys:
        v = getattr(args, k, None)
        if not v or k == "cache_dir":
            continue
        if os.path.isfile(v):
            d = os.path.dirname(v)
            print(f"输入 --{k.replace('_', '-')} 指向文件 {os.path.basename(v)}，按其所在目录读取：{d}")
            setattr(args, k, d)
        elif not os.path.exists(v):
            print(f"⚠ 输入 --{k.replace('_', '-')} 路径不存在：{v}")
    return args


def write_json_atomic(path, data, indent=2):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_text_atomic(path, text):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_jsonl_atomic(path, rows):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
