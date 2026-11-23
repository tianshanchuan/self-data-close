// 流水线总报告：报告文件 → 列表摘要、同实例多版本的取代关系（纯函数，便于测试）
"use strict";

function summarize(asset, r) {
  return {
    version: asset.version, assetId: asset.id, runId: asset.runId, instance: r.instance && r.instance.id, instanceState: r.instance && r.instance.state,
    workflow: r.workflow, workflowCode: r.workflowCode, verdict: r.verdict, verdictZh: r.verdict_zh, headline: r.headline, generatedAt: r.generatedAt,
    startTime: r.instance && r.instance.startTime, duration: r.duration_s, counts: r.counts, delta: r.key && r.key.delta, ci: r.key && r.key.ci,
    gatePassed: r.key ? r.key.gate_passed : null, round: r.key && r.key.round, target: r.key && r.key.target ? r.key.target : null, schema: r.schema || 1,
    replica: r.key && r.key.replica, experiment: r.key && r.key.experiment_key, production: Boolean(r.production),
    warnings: (r.warnings || []).length, selfFail: (r.self_checks || []).filter((c) => c.status === "fail").length, lake: r.lake && r.lake.ok,
  };
}

// 同一实例重新生成过：最新版本为准，旧版本标 supersededBy；有效报告在前、被取代的在后
function orderWithSupersede(list) {
  const out = list.slice().sort((a, b) => b.version - a.version);
  const host = new Map();
  for (const s of out) {
    const k = String(s.instance);
    if (host.has(k)) {
      s.supersededBy = host.get(k).version;
      host.get(k).regenerated = (host.get(k).regenerated || 0) + 1;
    } else host.set(k, s);
  }
  return out.filter((s) => !s.supersededBy).concat(out.filter((s) => s.supersededBy));
}

// 运行列表分页：list 按时间正序；返回最新在前的一页，nextBefore = 本页最旧一条（下一页取它之前的）
function pageRuns(list, limit, before) {
  let src = list;
  if (before) {
    const k = src.findIndex((r) => r.runId === before);
    if (k >= 0) src = src.slice(0, k);
  }
  const page = src.slice(-limit);
  return { page: page.slice().reverse(), hasMore: src.length > page.length, nextBefore: page.length && src.length > page.length ? page[0].runId : null, total: src.length };
}

module.exports = { summarize, orderWithSupersede, pageRuns };
