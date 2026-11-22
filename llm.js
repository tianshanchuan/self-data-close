/* self-data-close · LLM 解读层（DeepSeek，可选增强）
 * 只接收"事实结论"（指标/结论文本/输入版本），输出中英双语叙事段；
 * 输出经 JSON 结构与数字一致性校验，失败自动降级为纯事实结论。
 * 配置：环境变量 DEEPSEEK_API_KEY（或 LLM_API_KEY）、DEEPSEEK_MODEL、
 *       DEEPSEEK_BASE_URL；也支持 data/llm.env（KEY=VALUE 行）。
 */
"use strict";

const fs = require("node:fs");
const path = require("node:path");

const ROOT = __dirname;

function loadFileConfig() {
  const out = {};
  try {
    const file = path.join(ROOT, "data", "llm.env");
    const text = fs.readFileSync(file, "utf8");
    for (const line of text.split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.+?)\s*$/);
      if (m) out[m[1]] = m[2].replace(/^["']|["']$/g, "");
    }
    return out;
  } catch {
    return null;
  }
}

function getConfig() {
  const file = loadFileConfig() || {};
  const env = process.env;
  return {
    apiKey: env.DEEPSEEK_API_KEY || env.LLM_API_KEY || file.DEEPSEEK_API_KEY || file.LLM_API_KEY || "",
    baseUrl: env.DEEPSEEK_BASE_URL || file.DEEPSEEK_BASE_URL || "https://api.deepseek.com/chat/completions",
    model: env.DEEPSEEK_MODEL || file.DEEPSEEK_MODEL || "deepseek-chat",
    enabled: (env.DEEPSEEK_ENABLED || file.DEEPSEEK_ENABLED || "1") !== "0",
    timeoutMs: Number(env.DEEPSEEK_TIMEOUT_MS || file.DEEPSEEK_TIMEOUT_MS || 30000),
  };
}

function isConfigured() {
  const cfg = getConfig();
  return Boolean(cfg.enabled && cfg.apiKey);
}

function canon(n) {
  if (!isFinite(n)) return "";
  return String(Number(Number(n).toFixed(6)));
}

// 构造"允许出现的数字"集合：事实中的原始数字 + 字符串里的数字 + 合理的取整/百分比变形。
// 只允许事实里出现过（或由事实值取整/换算而来）的数字，模型编造的新数字会被拒绝。
function buildAllowedSet(conclusion) {
  const set = new Set();
  const nums = [];
  const strings = [];

  (function walk(v) {
    if (v == null) return;
    if (typeof v === "number") {
      if (isFinite(v)) nums.push(v);
      return;
    }
    if (typeof v === "string") {
      strings.push(v);
      return;
    }
    if (Array.isArray(v)) {
      v.forEach(walk);
      return;
    }
    if (typeof v === "object") Object.values(v).forEach(walk);
  })(conclusion);

  for (const n of nums) set.add(canon(n));
  const re = /-?\d+(?:\.\d+)?/g;
  for (const s of strings) {
    let m;
    while ((m = re.exec(s))) set.add(canon(Number(m[0])));
  }
  // 合理的取整（0–3 位小数，误差 ≤0.5%）与百分比换算（×100，0–2 位小数）
  const addRounded = (n) => {
    for (let d = 0; d <= 3; d++) {
      const r = Number(n.toFixed(d));
      if (Math.abs(r - n) <= Math.max(0.0005, Math.abs(n) * 0.005)) set.add(canon(r));
    }
  };
  for (const n of nums) {
    addRounded(n);
    if (Math.abs(n) <= 1.5) addRounded(n * 100);
  }
  return set;
}

function checkNumbers(texts, allowedSet) {
  const re = /-?\d+(?:\.\d+)?/g;
  for (const text of texts) {
    let m;
    while ((m = re.exec(text))) {
      if (!allowedSet.has(canon(Number(m[0])))) return m[0];
    }
  }
  return null;
}

