// dbt 用例管理（纯函数，便于测试）：新增用例的安全校验、停用规则、按实例聚合执行记录
"use strict";

const NAME_RE = /^[a-z][a-z0-9_]{2,63}$/;
// 断言 SQL 只能是只读查询：禁止 DDL / DML / 多语句 / 会话设置
const FORBIDDEN = /\b(insert|update|delete|merge|drop|create|alter|truncate|grant|revoke|call|execute|set\s+session|use\s+\w|refresh|optimize|vacuum)\b/i;

function stripComments(sql) {
  return String(sql || "").replace(/--[^\n]*/g, "").replace(/\/\*[\s\S]*?\*\//g, "");
}

/** 新增用例的静态校验；返回 { ok, errors } */
function validateCustomCase(name, sql, existingIds) {
  const errors = [];
  if (!NAME_RE.test(String(name || ""))) errors.push("用例名只能是小写字母开头的字母 / 数字 / 下划线，3–64 位");
  else if (!String(name).startsWith("custom_")) errors.push("自定义用例名必须以 custom_ 开头（与内置用例区分）");
  if ((existingIds || []).includes(name)) errors.push(`用例 ${name} 已存在`);
  const body = stripComments(sql).trim();
  if (!body) errors.push("SQL 为空");
  if (body.length > 20000) errors.push("SQL 过长（>20000 字符）");
  if (!/^\s*(with|select)\b/i.test(body.replace(/^\s*\{\{[\s\S]*?\}\}\s*/g, ""))) errors.push("断言必须是 SELECT（或 WITH … SELECT）查询：返回的行 = 违规行");
  if (FORBIDDEN.test(body)) errors.push("断言只能读数据：不允许 DDL / DML / 会话设置语句");
  if (/;\s*\S/.test(body)) errors.push("只能有一条语句（不允许分号后再跟语句）");
  if (!/\{\{\s*source\(\s*'\w+'\s*,\s*'\w+'\s*\)\s*\}\}/.test(body)) errors.push("必须用 {{ source('schema', 'table') }} 引用表（不能写死表名，否则 dbt 无法登记依赖与作用域）");
  if (/\{%[\s\S]*?(run_query|statement|adapter\.|do\s)/.test(body)) errors.push("不允许在断言里执行任意宏（run_query / statement / adapter / do）");
  return { ok: errors.length === 0, errors };
}

/** 停用 / 启用规则：内置用例禁止停用；停用必须给原因 */
function canToggle(c, enable, reason) {
  if (!c) return { ok: false, error: "用例不存在" };
  if (c.origin !== "custom") return { ok: false, error: "内置用例禁止停用：内置断言是门禁可信度的组成部分（只能看、不能停）" };
  if (!enable && String(reason || "").trim().length < 4) return { ok: false, error: "停用必须写明原因（至少 4 个字）" };
  return { ok: true };
}

/**
 * 按实例聚合每条用例的执行记录。
 * runs: [{ runId, jobId, orch, status, startedAt, nodeName, report }]，report = dbt_gate.json 内容
 * 返回 { [caseId]: [{ node, runId, mode, status, failures, version, scope, at }] }（新的在前）
 */
function casesByInstance(runs) {
  const out = {};
  for (const r of runs || []) {
    const rep = r.report;
    if (!rep || !Array.isArray(rep.cases)) continue;
    for (const c of rep.cases) {
      (out[c.id] = out[c.id] || []).push({
        node: r.nodeName || (rep.mode === "single" ? "单独执行" : r.jobId), runId: r.runId, mode: rep.mode || "gate", status: c.status,
        failures: c.failures, version: c.version, suiteVersion: rep.suiteVersion || null,
        scope: rep.scope && rep.scope.mode === "version" ? `${rep.scope.node} v${rep.scope.version}` : "全量", at: r.startedAt, elapsed: c.elapsed_s,
      });
    }
  }
  for (const k of Object.keys(out)) out[k].sort((a, b) => String(b.at).localeCompare(String(a.at)));
  return out;
}

const TEMPLATE = `-- 用例说明：一句话写清楚「这条断言检查什么、违规行意味着什么」
-- 返回的每一行 = 一条违规；没有行返回 = 通过
select dataset_node, dataset_version, split, count(*) as n
from {{ source('iceberg_raw', 'dataset_manifest') }}
where {{ version_scope() }}
group by dataset_node, dataset_version, split
having count(*) = 0
`;

module.exports = { validateCustomCase, canToggle, casesByInstance, TEMPLATE, NAME_RE };
