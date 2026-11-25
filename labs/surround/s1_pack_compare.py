"""阶段 1.4：小文件 vs 打包分片，在 MinIO 上比较上传和读取耗时。

- 散文件：每张图一个对象
- WebDataset 分片：多张图打进一个 tar（每个样本 = key.jpg + key.json），每片约 --shard-mb MB
读取时散文件要逐个 GET，分片只需要顺序读几个大对象。

运行：python labs/surround/s1_pack_compare.py --limit 600
清理：python labs/surround/s1_pack_compare.py --cleanup
"""
import argparse
import io
import json
import os
import tarfile
import time

import pyarrow.fs as afs

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--limit", type=int, default=600, help="参与比较的相机图片数")
ap.add_argument("--shard-mb", type=int, default=200)
ap.add_argument("--cleanup", action="store_true")
args = ap.parse_args()
fs = E.s3()
LOOSE, PACK = f"{E.BUCKET}/lab/loose", f"{E.BUCKET}/lab/shards"
if args.cleanup:
    for d in (LOOSE, PACK):
        fs.delete_dir_contents(d, missing_dir_ok=True)
    raise SystemExit("已清理 lab/loose 与 lab/shards")

df = E.sample_data_flat()
imgs = df[(df.modality == "camera") & df.is_key_frame].head(args.limit)
files = [(r.token, os.path.join(E.NU_ROOT, r.filename), {"scene": r.scene, "channel": r.channel, "ts": int(r.timestamp)}) for r in imgs.itertuples()]
total = sum(os.path.getsize(p) for _, p, _ in files)
print(f"{len(files)} 张图，合计 {total/1e6:.0f} MB")

# 散文件上传
t = time.time()
for key, p, _ in files:
    with fs.open_output_stream(f"{LOOSE}/{key}.jpg") as out:
        out.write(open(p, "rb").read())
up_loose = time.time() - t

# 打包成 tar 分片并上传
t = time.time()
shards, buf, tar, size, n = [], None, None, 0, 0


def flush():
    global buf, tar, size, n
    if tar is None:
        return
    tar.close()
    name = f"{PACK}/shard-{len(shards):04d}.tar"
    with fs.open_output_stream(name) as out:
        out.write(buf.getvalue())
    shards.append(name)
    buf, tar, size = None, None, 0


for key, p, meta in files:
    if tar is None:
        buf = io.BytesIO()
        tar = tarfile.open(fileobj=buf, mode="w")
    for suffix, data in ((".jpg", open(p, "rb").read()), (".json", json.dumps(meta).encode())):
        ti = tarfile.TarInfo(key + suffix)
        ti.size = len(data)
        tar.addfile(ti, io.BytesIO(data))
        size += len(data)
    if size >= args.shard_mb * 1e6:
        flush()
flush()
up_pack = time.time() - t

# 读取：散文件逐个 GET
t = time.time()
cnt = 0
for info in fs.get_file_info(afs.FileSelector(LOOSE)):
    with fs.open_input_stream(info.path) as st:
        cnt += len(st.read())
rd_loose = time.time() - t

# 读取：分片顺序流式解包
t = time.time()
n_img = 0
for name in shards:
    with fs.open_input_stream(name) as st:
        with tarfile.open(fileobj=st, mode="r|") as tf:
            for m in tf:
                if m.name.endswith(".jpg"):
                    tf.extractfile(m).read()
                    n_img += 1
rd_pack = time.time() - t

print(f"{'方式':10s}{'对象数':>8s}{'上传 s':>10s}{'读取 s':>10s}")
print(f"{'散文件':10s}{len(files):>8d}{up_loose:>10.1f}{rd_loose:>10.1f}")
print(f"{'tar 分片':10s}{len(shards):>8d}{up_pack:>10.1f}{rd_pack:>10.1f}")
print("提示：本机 MinIO 延迟很低，差距会小于云上对象存储；文件数越多，散文件越吃亏。")
