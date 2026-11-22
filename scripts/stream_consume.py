#!/usr/bin/env python3
"""Kafka 消费者：回放主题并聚合统计（传感器分布、平均延迟）。"""
import argparse
import json
from collections import Counter


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="sensor.raw")
    ap.add_argument("--bootstrap", default="127.0.0.1:9092")
    ap.add_argument("--timeout", type=float, default=10)
    args = ap.parse_args()

    from kafka import KafkaConsumer

    consumer = KafkaConsumer(
        args.topic,
        bootstrap_servers=args.bootstrap,
        auto_offset_reset="earliest",
        enable_auto_commit=False,
        consumer_timeout_ms=int(args.timeout * 1000),
        value_deserializer=lambda v: json.loads(v),
    )
    sensors, latencies, n = Counter(), [], 0
    for msg in consumer:
        ev = msg.value
        n += 1
        sensors[ev.get("sensor", "?")] += 1
        latencies.append(ev.get("latency_ms", 0))
    print(f"消费 {n} 条事件（{args.timeout}s 超时停止）")
    print(f"传感器分布：{dict(sensors)}")
    if latencies:
        print(f"平均延迟：{sum(latencies)/len(latencies):.1f}ms，最大 {max(latencies):.1f}ms")


if __name__ == "__main__":
    main()
