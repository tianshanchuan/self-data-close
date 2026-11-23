// 生产级认证（纯函数，便于单元测试）：可信度之上的第二层——结论必须出自「可靠的生产链路」才算生产级。
// 门禁 / 发布 / 总报告总判定只认生产级。规则：
//  ① 在编排实例里运行；
//  ② 直接输入（同属流水线的作业）都是本实例产出的——例外：
//     · role=prev：累积型「上一版」（轮次 / 台账 / 发布历史），本来就来自以前的实例；
//     · role=baseline：冠军基线，跨轮合法来源，但它本身必须是生产级的发布（防止探索级冠军当基线）；
//  ③ 直接输入里不能有探索级结论（等级沿链向下游传递：评测探索级 → 门禁探索级 → 发布拒绝）；
//  ④ 代码有版本记录且干净；⑤ 可信度 = 可信；⑥ 有专属结论规则。
"use strict";

const PIPELINE_JOBS = new Set(["lakehouse.ingest", "quality.dbt", "lakehouse.read", "train.yolo-ft", "eval.coco-map", "eval.slices", "eval.shift",
  "loop.badcase-ledger", "loop.requirement", "eval.regression", "loop.rounds", "lakehouse.loop", "mine.hard", "dataset.extend", "release.promote"]);

/**
 * @param {object} run          本次运行（orch.instance、code、inputs）
 * @param {object} c            结论（generic）
 * @param {string} level        可信度等级 trusted/partial/untrusted/none
 * @param {object} deps         { runById(id) -> run, gradeOf(run) -> {level} | null, effectiveInputs(list) -> list }
 */
function productionGrade(run, c, level, deps) {
  const reasons = [];
  const inst = run.orch && run.orch.instance;
  const inputs = deps.effectiveInputs(run.inputs || []).filter((i) => i.runId);
  if (!inst) reasons.push("不在编排实例里运行（单卡手动运行）");
  for (const i of inputs) {
    const u = deps.runById(i.runId);
    if (!u || !PIPELINE_JOBS.has(u.jobId)) continue;
    const g = deps.gradeOf(u);
    if (i.role === "prev") continue;
    if (i.role === "baseline") {
      if (!g || g.level !== "production") reasons.push(`基线 ${u.jobId}（${String(u.runId).slice(0, 8)}）不是生产级发布`);
      continue;
    }
    if (inst && u.jobId !== run.jobId && !(u.orch && String(u.orch.instance) === String(inst))) {
      reasons.push(`输入 ${i.key || u.jobId}（${u.jobId}）不是实例 #${inst} 产出的`);
      continue;
    }
    if (g && g.level !== "production") reasons.push(`输入 ${i.key || u.jobId}（${u.jobId}）是探索级结论`);
  }
  if (!run.code || !run.code.available) reasons.push("没有代码版本记录");
  else if (run.code.dirty) reasons.push("代码有未提交改动");
  if (level !== "trusted") reasons.push(`可信度为「${{ trusted: "可信", partial: "部分可信", untrusted: "不可作结论", none: "无数据结论" }[level] || level}」`);
  if (c && c.generic) reasons.push("没有专属结论规则");
  return { level: reasons.length ? "exploratory" : "production", label: reasons.length ? "探索级" : "生产级", reasons: [...new Set(reasons)], instance: inst || null };
}

module.exports = { productionGrade, PIPELINE_JOBS };
