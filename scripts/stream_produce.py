#!/usr/bin/env python3
"""Kafka 生产者：建主题并写入模拟的采集事件（相机/激光/时间戳/延迟）。"""
import argparse
import json
import random
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="sensor.raw")
    ap.add_argument("--bootstrap", default="127.0.0.1:9092")
    ap.add_argument("--count", type=int, default=200)
    args = ap.parse_args()

    from kafka.admin import KafkaAdminClient, NewTopic
    from kafka import KafkaProducer

    admin = KafkaAdminClient(bootstrap_servers=args.bootstrap, client_id="sdc-admin")
    try:
        admin.create_topics([NewTopic(name=args.topic, num_partitions=2, replication_factor=1)])
        print(f"已创建主题 {args.topic}")
    except Exception:  # noqa: BLE001
        print(f"主题 {args.topic} 已存在或创建失败，继续")

    producer = KafkaProducer(
        bootstrap_servers=args.bootstrap,
        value_serializer=lambda v: json.dumps(v).encode(),
    )
    rng = random.Random(7)
    for i in range(args.count):
        ev = {
            "id": f"evt-{i:04d}",
            "sensor": rng.choice(["camera", "lidar", "radar"]),
            "ts": int(time.time() * 1000) + i,
            "latency_ms": round(rng.uniform(5, 80), 1),
            "vehicle": rng.choice(["v-01", "v-02"]),
        }
        producer.send(args.topic, ev)
    producer.flush()
    print(f"已写入 {args.count} 条事件到 {args.topic}")


if __name__ == "__main__":
    main()