function makePrompt(conclusion) {
  const facts = {
    jobId: conclusion.jobId,
    title: conclusion.jobTitle,
    stage: conclusion.stage,
    verdict: conclusion.verdict,
    inputs: (conclusion.inputs || []).map((i) => ({ key: i.key, version: i.version })),
    metrics: (conclusion.metrics || []).map((m) => ({ label: m.label && (m.label.zh || m.label), value: m.value, display: m.display, unit: m.unit })),
    factsZh: conclusion.headline && conclusion.headline.zh,
    factsEn: conclusion.headline && conclusion.headline.en,
    detailZh: conclusion.interpretation && conclusion.interpretation.zh,
    gateZh: conclusion.gate && conclusion.gate.zh,
    caveatsZh: (conclusion.caveats || []).map((c) => c && (c.zh || c)).filter(Boolean),
    inputsEffective: (conclusion.inputs || []).filter((i) => i.source !== "unused").map((i) => ({ key: i.key, version: i.version, source: i.source, via: i.via || null })),
    trust: conclusion.trust
      ? { level: conclusion.trust.level, label: conclusion.trust.label, unmet: (conclusion.trust.checks || []).filter((k) => k.status === "warn" || k.status === "fail").map((k) => `${k.label}：${k.detail}`) }
      : null,
  };
  return {
    system:
      "你是数据闭环平台的分析师。你会收到一次运行的事实结论（指标、结论文本）。请只基于这些事实，用中文和英文各写一段专业的数据解读与建议。" +
      "硬性要求：只引用给定事实中的数字，禁止编造任何新数字；不要修改事实结论本身；语言简洁、直接、可执行。" +
      "解读时优先检查 caveatsZh 里的方法学问题（对比是否公平、分辨率/类别口径是否一致、样本量），先判断结论是否可信，再给建议；不要把方法学缺陷误判成数据质量问题。" +
      "可信度由平台核对整条链路后给出（trust.level：trusted 可信 / partial 部分可信 / untrusted 不可作结论），你只看得到这一次运行，看不到上游，" +
      "所以不得给出比 trust.level 更高的可信度表述（例如 partial 时不能写「结论可信」「方向可信」）；trust.unmet 非空时，caveats 第一条必须点明其中最关键的一项。" +
      "输出必须是单个 JSON 对象：{\"zh\":{\"summary\":\"≤40字\",\"interpretation\":\"2-4句\",\"caveats\":[\"≤2条\"],\"suggestions\":[\"≤3条\"]},\"en\":{\"summary\":\"≤25 words\",\"interpretation\":\"2-4 sentences\",\"caveats\":[\"≤2\"],\"suggestions\":[\"≤3\"]}}",
    user: JSON.stringify(facts),
  };
}

async function callDeepSeek(prompt, cfg) {
  const resp = await fetch(cfg.baseUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${cfg.apiKey}` },
    body: JSON.stringify({
      model: cfg.model,
      messages: [
        { role: "system", content: prompt.system },
        { role: "user", content: prompt.user },
      ],
      temperature: 0.2,
      max_tokens: 900,
      response_format: { type: "json_object" },
    }),
    signal: AbortSignal.timeout(cfg.timeoutMs),
  });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "");
    throw new Error(`DeepSeek HTTP ${resp.status} ${text.slice(0, 200)}`);
  }
  const data = await resp.json();
  const content = data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content;
  if (!content) throw new Error("DeepSeek 返回为空");
  return content;
}

function validateNarration(raw, conclusion) {
  let obj;
  try {
    obj = JSON.parse(raw);
  } catch {
    const m = raw.match(/\{[\s\S]*\}/);
    if (!m) throw new Error("输出不是 JSON");
    obj = JSON.parse(m[0]);
  }
  const allowed = buildAllowedSet(conclusion);
  const result = {};
  for (const lang of ["zh", "en"]) {
    const part = obj[lang];
    if (!part || typeof part.summary !== "string" || typeof part.interpretation !== "string") {
      throw new Error(`缺少 ${lang}.summary/interpretation`);
    }
    const caveats = Array.isArray(part.caveats) ? part.caveats.filter((x) => typeof x === "string") : [];
    const suggestions = Array.isArray(part.suggestions) ? part.suggestions.filter((x) => typeof x === "string") : [];
    const bad = checkNumbers([part.summary, part.interpretation, ...caveats, ...suggestions], allowed);
    if (bad != null) throw new Error(`数字未在事实中出现：${bad}`);
    result[lang] = {
      summary: part.summary.slice(0, 160),
      interpretation: part.interpretation.slice(0, 600),
      caveats: caveats.slice(0, 2).map((x) => x.slice(0, 200)),
      suggestions: suggestions.slice(0, 3).map((x) => x.slice(0, 200)),
    };
  }
  return result;
}

async function generateNarration(conclusion) {
  const cfg = getConfig();
  if (!cfg.enabled) return { status: "disabled", reason: "LLM 已关闭（DEEPSEEK_ENABLED=0）" };
  if (!cfg.apiKey) return { status: "disabled", reason: "未配置 DEEPSEEK_API_KEY" };
  const started = Date.now();
  try {
    const prompt = makePrompt(conclusion);
    const raw = await callDeepSeek(prompt, cfg);
    const narration = validateNarration(raw, conclusion);
    return { status: "ready", engine: `deepseek:${cfg.model}`, elapsedMs: Date.now() - started, narration };
  } catch (e) {
    return { status: "failed", reason: e.message, elapsedMs: Date.now() - started };
  }
}

module.exports = { generateNarration, isConfigured, getConfig };
