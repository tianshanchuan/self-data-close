# 开发期验证脚本（归档）

各轮迭代的一次性端到端验证脚本，保留用于追溯。日常回归用 `scripts/test_all.sh`（单元 / 契约测试）和 `scripts/r10_verify.py`（闭环主线端到端）。

运行归档脚本前把它复制回 `scripts/`（依赖同目录的 `reingest.py`）。
