"""阶段 4.4：把一次训练登记到 MLflow：参数、指标、数据快照 ID、数据卡片——从实验一路追溯到数据。

读取平台训练产物 train_report.json 和评测产物 coco_metrics.json（在数据台账里找到对应版本目录），
以及阶段 4.1 生成的训练集卡片。

先启动 MLflow（另开终端）：
  mlflow server --host 127.0.0.1 --port 5001 --backend-store-uri sqlite:///labs/surround/out/mlflow.db \
    --default-artifact-root labs/surround/out/mlruns
运行：
  python labs/surround/s4_mlflow_log.py --train-dir <yolo_out 版本目录> --eval-dir <eval/coco 版本目录> --card labs/surround/out/train_sets/night_v1.json
"""
import argparse
import json
import os

import mlflow

ap = argparse.ArgumentParser()
ap.add_argument("--train-dir", required=True, help="含 train_report.json 的目录")
ap.add_argument("--eval-dir", default="", help="含 coco_metrics.json 的目录（可选）")
ap.add_argument("--card", default="", help="训练集卡片（s4_snapshot_bind.py 输出，可选）")
ap.add_argument("--experiment", default="surround-2d")
args = ap.parse_args()

mlflow.set_tracking_uri("http://127.0.0.1:5001")
mlflow.set_experiment(args.experiment)
tr = json.load(open(os.path.join(args.train_dir, "train_report.json"), encoding="utf-8"))
with mlflow.start_run(run_name=os.path.basename(os.path.normpath(args.train_dir))):
    mlflow.log_params({k: tr.get(k) for k in ("epochs", "imgsz", "batch", "freeze", "optimizer", "lr0", "seed") if tr.get(k) is not None})
    ident = tr.get("dataset_identity") or {}
    mlflow.set_tags({"dataset": tr.get("dataset", ""), "test_ids_hash": ident.get("test_ids_hash", ""),
                     "device": tr.get("device", "")})
    for k, v in (tr.get("metrics") or {}).items():
        mlflow.log_metric(f"val_{k}".replace("-", "_"), float(v))
    if args.eval_dir:
        m = json.load(open(os.path.join(args.eval_dir, "coco_metrics.json"), encoding="utf-8"))
        if m.get("delta"):
            mlflow.log_metric("test_delta_mAP50", float(m["delta"]["mAP50"]))
        ft = next((r for r in m.get("results", []) if r.get("label") == "fine_tuned"), {})
        if ft.get("mAP50") is not None:
            mlflow.log_metric("test_mAP50", float(ft["mAP50"]))
    if args.card:
        c = json.load(open(args.card, encoding="utf-8"))
        mlflow.set_tags({"data.snapshot_id": str(c["snapshot_id"]), "data.table": c["table"], "data.fingerprint": c["clip_ids_sha1"]})
        mlflow.log_artifact(args.card, "data_card")
    mlflow.log_artifact(os.path.join(args.train_dir, "train_report.json"), "train")
print("已登记，打开 http://127.0.0.1:5001 查看")
