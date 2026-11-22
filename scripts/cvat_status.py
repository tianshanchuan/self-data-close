#!/usr/bin/env python3
"""CVAT 标注环境检查：容器是否运行、访问地址、与任务目录的对应关系。"""
import subprocess
import sys

try:
    import urllib.request

    def up(url, timeout=3):
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status < 500
        except Exception:
            return False

    cvat_ui = up("http://localhost:8080")
    cvat_api = up("http://localhost:8080/api/server/about")
    print(f"CVAT UI  : {'在线' if cvat_ui else '未启动'}  http://localhost:8080")
    print(f"CVAT API : {'在线' if cvat_api else '未启动'}")
    if not cvat_ui:
        print()
        print("CVAT 尚未运行。启动方式（在 dataclose 目录）：")
        print("  cd platforms/cvat")
        print("  按该仓库 README 使用 docker compose 启动")
        print()
        print("标注任务目录约定见 projects/stage1-multimodal/README.md。")
except Exception as e:  # noqa: BLE001
    print(f"检查出错：{e}")
    sys.exit(1)
