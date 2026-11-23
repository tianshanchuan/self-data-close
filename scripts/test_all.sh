#!/usr/bin/env bash
# 本地 CI：语法检查 + 单元测试 + 契约测试（提交前跑；失败即非 0 退出）
set -e
cd "$(dirname "$0")/.."
for f in server.js jobs.js conclusions.js web/app.js web/charts.js lib/grade.js lib/pipeline.js lib/dbtcases.js scripts/render_charts.js; do node --check "$f"; done
python3 -m py_compile scripts/*.py
node --test tests/*.test.js
python3 -m unittest tests/pipeline_report_test.py tests/ds_sync_test.py tests/dbt_cases_test.py
echo "全部通过 ✓"
