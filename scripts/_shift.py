#!/usr/bin/env python3
"""域偏移（domain shift）合成退化：对应自动驾驶的夜间、雾、运动模糊、压缩伪影。

设计要点：
- 只做像素级退化，不改几何 → COCO 标注原样可用（评测与补数都不需要重新标注）；
- 完全确定性：噪声种子由「文件名 + 退化类型 + 强度」哈希决定，重跑结果逐像素一致；
- 强度 1–5（参考 ImageNet-C/COCO-C 的分级思路），默认 3。
"""
import hashlib
import io

import numpy as np

KINDS = ("low_light", "fog", "motion_blur", "jpeg")
LABELS = {
    "low_light": "低光照（夜间）",
    "fog": "雾",
    "motion_blur": "运动模糊",
    "jpeg": "压缩伪影",
}


def _seed(name, kind, severity):
    return int(hashlib.sha1(f"{name}|{kind}|{severity}".encode()).hexdigest()[:8], 16)


def degrade(img, kind, severity=3, name=""):
    """img: PIL.Image（RGB）→ 退化后的 PIL.Image。"""
    from PIL import Image

    s = int(min(5, max(1, severity))) - 1
    a = np.asarray(img.convert("RGB"), dtype=np.float32)
    rng = np.random.default_rng(_seed(name, kind, severity))
    if kind == "low_light":
        factor = [0.55, 0.42, 0.32, 0.24, 0.17][s]
        gamma = [1.2, 1.3, 1.45, 1.6, 1.8][s]
        sigma = [3, 5, 7, 9, 12][s]
        out = ((a / 255.0) ** gamma) * factor * 255.0 + rng.normal(0, sigma, a.shape)
    elif kind == "fog":
        alpha = [0.25, 0.35, 0.45, 0.55, 0.65][s]
        h, w = a.shape[:2]
        # 由上至下变浓的雾（远处更白），模拟大气散射
        grad = np.linspace(1.0, 0.6, h, dtype=np.float32)[:, None, None]
        out = a * (1 - alpha * grad) + 215.0 * alpha * grad
    elif kind == "motion_blur":
        k = [5, 9, 13, 17, 23][s]
        pad = k // 2
        p = np.pad(a, ((0, 0), (pad, pad), (0, 0)), mode="edge")
        c = np.cumsum(p, axis=1, dtype=np.float64)
        c = np.concatenate([np.zeros((p.shape[0], 1, 3)), c], axis=1)
        out = (c[:, k:, :] - c[:, :-k, :]) / k
        out = out[:, : a.shape[1], :]
    elif kind == "jpeg":
        q = [30, 20, 12, 8, 5][s]
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=q)
        buf.seek(0)
        return Image.open(buf).convert("RGB")
    else:
        raise ValueError(f"未知退化类型：{kind}（可选 {', '.join(KINDS)}）")
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def degraded_name(file_name, kind, severity):
    stem = file_name.rsplit(".", 1)[0]
    return f"{stem}__{kind}s{int(severity)}.jpg"


def write_degraded(src_path, dst_path, kind, severity, name=""):
    from PIL import Image

    with Image.open(src_path) as im:
        degrade(im, kind, severity, name or src_path).save(dst_path, format="JPEG", quality=92)
