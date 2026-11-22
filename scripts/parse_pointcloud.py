#!/usr/bin/env python3
"""解析 nuScenes 点云：激光雷达 .pcd.bin（x/y/z/intensity/ring 五字段）与毫米波 .pcd。
输出统计 JSON + 采样点 Parquet（含来源文件、字段、坐标分布）。
"""
import argparse
import json
import os
import time


def read_bin_5(p):
    """nuScenes LIDAR_TOP：每点 5 个 float32（x, y, z, intensity, ring）。"""
    import numpy as np

    raw = np.fromfile(p, dtype=np.float32)
    if raw.size % 5 != 0:
        return None
    return raw.reshape(-1, 5)


def read_pcd(p):
    """标准 PCD（ascii / binary）：解析 header 后读点。返回 dict 字段数组。"""
    import numpy as np

    with open(p, "rb") as f:
        header = {}
        while True:
            line = f.readline().decode("ascii", "ignore").strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            header[parts[0]] = parts[1:]
            if parts[0] == "DATA":
                break
        fields = header.get("FIELDS", [])
        sizes = [int(x) for x in header.get("SIZE", [])]
        types = header.get("TYPE", [])
        counts = [int(x) for x in header.get("COUNT", ["1"] * len(fields))]
        points = int(header.get("POINTS", ["0"])[0])
        data_mode = header["DATA"][0]
        ncols = sum(counts)
        dtype = []
        for fld, sz, tp in zip(fields, sizes, types):
            if sz == 4:
                dtype.append((fld, "<f4" if tp == "F" else "<i4"))
            elif sz == 2:
                dtype.append((fld, "<i2" if tp == "I" else "<u2"))
            elif sz == 1:
                dtype.append((fld, "<i1" if tp == "I" else "<u1"))
            else:
                dtype.append((fld, "<f8"))
        if data_mode == "binary":
            raw = f.read()
            arr = np.frombuffer(raw, dtype=np.dtype(dtype), count=points)
        else:
            lines = [l.split() for l in f.read().decode("utf-8", "ignore").splitlines() if l.strip()]
            arr = np.array([[float(x) for x in row[: len(dtype)]] for row in lines], dtype=np.float32)
            arr = np.zeros(len(lines), dtype=np.dtype(dtype))
            for i, row in enumerate(lines):
                for j, (fld, _) in enumerate(dtype):
                    arr[fld][i] = float(row[j]) if j < len(row) else 0
        return {"fields": fields, "points": arr, "counts": counts, "ncols": ncols}


def summarize(name, pts):
    import numpy as np

    z = pts[:, 2]
    return {
        "file": name,
        "points": int(pts.shape[0]),
        "fields": ["x", "y", "z", "intensity", "ring"],
        "z_range": [round(float(z.min()), 2), round(float(z.max()), 2)],
        "xy_radius_max": round(float(np.hypot(pts[:, 0], pts[:, 1]).max()), 2),
        "intensity_mean": round(float(pts[:, 3].mean()), 3),
        "ring_range": [int(pts[:, 4].min()), int(pts[:, 4].max())],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lidar", required=True, help="LIDAR_TOP 目录（.pcd.bin）")
    ap.add_argument("--radar", default="", help="RADAR_* 目录（.pcd）")
    ap.add_argument("--limit", type=int, default=4)
    ap.add_argument("--out", required=True, help="汇总 JSON")
    ap.add_argument("--parquet", required=True, help="采样点 Parquet")
    args = ap.parse_args()

    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq

    t0 = time.time()
    lidar_files = sorted(f for f in os.listdir(args.lidar) if f.endswith(".pcd.bin"))[: args.limit]
    summary = {"task": "nuScenes 点云解析（激光 + 毫米波）", "modalities": {}}
    samples = []

    lidar_stats = []
    for name in lidar_files:
        pts = read_bin_5(os.path.join(args.lidar, name))
        if pts is None:
            continue
        st = summarize(name, pts)
        lidar_stats.append(st)
        take = min(1500, pts.shape[0])
        idx = np.linspace(0, pts.shape[0] - 1, take).astype(int)
        for i in idx:
            samples.append(
                {"file": name, "modality": "lidar", "x": float(pts[i, 0]), "y": float(pts[i, 1]),
                 "z": float(pts[i, 2]), "intensity": float(pts[i, 3]), "ring": int(pts[i, 4])}
            )
    summary["modalities"]["lidar"] = {
        "files": len(lidar_stats),
        "total_points": sum(s["points"] for s in lidar_stats),
        "per_file": lidar_stats[:3],
    }

    if args.radar and os.path.isdir(args.radar):
        radar_files = sorted(f for f in os.listdir(args.radar) if f.endswith(".pcd"))[: args.limit]
        radar_stats = []
        for name in radar_files:
            d = read_pcd(os.path.join(args.radar, name))
            arr = d["points"]
            z = arr["z"].astype("float32") if "z" in arr.dtype.names else np.zeros(len(arr), dtype="float32")
            radar_stats.append(
                {
                    "file": name,
                    "points": len(arr),
                    "fields": d["fields"],
                    "z_range": [round(float(z.min()), 2), round(float(z.max()), 2)],
                }
            )
            for i in range(min(500, len(arr))):
                samples.append(
                    {"file": name, "modality": "radar", "x": float(arr["x"][i]), "y": float(arr["y"][i]),
                     "z": float(z[i]), "intensity": float(arr["rcs"][i]) if "rcs" in arr.dtype.names else 0.0, "ring": -1}
                )
        summary["modalities"]["radar"] = {"files": len(radar_stats), "per_file": radar_stats[:3]}

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if samples:
        table = pa.Table.from_pylist(samples)
        pq.write_table(table, args.parquet)

    print(f"激光点云：{summary['modalities'].get('lidar', {}).get('files', 0)} 个文件，"
          f"{summary['modalities'].get('lidar', {}).get('total_points', 0)} 个点")
    for st in summary["modalities"].get("lidar", {}).get("per_file", []):
        print(f"  {st['points']} 点 · z∈{st['z_range']} · 半径≤{st['xy_radius_max']}m · ring {st['ring_range']}")
    if "radar" in summary["modalities"]:
        r = summary["modalities"]["radar"]
        print(f"毫米波雷达：{r['files']} 个文件；字段：{r['per_file'][0]['fields'] if r['per_file'] else '—'}")
    print(f"采样点写入 {args.parquet}（{len(samples)} 点）与统计 {args.out}")


if __name__ == "__main__":
    main()
