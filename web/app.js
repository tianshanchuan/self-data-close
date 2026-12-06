/* self-data-close · 前端应用（零依赖） */
"use strict";

// ── 静态数据：九站定义与文案 ─────────────────────────────────────
const STAGES = [
  { id: "collect", code: "01", name: "采集与摄取" },
  { id: "storage", code: "02", name: "存储与湖仓" },
  { id: "quality", code: "03", name: "挖掘筛选" },
  { id: "clean", code: "04", name: "清洗与标注" },
  { id: "dataset", code: "05", name: "训练集构建" },
  { id: "train", code: "06", name: "训练" },
  { id: "eval", code: "07", name: "评测" },
  { id: "sim", code: "08", name: "仿真" },
  { id: "loop", code: "09", name: "监控回流" },
];

const STAGE_CONTENT = {
  collect: {
    purpose: "把分散的视频、图像与标注文件收拢成可复用的原始料，下游只认这里的目录结构。",
    why: "采集不是下载一下就完。来源、时间戳、格式和规模都要盘点清楚，后面的去重、标注与评测才有基准。",
    verify: [
      "盘点清单里每个数据源的样本数与磁盘占用对得上",
      "抽帧产物的帧数等于视频帧数除以抽帧间隔",
      "原始文件的时间戳不晚于作业启动时间",
    ],
    note: "nuScenes mini 约 4.2 GB，支持断点续传；KITTI 标签约 5.6 MB。",
  },
  storage: {
    purpose: "原始料与产物进入可被 SQL 与 Spark 直接查询的存储层：MinIO 放对象、Iceberg REST 管表与版本、Spark 做计算，Trino 做 SQL 查询。",
    why: "闭环的前提是同一条数据既能被程序读写，也能被人查询。没有表格式与元数据，训练集的版本就无从追溯。",
    verify: [
      "MinIO 控制台 9001 能看到 warehouse 桶",
      "Iceberg REST 8181 的配置接口返回目录信息，命名空间可列",
      "SQL 工作台能查到 iceberg.warehouse.demo 的演示数据",
    ],
    note: "上游 compose 只有 MinIO + Iceberg REST + Spark；本机通过 override 补齐 Trino 8090 与 Jupyter 免登录（8890），并替换了已下架的 MinIO 官方镜像。详见栈目录 docker-compose.override.yml。",
  },
  quality: {
    purpose: "用感知哈希与 MinHash 筛掉重复帧与近似重复文本，只留下信息密度高的样本。",
    why: "三成重复样本会让模型收敛变快、泛化变差。去重要在标注与训练之前做，成本最低。",
    verify: [
      "去重后帧数下降，抽样确认保留帧内容不同",
      "MinHash 日志给出重复组数量",
      "保留样本的哈希分布不集中在少数簇",
    ],
    note: "阈值可调：phash 默认汉明距离 5，MinHash 默认相似度 0.85。",
  },
  clean: {
    purpose: "规则清洗之后交给标注平台；YOLO 预标注先出候选框，标注人员只做审核与修正。",
    why: "标注是闭环里最贵的环节。预标注把人工从画框降到审框，一致性与成本同时改善。",
    verify: [
      "预标注 JSONL 每张图都有框，坐标落在图像范围内",
      "CVAT 任务中的标注与预标注结果对得上",
      "清洗规则日志可以逐条复现",
    ],
    note: "CVAT 是 dataclose 里的独立 compose 栈，资源占用大，按需启动。",
  },
  dataset: {
    purpose: "清洗后的样本按 8:2 切分，写成 Parquet 与数据集卡片，让训练过程可复现。",
    why: "没有卡片的数据集等于没有版本。训练指标一旦波动，无法归因是数据变了还是代码变了。",
    verify: [
      "卡片记录的原始行数等于清洗前样本数",
      "Parquet 行数等于 train 与 test 之和",
      "切分种子与比例符合参数",
    ],
    note: "卡片记录空文本、精确去重、切分比例与随机种子。",
  },
  train: {
    purpose: "在小模型上走一遍加载—生成—评测的完整链路，验证数据到指标的端到端通路。",
    why: "闭环岗位不关心模型多大，关心数据改动能不能被端到端度量出来。dry-run 先保流程，再谈指标。",
    verify: [
      "dry-run 能跑通并输出流程结论",
      "真实评测为每条问题生成回答并统计长度",
      "模型权重来自本地缓存而非临时目录",
    ],
    note: "真实评测首次需下载约 1 GB 权重，作业已内置 HF 镜像。",
  },
  eval: {
    purpose: "在固定测试集上做挑战者 vs 基线（冠军或预训练）的配对评测：整体 mAP + bootstrap CI、切片、域偏移，最后由发布门禁判定能否放量。",
    why: "训练指标不等于上线效果。只有同一测试集、同一分辨率、带置信区间的对比，才能回答「新模型是不是真的更好、好在哪、差在哪」。",
    verify: [
      "评测报告里的测试集哈希与训练集无重叠（泄漏检查通过）",
      "ΔmAP 的 95% CI 与点估计一致，CI 跨 0 时不宣称提升",
      "门禁结论能追溯到具体的评测、切片与需求单版本",
    ],
    note: "有发布过的冠军时默认以冠军为基线；切片与域偏移评测必须与评测版本一致，否则门禁拒绝判定。",
  },
  sim: {
    purpose: "在仿真场景里验证模型行为，把仿真失败当作数据质量的最后一道闸。",
    why: "离线指标通过不代表场景可用。仿真能把数据缺口变成可观察的失败案例，再回流成采集需求。",
    verify: [
      "评测脚本 dry-run 输出结论",
      "MetaDrive 可用时跑通一个场景",
      "失败案例写入回流清单",
    ],
    note: "MetaDrive 未安装时只做环境检查；CARLA 不支持 macOS。",
  },
  loop: {
    purpose: "汇总九站状态、作业运行与产物缺口，把断点变回下一轮的采集与筛选任务。",
    why: "闭环的价值在回流。没有监控，数据管线只是一次性的脚本集合。",
    verify: [
      "报告中的站点状态与最近运行一致",
      "失败作业进入回流水单",
      "报告保留历史副本，可按时间对比",
    ],
    note: "每次生成都会覆盖当前报告，并在 monitor-history/ 保留历史副本。",
  },
};

const RAIL_LINKS = [
  { href: "#/data", label: "项目与数据" },
  { href: "#/labs", label: "实战教程" },
  { href: "#/eval", label: "评测工作台" },
  { href: "#/knowledge", label: "学习地图" },
  { href: "#/code", label: "作业代码" },
  { href: "#/orchestration", label: "编排调度" },
  { href: "#/observe", label: "观测中心" },
  { href: "#/about", label: "关于与自检" },
];

const ICON = {
  play: '<svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M4 2.5v11l9-5.5z"/></svg>',
  log: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M3 3h10M3 8h10M3 13h6"/></svg>',
  stop: '<svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true"><rect x="3.5" y="3.5" width="9" height="9"/></svg>',
  refresh: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M13 8a5 5 0 1 1-1.6-3.7M13 2.5V5h-2.5"/></svg>',
  arrow: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 8h9M9 4l4 4-4 4"/></svg>',
  close: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
  // 查看输出抽屉的 Finder 风格树：折叠箭头（随 <details open> 用 CSS 旋转）、文件夹、文件
  caret: '<svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M5 3l6 5-6 5"/></svg>',
  folder: '<svg viewBox="0 0 16 16" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M1.5 4.2c0-.66.54-1.2 1.2-1.2h3.1c.33 0 .64.14.87.38l.9.9h5.7c.66 0 1.2.54 1.2 1.2v6.3c0 .66-.54 1.2-1.2 1.2H2.7c-.66 0-1.2-.54-1.2-1.2z"/></svg>',
  file: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.3" aria-hidden="true"><path d="M4 1.5h5.5L12.5 4.5V14.5H4z"/><path d="M9.3 1.5V4.8H12.5" stroke-linejoin="round"/></svg>',
};

// ── 状态与工具 ───────────────────────────────────────────────────
const state = {
  labDoc: localStorage.getItem("sdc.labDoc") || "",
  tutNavHidden: localStorage.getItem("sdc.tutNavHidden") === "1", // 实战教程文档导航是否折叠（记住上次的选择）
  config: null,
  health: null,
  jobs: [],
  runs: [],
  inventory: null,
  artifacts: [],
  ds: { session: null, projects: [], selected: null, defs: [], instances: [] },
  drawer: { runId: null, es: null, status: null, autoScroll: true, lastLen: 0 },
  runFilter: "all",
  services: null,
  iceberg: { namespaces: null, nsSel: null, tables: null, tableError: null, loading: false },
  query: { sql: "SELECT * FROM iceberg.warehouse.demo ORDER BY id", loading: false, error: null, result: null },
  projects: null,
  currentProjectId: (() => {
    try {
      return localStorage.getItem("sdc.project") || "default";
    } catch {
      return "default";
    }
  })(),
  projectDetail: null,
  dataFilter: "all",
  asset: { id: null, asset: null, project: null, preview: null, previewError: null, loading: false, q: { sql: "", loading: false, error: null, result: null } },
  code: { entries: null, byJob: {}, open: null, entry: null, content: "", backups: [], editor: null, saving: false },
  evalData: null,
  evalLoading: false,
  runReport: { id: null, loading: false, error: null, run: null, conclusion: null },
  stageTrack: "main",
  orch: { projectId: null, data: null, loading: false, workflow: null, instance: null },
  pipeReports: { projectId: null, list: null, loading: false, compare: [] },
  pipeReport: null, // { pid, version, loading, data, error } // 默认只显示主线卡片；演示/扩展卡片在「全部」「扩展」里
  paramsOpen: {},
  inputOptions: { files: [], dirs: [] },
};

const $ = (sel, root = document) => root.querySelector(sel);

function num(v, d = "—") {
  return typeof v === "number" && Number.isFinite(v) ? v : (v == null || v === "" ? d : v);
}
function pct(v, d = "—") {
  const n = num(v, null);
  return n == null ? d : `${(n * 100).toFixed(1)}%`;
}
function safeHref(u) {
  const x = String(u || "");
  return /^(https?:\/\/|\/|#)/.test(x) ? x : "#";
}
const ls = {
  get(k) {
    try {
      return localStorage.getItem(k);
    } catch {
      return null;
    }
  },
  set(k, v) {
    try {
      localStorage.setItem(k, v);
    } catch {
      /* 隐私模式忽略 */
    }
  },
};

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// ── 运行结论（双语展示）────────────────────────────────────────────
const VERDICT = {
  pass: { cls: "pass", zh: "通过", en: "PASS" },
  warn: { cls: "warn", zh: "关注", en: "WARN" },
  fail: { cls: "fail", zh: "不达标", en: "FAIL" },
  insufficient: { cls: "insufficient", zh: "数据不足", en: "INSUFFICIENT" },
  done: { cls: "done", zh: "仅执行", en: "DONE" },
  "已顿悟": { cls: "pass", zh: "已顿悟", en: "GROKKED" },
  "尚未顿悟": { cls: "warn", zh: "尚未顿悟", en: "NOT YET" },
  "训练不足": { cls: "insufficient", zh: "训练不足", en: "SHORT" },
};
// 可信度（服务端逐项核对链路后给出）：可信 / 部分可信 / 不可作结论 / 无数据结论
const TRUST = {
  trusted: { zh: "可信", tip: "六项检查全部满足" },
  partial: { zh: "部分可信", tip: "有未满足项，见报告「可信度」一节" },
  untrusted: { zh: "不可作结论", tip: "链路含演示数据、泄漏或未过门禁" },
  none: { zh: "无数据结论", tip: "没有结论规则，只记录了执行成功" },
};
function trustBadge(level) {
  const t = TRUST[level];
  return t ? `<span class="badge trust-${esc(level)}" title="${esc(t.tip)}">${esc(t.zh)}</span>` : "";
}
function trustSectionHTML(tr) {
  if (!tr) return "";
  const ST = { ok: "✓", warn: "!", fail: "✗", na: "—" };
  const g = tr.grade;
  const at = tr.atRun;
  const atHTML = at && (at.grade !== (g && g.level) || at.level !== tr.level)
    ? `<div class="grade-at">${at.kind === "backfill" ? `首次按当前规则核验时（${esc(fmtDateTime(at.at))}；运行结束于 ${esc(fmtDateTime(at.endedAt))}）` : `运行结束时（${esc(fmtDateTime(at.endedAt || at.at))}）`}，规则 ${esc(at.engine || "—")}：${esc(TRUST_ZH[at.level] || at.level)} · ${at.grade === "production" ? "生产级" : "探索级"}；现在按当前代码与湖仓状态重算为：${esc(TRUST_ZH[tr.level] || tr.level)} · ${g && g.level === "production" ? "生产级" : "探索级"}</div>`
    : "";
  const gradeHTML = (g ? `<div class="grade-line grade-${esc(g.level)}"><b>${esc(g.label)}</b>${g.level === "production" ? `　编排实例 #${esc(g.instance)} 产出 · 代码干净 · 全链可信，可作为生产结论（门禁 / 发布认这一级）` : `　${esc(g.reasons.join("；"))}——只能作为探索参考，发布不认`}</div>` : "") + atHTML;
  return `<div class="trust-box trust-${esc(tr.level)}">${gradeHTML}<div class="trust-head">可信度：${esc(tr.label || (TRUST[tr.level] || {}).zh || tr.level)}<span class="trust-sub">链路 ${esc(tr.chainRuns || 1)} 次运行 · 每次打开报告重新核对</span></div><ul>${(tr.checks || []).map((k) => `<li class="ck-${esc(k.status)}"><b>${ST[k.status] || "?"} ${esc(k.label)}</b>　${esc(k.detail)}</li>`).join("")}</ul></div>`;
}

// 输入的统一展示：未使用的可选输入不显示；经取代型输入生效的标注来源
function inputTagJS(i) {
  if (!i) return "—";
  const v = i.version ? "v" + i.version : "—";
  if (i.source === "live-artifacts") return `${v}（实时产物回退）`;
  if (i.source === "missing") return `${v}（缺失）`;
  if (i.source === "via") return `${v}（经 ${i.via} 生效）`;
  return v;
}
function effInputs(list) {
  return (list || []).filter((i) => i && i.source !== "unused");
}
// 运行绑定的代码版本：commit + 是否有未提交改动 + 服务是否过期
function codeTagJS(code) {
  if (!code) return "未记录（早于版本绑定）";
  if (code.available === false) return `未记录（${code.reason || "git 不可用"}）`;
  const short = String(code.commit || "").slice(0, 7);
  const dirty = code.dirty ? ` + 未提交 ${(code.dirtyFiles || []).length || ""} 个文件${code.patch ? "（patch 已存）" : ""}` : "（干净）";
  const ext = code.scriptInRepo === false ? ` · 脚本在仓库外 sha ${code.scriptSha || "—"}` : "";
  return short + dirty + ext + (code.serverStale ? " · ⚠ 服务未重启（规则可能是旧版）" : "");
}
function upstreamTagJS(i) {
  const up = (i && i.upstream) || [];
  return up.length ? `（上游：${up.map((u) => `${u.key}=${inputTagJS(u)}`).join(" · ")}）` : "";
}
function stageTitleOf(id) {
  const s = STAGES.find((x) => x.id === id);
  return s ? `${s.code} ${s.name}` : id || "";
}
function fmtDateTime(iso) {
  return iso ? new Date(iso).toLocaleString("zh-CN", { hour12: false }) : "—";
}

function labelZh(v) {
  if (v == null) return "";
  if (typeof v === "string") return v;
  return v.zh != null ? v.zh : v.en != null ? v.en : "";
}
function labelEn(v) {
  if (v == null || typeof v === "string") return "";
  return v.en || "";
}
function verdictBadge(v) {
  const m = VERDICT[v] || { cls: "insufficient", zh: v || "—", en: "" };
  return `<span class="badge ${m.cls}">${esc(m.zh)}${m.en ? ` / ${esc(m.en)}` : ""}</span>`;
}
function fmtBytes(n) {
  if (!n && n !== 0) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function fmtDur(ms) {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  const m = Math.floor(ms / 60000);
  const s = Math.round((ms % 60000) / 1000);
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

function elapsed(run) {
  const start = new Date(run.startedAt).getTime();
  const end = run.endedAt ? new Date(run.endedAt).getTime() : Date.now();
  return Math.max(0, end - start);
}

function hhmmss(iso) {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const p2 = (n) => String(n).padStart(2, "0");
  const t = `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay ? t : `${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${t}`;
}

const ETAG_CACHE = new Map(); // url -> { etag, body }：列表接口支持 304，轮询时只在变化时传整页
async function getJSON(url) {
  const hit = ETAG_CACHE.get(url);
  const resp = await fetch(url, { headers: Object.assign({ Accept: "application/json" }, hit ? { "If-None-Match": hit.etag } : {}) });
  if (resp.status === 304 && hit) return hit.body;
  const tag = resp.headers.get("ETag");
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `请求失败 ${resp.status}`);
  if (tag) ETAG_CACHE.set(url, { etag: tag, body });
  return body;
}

async function postJSON(url, data) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(data || {}),
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `请求失败 ${resp.status}`);
  return body;
}

async function patchJSON(url, data) {
  const resp = await fetch(url, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(data || {}),
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `请求失败 ${resp.status}`);
  return body;
}

async function postForm(url, params) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body: new URLSearchParams(params).toString(),
  });
  return resp.json().catch(() => ({}));
}

// ── 渲染：导航与探针 ─────────────────────────────────────────────
function stageById(id) {
  return STAGES.find((s) => s.id === id);
}

function stageRuns(id) {
  return state.runs.filter((r) => r.stage === id && (r.projectId || "default") === state.currentProjectId);
}

function stageJobs(id) {
  return state.jobs.filter((j) => j.stage === id);
}

function stationState(id) {
  const runs = stageRuns(id);
  const running = runs.some((r) => r.status === "running");
  let ok = false;
  if (id === "collect") {
    const frames = (state.inventory?.artifacts || []).find((a) => a.name === "frames");
    ok = Boolean((state.inventory?.datasets || []).length) || Boolean(frames && frames.files > 0);
  } else if (id === "storage") {
    const svc = (state.health?.services || []);
    const up = (sid) => svc.find((s) => s.id === sid)?.ok;
    ok = up("minio") || up("trino") || runs.some((r) => r.jobId === "storage.up" && r.status === "success");
  } else if (id === "quality") {
    ok = runs.some((r) => r.status === "success");
  } else if (id === "clean") {
    ok = runs.some((r) => r.status === "success");
  } else if (id === "dataset") {
    ok = Boolean((state.inventory?.artifacts || []).find((a) => a.name === "dataset"));
  } else if (id === "train") {
    ok = runs.some((r) => r.status === "success");
  } else if (id === "eval") {
    ok = runs.some((r) => r.status === "success");
  } else if (id === "sim") {
    ok = runs.some((r) => r.status === "success");
  } else if (id === "loop") {
    ok = Boolean((state.inventory?.artifacts || []).find((a) => a.name === "monitor-report.json")) ||
      runs.some((r) => r.status === "success");
  }
  return { ok, running };
}

function stationStateLabel(id) {
  const st = stationState(id);
  if (st.running) return "运行中";
  return st.ok ? "就绪" : "待跑";
}

function railHTML(activeHash) {
  const items = STAGES.map((s) => {
    const st = stationState(s.id);
    const dot = st.running ? "dot dot-live" : st.ok ? "dot dot-ok" : "dot";
    return `<li class="rail-station"><a class="station-link${activeHash === "#/stage/" + s.id ? " is-active" : ""}" href="#/stage/${s.id}" data-kp="${typeof STATION_KP !== "undefined" ? STATION_KP[s.id] || "" : ""}">
      <span class="station-code">${s.code}</span>
      <span>${esc(s.name)}</span>
      <span class="${dot}" aria-hidden="true"></span>
    </a></li>`;
  }).join("");
  const links = RAIL_LINKS.map((l) => {
    const on = activeHash === l.href;
    return `<li><a class="link-item${on ? " is-active" : ""}" href="${l.href}">${esc(l.label)}</a></li>`;
  }).join("");
  return { items, links };
}

function renderRail(activeHash) {
  const r = railHTML(activeHash);
  $("#rail-stations").innerHTML = r.items;
  $("#rail-links").innerHTML = r.links;
  const running = state.runs.filter((x) => x.status === "running");
  const foot = $("#rail-foot");
  if (foot) {
    foot.textContent = running.length
      ? `运行中 ${running.length} 个作业 · 每 15 秒刷新`
      : "页面每 15 秒刷新 · 探针随刷新更新";
  }
}

function renderProbes() {
  const box = $("#probes");
  if (!box) return;
  const svc = state.health?.services || [];
  const short = { "ds-api": "调度 API", "ds-ui": "调度台", minio: "MinIO", "iceberg-rest": "Iceberg", spark: "Spark", jupyter: "Jupyter", trino: "Trino" };
  box.innerHTML = svc
    .map((s) => {
      const dot = s.ok ? "dot dot-ok" : "dot dot-err";
      const ms = s.ok && s.ms != null ? `<span class="ms">${s.ms}ms</span>` : "";
      return `<span class="probe" title="${esc(s.note || (s.ok ? "在线" : "离线"))}"><span class="${dot}" aria-hidden="true"></span><b>${esc(short[s.id] || s.id)}</b>${ms}</span>`;
    })
    .join("");
}

// ── 视图：总览 ───────────────────────────────────────────────────
function overviewStats() {
  const svc = state.health?.services || [];
  const up = svc.filter((s) => s.ok).length;
  const running = state.runs.filter((r) => r.status === "running").length;
  const art = state.artifacts.length;
  const last = state.runs[0];
  return { up, total: svc.length, running, art, last };
}

function stationCardHTML(s) {
  const st = stationState(s.id);
  const dot = st.running ? "dot dot-live" : st.ok ? "dot dot-ok" : "dot";
  const runs = stageRuns(s.id);
  const done = runs.filter((r) => r.status === "success").length;
  const meta = st.running ? "运行中" : st.ok ? "就绪" : "待跑";
  return `<a class="station-card" href="#/stage/${s.id}">
    <span class="station-card-top">
      <span class="station-card-code">${s.code}</span>
      <span class="station-card-name">${esc(s.name)}</span>
      <span class="station-card-state">${meta}</span>
      <span class="${dot}" aria-hidden="true"></span>
    </span>
    <span class="station-card-blurb">${esc(STAGE_CONTENT[s.id].purpose)}</span>
    <span class="station-card-foot">
      <span>成功运行 ${done} 次</span>
      <span class="station-card-go">进入 →</span>
    </span>
  </a>`;
}

function runsTableHTML(runs, limit) {
  const list = (runs || []).slice(0, limit || 8);
  if (!list.length) {
    return `<div class="empty"><b>还没有运行记录</b>从上方任意站点选一个作业开始，结果和日志会出现在这里。</div>`;
  }
  return `<div class="table-wrap"><table class="table">
    <thead><tr><th>时间</th><th>作业</th><th>状态</th><th>耗时</th><th></th></tr></thead>
    <tbody>${list
      .map((r) => {
        const cls = r.status === "success" ? "ok" : r.status === "error" ? "err" : "live";
        const label = r.status === "success" ? "成功" : r.status === "error" ? "失败" : "运行中";
        return `<tr>
          <td class="num">${hhmmss(r.startedAt)}</td>
          <td>${esc(r.jobTitle || r.jobId)}</td>
          <td><span class="state-label ${cls}"><span class="dot ${r.status === "running" ? "dot-live" : r.status === "success" ? "dot-ok" : "dot-err"}"></span>${label}</span></td>
          <td class="num">${fmtDur(elapsed(r))}</td>
          <td class="row-actions"><button class="btn btn-quiet btn-sm" data-open-run="${esc(r.runId)}" type="button">日志</button></td>
        </tr>`;
      })
      .join("")}</tbody>
  </table></div>`;
}

function viewOverview() {
  const st = overviewStats();
  return `
  <div class="overview-head">
    <div>
      <div class="kicker"><span>闭环管线</span><span class="kicker-sep">/</span><span class="kicker-cn">九站</span></div>
      <h1 class="page-title">数据铸造厂</h1>
      <p class="page-lead">数据从采集到回流的九站都在这一个页面里：每站能看输入产出、能跑作业、能追日志。编排与调度直连 DolphinScheduler。</p>
    </div>
  </div>

  <div class="status-board">
    <div class="status-cell"><div class="status-num">${st.up}<span style="font-size:var(--fs-ui);color:var(--muted)">/${st.total}</span></div><div class="status-label">探针在线</div></div>
    <div class="status-cell"><div class="status-num">${state.jobs.length}</div><div class="status-label">可运行作业</div></div>
    <div class="status-cell"><div class="status-num">${st.running}</div><div class="status-label">运行中</div></div>
    <div class="status-cell"><div class="status-num">${st.art}</div><div class="status-label">产物文件</div></div>
  </div>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">站点状态</h2>
      <span class="section-note">状态按产物与运行记录实时推导，点卡片进入站点</span>
    </div>
    <div class="station-grid">${STAGES.map(stationCardHTML).join("")}</div>
  </section>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">最近运行</h2>
      <a class="btn btn-quiet btn-sm" href="#/observe">全部运行 →</a>
    </div>
    ${runsTableHTML(state.runs, 8)}
  </section>

  <div class="callout">
    <b>首次使用</b>
    <span>先在顶栏选一个项目（或到「项目与数据」新建），再跑「合成测试视频」→「视频抽帧」→「帧级感知哈希去重」，然后「生成演示语料」→「构建训练集」，最后用「评测闭环（dry-run）」验证流程。产物会自动入账到项目台账，按节点保留版本，可预览、可查 SQL。</span>
  </div>`;
}

// ── 视图：站点 ───────────────────────────────────────────────────
async function loadCodeEntries() {
  try {
    const d = await getJSON("/api/code/list");
    state.code.entries = d.entries || [];
    const byJob = {};
    for (const e of state.code.entries) {
      for (const j of e.jobs || []) if (!byJob[j.id]) byJob[j.id] = e;
    }
    state.code.byJob = byJob;
  } catch {
    state.code.entries = [];
    state.code.byJob = {};
  }
}

const TRACK_LABEL = { ad: "主线", llm: "大模型数据", robot: "具身", infra: "基础设施" };
const DEMO_JOBS = new Set([]);
// 卡片性质（jobs.js 的 kind）：模拟/演示的结论不代表真实质量；环境检查与运维动作不是数据链路的一环
const KIND_LABEL = {
  demo: { zh: "模拟/演示", tip: "用合成或模拟数据讲流程，结论不代表真实数据质量" },
  env: { zh: "环境检查", tip: "检查依赖服务是否就绪，不产出数据" },
  ops: { zh: "运维", tip: "启停服务等运维动作，不产出数据" },
};

function stageUpstreamInputs(stageId) {
  const out = [];
  const seen = new Set();
  for (const j of state.jobs.filter((x) => x.stage === stageId)) {
    for (const inp of j.inputOptions || []) {
      if (!inp.node || seen.has(inp.node)) continue;
      seen.add(inp.node);
      out.push({ path: inp.node, val: inp.latest ? `最新 v${inp.latest}` : "未产出" });
    }
  }
  return out;
}

async function openConclusionDialog(runId, jobId) {
  let c = null;
  try {
    const d = await getJSON(`/api/runs/${runId}/conclusion`);
    c = d.conclusion || null;
  } catch (e) {
    toast("结论读取失败：" + e.message, "err");
    return;
  }
  if (!c) {
    toast("该运行还没有结论，请先打开完整报告生成", "info");
    return;
  }
  const kpis = (c.metrics || [])
    .slice(0, 6)
    .map((m) => `<div class="concl-kpi"><b>${esc(m.display != null ? m.display : m.value)}</b><span>${esc(labelZh(m.label))}</span></div>`)
    .join("");
  const ai = c.llm || { status: "disabled" };
  const inputs = (c.inputs || []).map((i) => `${esc(i.key)}=${i.version ? "v" + i.version : "—"}`).join(" · ");
  const body = `<div class="concl-dialog">
    <div class="concl-head">${verdictBadge(c.verdict)}${trustBadge(c.trust && c.trust.level)}<span class="concl-job">${esc(labelZh(c.jobTitle) || jobId || "")}</span></div>
    <p class="concl-headline">${esc(labelZh(c.headline))}<span class="en">${esc(labelEn(c.headline))}</span></p>
    ${kpis ? `<div class="concl-kpis">${kpis}</div>` : ""}
    <p class="concl-meta">输入版本：${inputs || "—"} · AI 解读：${ai.status === "ready" ? "已生成（见完整报告）" : "不可用或未配置（见完整报告）"}</p>
    <div class="concl-links">
      <a class="btn btn-primary" href="#/run/${esc(runId)}" data-close-dialog>查看完整报告 →</a>
      <a class="btn btn-quiet" href="/api/runs/${esc(runId)}/report.html" target="_blank" rel="noopener">导出 HTML</a>
    </div>
  </div>`;
  const done = openDialog({ title: "本轮结论", body, confirmText: "关闭" });
  requestAnimationFrame(() => {
    document.querySelectorAll("[data-close-dialog]").forEach((a) =>
      a.addEventListener("click", () => {
        const btn = document.getElementById("dlg-cancel");
        if (btn) btn.click();
      })
    );
  });
  await done;
}

function paramControl(p) {
  const isText = p.type === "text";
  const isBool = p.type === "bool";
  const aria = `data-param="${esc(p.key)}" aria-label="${esc(p.label || p.key)}"`;
  if (isBool) return `<input type="checkbox" ${p.default ? "checked" : ""} ${aria}>`;
  if (p.type === "choice") {
    return `<select ${aria}>${(p.options || []).map((o) => `<option value="${esc(o)}"${o === p.default ? " selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (p.type === "path") {
    const accept = (p.accept || []).map((x) => String(x).toLowerCase());
    const files = (state.inputOptions.files || []).filter((f) => (!accept.length || accept.includes(f.ext)) && (!p.nameIncludes || f.label.toLowerCase().includes(String(p.nameIncludes).toLowerCase())));
    const groups = new Map();
    files.forEach((f) => { const key = f.group || "inputs"; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(f); });
    const opts = [...groups.entries()].map(([group, rows]) => `<optgroup label="${esc(group)}">${rows.map((f) => `<option value="${esc(f.value)}"${f.value === p.default ? " selected" : ""}>${esc(f.label)}${f.bytes != null ? ` · ${fmtBytes(f.bytes)}` : ""}</option>`).join("")}</optgroup>`).join("");
    return `<select ${aria}><option value="">请选择${esc(p.label || "文件")}</option>${opts}</select>`;
  }
  if (isText) return `<input type="text" value="${esc(p.default ?? "")}" placeholder="${esc(p.hint || "留空=默认")}" ${aria}>`;
  // 整数参数步长 1；小数参数（学习率、比例、阈值）步长 any，否则浏览器会把 0.001 判为非法、上下箭头一次跳 1
  const isInt = p.int !== false && [p.default, p.min, p.max].every((x) => x == null || Number.isInteger(Number(x)));
  return `<input type="number" inputmode="${isInt ? "numeric" : "decimal"}" min="${p.min ?? 0}" max="${p.max ?? 99999}" step="${isInt ? 1 : "any"}" value="${p.default ?? ""}" placeholder="${esc(p.hint || "留空=默认")}" ${aria} title="范围 ${p.min ?? "—"} ~ ${p.max ?? "—"}，默认 ${p.default ?? "—"}">`;
}

// ── 链路导航：上一步 / 下一步 ─────────────────────────────────────────
// 上一步 = needs（必需）+ 输入节点（必选 / 可选）+ 链路表里把本作业列为下一步的作业；
// 下一步 = 链路表 next（带原因和触发条件），再补上所有消费本作业产物的作业。
function jobById(id) {
  return state.jobs.find((j) => j.id === id);
}
function flowOf(job) {
  const up = [];
  const seenU = new Set();
  const pushU = (id, kind, why) => {
    if (!id || id === job.id || seenU.has(id) || !jobById(id)) return;
    seenU.add(id);
    up.push({ id, kind, why: why || "" });
  };
  (job.needs || []).forEach((id) => pushU(id, "need"));
  (job.inputOptions || job.inputs || []).forEach((i) => pushU(i.node, i.optional ? "optional" : "need", i.label));
  state.jobs.forEach((j) => (j.next || []).forEach((n) => n.id === job.id && pushU(j.id, "flow", n.why)));
  const down = (job.next || []).filter((n) => jobById(n.id)).map((n) => ({ id: n.id, why: n.why || "", when: n.when || "", curated: true }));
  const seenD = new Set(down.map((d) => d.id));
  state.jobs.forEach((j) => {
    if (j.id === job.id || seenD.has(j.id)) return;
    const uses = (j.needs || []).includes(job.id) || (j.inputOptions || j.inputs || []).some((i) => i.node === job.id);
    if (uses) {
      seenD.add(j.id);
      down.push({ id: j.id, why: "使用本作业的产物", when: "", curated: false });
    }
  });
  return { up, down };
}
function flowChip(id, extraTitle, label) {
  const j = jobById(id);
  if (!j) return "";
  const last = j.lastRun;
  const st = !last ? "none" : last.status === "running" ? "run" : last.status !== "success" ? "err" : last.gateFailed || (last.conclusion && last.conclusion.verdict === "fail") ? "warn" : "ok";
  const stText = { none: "尚未运行", run: "运行中", err: "上次失败", warn: "上次完成但判定不通过", ok: "上次成功" }[st];
  const tip = [j.title, stText, extraTitle].filter(Boolean).join(" · ");
  return `<button class="flow-chip st-${st}" type="button" data-jump-job="${esc(id)}" title="${esc(tip)}">${esc(label || j.title)}</button>`;
}
const WHEN_TEXT = { pass: "通过时", fail: "不通过时" };
function jobFlowHTML(job) {
  // 与「参数 / 配置」同款折叠：标题 + 数量 + 一行摘要 + 展开按钮；展开后列出每一项（状态圆点 + 名称 + 原因，点击跳转）
  const { up, down } = flowOf(job);
  const name = (id) => (jobById(id) || {}).title || id;
  const upItems = up.map((u) => ({
    id: u.id,
    tag: u.kind === "optional" ? "可选" : u.kind === "flow" ? "链路" : "必需",
    why: u.kind === "optional" ? `可选输入：${u.why}` : u.why || "前置作业",
  }));
  const downItems = down.map((d) => ({
    id: d.id,
    tag: d.when ? WHEN_TEXT[d.when] : d.curated ? "推荐" : "使用产物",
    why: d.why,
  }));
  const total = upItems.length + downItems.length;
  const sumPart = (arr, emptyText) => (arr.length ? arr.slice(0, 2).map((x) => name(x.id)).join("、") + (arr.length > 2 ? ` 等 ${arr.length} 个` : "") : emptyText);
  const summary = `← ${sumPart(upItems, "起点")}　→ ${sumPart(downItems, "终点")}`;
  if (!total) {
    return `<div class="job-params job-section is-empty" data-section="flow">
      <div class="job-params-head">
        <span class="job-params-title">链路 <span class="job-params-count">0</span></span>
        <span class="job-params-summary">独立作业：没有上游，也没有下游</span>
      </div>
    </div>`;
  }
  const row = (x) =>
    `<div class="flow-item">${flowChip(x.id, x.why)}<span class="flow-tag">${esc(x.tag)}</span><span class="next-why">${esc(x.why || "")}</span></div>`;
  const group = (label, arr, emptyText) =>
    `<div class="flow-group"><div class="flow-k">${label}</div>${arr.length ? arr.map(row).join("") : `<div class="flow-none">${emptyText}</div>`}</div>`;
  const bodyId = `flow-${job.id.replace(/[^\w-]/g, "-")}`;
  const open = Boolean(state.paramsOpen && state.paramsOpen[`${job.id}:flow`]);
  return `<div class="job-params job-section job-flow${open ? " is-open" : ""}" data-params data-section="flow" data-params-job="${esc(job.id)}" data-params-kind="flow" data-flow-count="${total}">
    <div class="job-params-head">
      <span class="job-params-title">链路 <span class="job-params-count">${upItems.length}↑ ${downItems.length}↓</span></span>
      <span class="job-params-summary" title="${esc(summary)}">${esc(summary)}</span>
      <button class="job-params-toggle" type="button" data-params-toggle aria-expanded="${open}" aria-controls="${esc(bodyId)}">${open ? "收起" : `展开 ${total} 项`}</button>
    </div>
    <div class="job-params-body flow-body" data-params-body id="${esc(bodyId)}">
      ${group("上一步", upItems, "起点（无上游）")}
      ${group("下一步", downItems, "链路终点")}
    </div>
  </div>`;
}
// 本次运行的结果 → 推荐的下一步（按 when 过滤）
function runOutcome(run, verdict) {
  if (!run || run.status !== "success") return "fail";
  if (run.gateFailed || verdict === "fail") return "fail";
  return "pass";
}
function nextStepsFor(jobId, outcome, nextActions) {
  const job = jobById(jobId);
  const out = [];
  const seen = new Set();
  (nextActions || []).forEach((a) => {
    if (!a.jobId || seen.has(a.jobId) || !jobById(a.jobId)) return;
    seen.add(a.jobId);
    out.push({ id: a.jobId, why: labelZh(a.reason) || labelZh(a.label), src: "结论建议" });
  });
  if (job) {
    flowOf(job).down.filter((d) => d.curated && (!d.when || d.when === outcome)).forEach((d) => {
      if (seen.has(d.id)) return;
      seen.add(d.id);
      out.push({ id: d.id, why: d.why, src: "链路" });
    });
  }
  return out;
}
function focusJobCard(tries = 0) {
  const id = state.focusJob;
  if (!id) return;
  const el = document.querySelector(`[data-job-card="${CSS.escape(id)}"]`);
  if (!el) {
    // 跨站跳转时卡片要等站点页渲染完才出现：最多重试约 3 秒
    if (tries < 30) setTimeout(() => focusJobCard(tries + 1), 100);
    return;
  }
  state.focusJob = null;
  el.scrollIntoView({ block: "start", behavior: "smooth" });
  el.classList.add("is-focus");
  setTimeout(() => el.classList.remove("is-focus"), 2600);
}
function jumpToJob(id) {
  const j = jobById(id);
  if (!j) return;
  if (typeof closeDrawer === "function") closeDrawer();
  state.focusJob = id;
  // 目标卡片被当前筛选隐藏时，先切回「全部」
  const t = state.stageTrack || "all";
  const visible = t === "all" ? true : t === "main" ? j.track === "ad" : t === "real" ? j.track === "ad" && (j.kind || "real") === "real" : j.track !== "ad";
  if (!visible) state.stageTrack = "all";
  const h = `#/stage/${j.stage}`;
  if (location.hash === h) {
    renderView();
    requestAnimationFrame(focusJobCard);
  } else location.hash = h;
}
document.addEventListener("click", (e) => {
  // 项目编辑按钮
  const editBtn = e.target.closest && e.target.closest("[data-project-edit]");
  if (editBtn && editBtn.dataset.projectEdit) {
    e.preventDefault();
    const projectId = editBtn.dataset.projectEdit;
    const project = state.projectDetail?.project;
    if (!project) return;
    
    // 创建编辑模态框
    const modalHTML = `<div class="modal modal-project-edit" role="dialog" aria-labelledby="modal-project-edit-title">
      <div class="modal-head">
        <h2 id="modal-project-edit-title">编辑项目说明</h2>
        <button class="modal-close" type="button" data-modal-close aria-label="关闭">×</button>
      </div>
      <form data-project-edit-form="${esc(projectId)}" class="modal-body">
        <div class="form-group">
          <label for="project-description">描述（最多 500 字）</label>
          <textarea id="project-description" name="description" maxlength="500" placeholder="简要描述项目目的">${esc(project.description || "")}</textarea>
          <div class="help-text">项目的简要说明，会显示在项目标题下方</div>
        </div>
        <div class="form-group">
          <label for="project-background">背景（最多 1000 字）</label>
          <textarea id="project-background" name="background" maxlength="1000" placeholder="项目背景、数据来源、业务场景等">${esc(project.background || "")}</textarea>
          <div class="help-text">项目的业务背景和数据来源说明</div>
        </div>
        <div class="form-group">
          <label for="project-goal">目标（最多 1000 字）</label>
          <textarea id="project-goal" name="goal" maxlength="1000" placeholder="项目要达成的具体目标、关键指标等">${esc(project.goal || "")}</textarea>
          <div class="help-text">项目的具体业务目标和关键指标</div>
        </div>
        <div class="form-group">
          <label for="project-features">功能作用（最多 1000 字）</label>
          <textarea id="project-features" name="features" maxlength="1000" placeholder="项目的主要功能、闭环流程等">${esc(project.features || "")}</textarea>
          <div class="help-text">项目的主要功能模块和闭环流程</div>
        </div>
        <div class="form-actions">
          <button class="btn btn-quiet" type="button" data-modal-close>取消</button>
          <button class="btn btn-primary" type="submit">保存</button>
        </div>
      </form>
    </div>`;
    
    openModal(modalHTML);
    return;
  }
  
  // 项目编辑表单提交
  const editForm = e.target.closest && e.target.closest("[data-project-edit-form]");
  if (editForm && e.type === "submit") {
    e.preventDefault();
    const projectId = editForm.dataset.projectEditForm;
    const formData = new FormData(editForm);
    const update = {
      description: formData.get("description")?.trim() || "",
      background: formData.get("background")?.trim() || "",
      goal: formData.get("goal")?.trim() || "",
      features: formData.get("features")?.trim() || ""
    };
    
    fetch(`/api/projects/${projectId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(update)
    })
      .then((res) => res.json())
      .then((data) => {
        if (data.ok) {
          // 更新本地状态
          if (state.projectDetail?.project?.id === projectId) {
            Object.assign(state.projectDetail.project, update);
          }
          // 更新项目列表
          const projIndex = state.projects.findIndex(p => p.id === projectId);
          if (projIndex !== -1) {
            Object.assign(state.projects[projIndex], update);
          }
          
          closeModal();
          render();
          showToast("项目说明已更新", "success");
        } else {
          showToast(data.error || "更新失败", "error");
        }
      })
      .catch((err) => {
        console.error("更新项目失败:", err);
        showToast("网络错误，请稍后重试", "error");
      });
    return;
  }
  
  const b = e.target.closest && e.target.closest("[data-jump-job]");
  if (!b || !b.dataset.jumpJob) return;
  e.preventDefault();
  jumpToJob(b.dataset.jumpJob);
});

function jobParamsHTML(job) {
  const params = job.params || [];
  if (!params.length) {
    return `<div class="job-params job-section is-empty" data-section="params">
      <div class="job-params-head">
        <span class="job-params-title">参数 <span class="job-params-count">0</span></span>
        <span class="job-params-summary">无运行参数，直接运行</span>
      </div>
    </div>`;
  }
  const inputs = params
    .map((p) => {
      const tip = p.hint
        ? `<span class="param-tip" data-tip="${esc(p.hint)}" tabindex="0" role="note" aria-label="${esc(p.hint)}">!</span>`
        : "";
      return `<label class="job-param"><span>${esc(p.label || p.key)}${tip}</span>${paramControl(p)}</label>`;
    })
    .join("");
  const bodyId = `params-${job.id.replace(/[^\w-]/g, "-")}`;
  const keys = params.slice(0, 3).map((p) => p.key);
  const summary = params.slice(0, 3).map((p) => `${p.key}=${p.default ?? ""}`).join(" · ");
  const open = Boolean(state.paramsOpen && state.paramsOpen[`${job.id}:params`]);
  return `<div class="job-params job-section${open ? " is-open" : ""}" data-params data-section="params" data-params-job="${esc(job.id)}" data-params-kind="params" data-keys="${esc(JSON.stringify(keys))}">
    <div class="job-params-head">
      <span class="job-params-title">参数 <span class="job-params-count">${params.length}</span></span>
      <span class="job-params-summary" data-params-summary title="${esc(summary)}">${esc(summary)}</span>
      <button class="job-params-toggle" type="button" data-params-toggle aria-expanded="${open}" aria-controls="${esc(bodyId)}">${open ? "收起" : `展开 ${params.length} 项`}</button>
    </div>
    <div class="job-params-body" data-params-body id="${esc(bodyId)}">${inputs}</div>
  </div>`;
}

function jobConfigHTML(job) {
  const opts = job.inputOptions || [];
  if (!opts.length) {
    return `<div class="job-params job-section is-empty" data-section="inputs">
      <div class="job-params-head">
        <span class="job-params-title">配置 <span class="job-params-count">0</span></span>
        <span class="job-params-summary">无输入配置（使用默认/上游版本）</span>
      </div>
    </div>`;
  }
  const items = opts
    .map((o) => {
      const vers = (o.versions || []).map((v) => `<option value="v${v}">v${v}</option>`).join("");
      const latestLabel = o.latest ? `latest（v${o.latest}）` : "latest（无快照，用实时产物）";
      const noneOpt = o.optional ? `<option value="none"${o.defaultLatest ? "" : " selected"}>不使用</option>` : "";
      const latestOpt = `<option value="latest"${o.optional && !o.defaultLatest ? "" : " selected"}>${esc(latestLabel)}</option>`;
      const tipText = o.supersedes ? `选中后取代「${o.supersedes}」` : o.optional ? "可选" : "";
      const hint = tipText
        ? `<span class="param-tip" data-tip="${esc(tipText)}" tabindex="0" role="note" aria-label="${esc(tipText)}">!</span>`
        : "";
      return `<label class="job-input"><span>${esc(o.label)}${hint}</span><select data-input-key="${esc(o.key)}" aria-label="${esc(o.label)}">${noneOpt}${latestOpt}${vers}</select></label>`;
    })
    .join("");
  const bodyId = `inputs-${job.id.replace(/[^\w-]/g, "-")}`;
  const keys = opts.slice(0, 3).map((o) => o.key);
  const summary = opts
    .slice(0, 3)
    .map((o) => `${o.key}=${o.optional && !o.defaultLatest ? "不使用" : o.latest ? "v" + o.latest : "latest"}`)
    .join(" · ");
  const open = Boolean(state.paramsOpen && state.paramsOpen[`${job.id}:inputs`]);
  return `<div class="job-params job-section${open ? " is-open" : ""}" data-params data-section="inputs" data-params-job="${esc(job.id)}" data-params-kind="inputs" data-keys="${esc(JSON.stringify(keys))}">
    <div class="job-params-head">
      <span class="job-params-title">配置 <span class="job-params-count">${opts.length}</span></span>
      <span class="job-params-summary" data-params-summary title="${esc(summary)}">${esc(summary)}</span>
      <button class="job-params-toggle" type="button" data-params-toggle aria-expanded="${open}" aria-controls="${esc(bodyId)}">${open ? "收起" : `展开 ${opts.length} 项`}</button>
    </div>
    <div class="job-params-body" data-params-body id="${esc(bodyId)}">${items}</div>
  </div>`;
}

function jobCardHTML(job, opts = {}) {
  const compact = Boolean(opts.compact);
  const last = job.lastRun;
  const isRunning = job.running;
  const needsTitles = (job.needs || []).map((id) => (state.jobs.find((j) => j.id === id) || {}).title || id);
  const lastLine = last
    ? last.status === "success"
      ? last.gateFailed
        ? `上次运行 ${hhmmss(last.startedAt)} 完成 · 门禁判定不通过 · ${fmtDur(elapsed(last))}`
        : `上次运行 ${hhmmss(last.startedAt)} 成功 · ${fmtDur(elapsed(last))}`
      : last.status === "error"
        ? `上次运行 ${hhmmss(last.startedAt)} 失败${last.exitCode != null ? ` · 退出码 ${last.exitCode}` : " · 已中断"}${last.note ? `（${esc(last.note)}）` : ""}`
        : `正在运行 · ${fmtDur(elapsed(last))}`
    : job.lastRunLabel || "尚未运行";
  const codeEntry = state.code.byJob[job.id] || null;
  const hasConclusion = Boolean(last && last.status !== "running");
  const actions = isRunning
    ? `<div class="job-actions"><button class="btn btn-primary btn-sm" data-open-run="${esc(last.runId)}" type="button">${ICON.log} 查看日志</button><button class="btn btn-danger btn-sm" data-kill-run="${esc(last.runId)}" type="button">${ICON.stop} 停止</button></div>`
    : `<div class="job-actions"><button class="btn btn-primary" data-run-job="${esc(job.id)}" type="button">${ICON.play} 运行</button></div>`;
  const aux = `<div class="job-actions job-actions-aux">
      ${codeEntry ? `<button class="btn btn-quiet btn-sm" data-code-job="${esc(job.id)}" type="button">查看代码</button>` : `<button class="btn btn-quiet btn-sm" type="button" disabled title="该作业没有可查看的代码">无代码</button>`}
      ${hasConclusion ? `<button class="btn btn-quiet btn-sm" data-conclusion-run="${esc(last.runId)}" data-conclusion-job="${esc(job.id)}" type="button">本轮结论</button>` : `<button class="btn btn-quiet btn-sm" type="button" disabled title="运行后自动生成结论">暂无结论</button>`}
      ${last && last.status !== "running" ? `<button class="btn btn-quiet btn-sm" data-run-outputs="${esc(last.runId)}" data-run-output-job="${esc(job.id)}" type="button">查看输出</button>` : `<button class="btn btn-quiet btn-sm" type="button" disabled title="运行完成后查看目录和内容">暂无输出</button>`}
      ${job.id === "quality.dbt" ? `<a class="btn btn-quiet btn-sm" href="#/dbt/${esc((orchOverlay() && state.orch.projectId) || state.currentProjectId)}${orchOverlay() ? `?instance=${esc(orchOverlay().instance.id)}` : ""}" title="查看 / 新增 / 停用 dbt 用例，单独执行并查看用例在实例里的结果">用例管理</a>` : ""}
    </div>`;
  const warn = job.warn ? `<span class="chip chip-run" title="${esc(job.warn)}">注意</span>` : "";
  const needs = needsTitles.length ? `前置：${esc(needsTitles.join("、"))}` : "";
  return `<article class="job${isRunning ? " is-running" : ""}${compact ? " job-compact" : ""}" data-job-card="${esc(job.id)}"${opts.node ? ` data-orch-node="${esc(opts.node)}" data-orch-sig="${esc(orchCardSig(opts.node))}"` : ""}>
    ${opts.strip || ""}
    <div class="job-head">
      ${opts.seq ? `<span class="chip chip-mono orch-seq" title="执行顺序（依赖深度，同层按工作流顺序）">#${String(opts.seq.n).padStart(2, "0")}</span>` : ""}
      <h3 class="job-title" title="${esc(job.title)}">${esc(job.title)}</h3>
      ${job.track ? `<span class="chip chip-track chip-track-${esc(job.track)}">${esc(TRACK_LABEL[job.track] || job.track)}</span>` : ""}
      ${KIND_LABEL[job.kind] ? `<span class="chip chip-kind chip-kind-${esc(job.kind)}" title="${esc(KIND_LABEL[job.kind].tip)}">${esc(KIND_LABEL[job.kind].zh)}</span>` : DEMO_JOBS.has(job.id) ? `<span class="chip chip-run" title="方法演示：用模拟预测讲评测流程，与真实模型评测无关">方法演示</span>` : ""}
      ${warn}
      ${JOB_KP[job.id] ? kpChip(JOB_KP[job.id]) : ""}
    </div>
    ${opts.seq && opts.seq.par.length ? `<div class="orch-par-row" title="工作流依赖图里与本节点互不为祖先或后代的节点：${esc(opts.seq.par.map((x) => String(x).padStart(2, "0")).join("、"))}">与 ${esc(orchRangeLabel(opts.seq.par))} 并排</div>` : ""}
    <p class="job-blurb" title="${esc(job.blurb)}">${esc(job.blurb)}</p>
    <div class="job-meta">${job.timeout ? `<span class="chip chip-mono">上限 ${job.timeout}s</span>` : ""}</div>
    ${jobConfigHTML(job)}
    ${jobParamsHTML(job)}
    ${jobFlowHTML(job)}
    ${actions}
    ${aux}
    <div class="job-last${last && last.status === "error" ? " err-text" : ""}" title="${esc(lastLine)}">${esc(lastLine)}</div>
  </article>`;
}

function stageIOHTML(stageId) {
  const inv = state.inventory || {};
  const inputs = [];
  if (stageId === "collect") {
    (inv.datasets || []).slice(0, 6).forEach((d) => inputs.push({ path: `datasets/data/${d.name}`, val: `${d.files} 个文件 · ${fmtBytes(d.bytes)}` }));
    (inv.inputs || []).forEach((d) => inputs.push({ path: `data/inputs/${d.name}`, val: fmtBytes(d.bytes) }));
  } else if (["quality", "dataset", "train"].includes(stageId)) {
    (inv.inputs || []).forEach((d) => inputs.push({ path: `data/inputs/${d.name}`, val: fmtBytes(d.bytes) }));
    if (stageId === "quality") {
      const frames = (inv.artifacts || []).find((a) => a.name === "frames");
      if (frames) inputs.push({ path: "data/artifacts/frames/", val: `${frames.files} 张帧` });
    }
  } else if (stageId === "clean") {
    const frames = (inv.artifacts || []).find((a) => a.name === "frames");
    if (frames) inputs.push({ path: "data/artifacts/frames/", val: `${frames.files} 张帧` });
  } else if (stageId === "loop") {
    inputs.push({ path: "data/runs/", val: `${state.runs.length} 条运行记录` });
    inputs.push({ path: "data/artifacts/", val: `${(inv.artifacts || []).length} 个产物目录` });
  }
  stageUpstreamInputs(stageId).forEach((u) => inputs.push(u));

  const outputs = [];
  const relevantArtifacts = (inv.artifacts || []).filter((a) =>
    ({
      collect: ["frames"],
      quality: [],
      clean: ["prelabels.jsonl"],
      dataset: ["dataset"],
      train: [],
      sim: [],
      loop: ["monitor-report.json", "monitor-history"],
      storage: [],
    }[stageId] || []).includes(a.name)
  );
  relevantArtifacts.forEach((a) => outputs.push({ path: `data/artifacts/${a.name}`, val: `${a.files} 个文件 · ${fmtBytes(a.bytes)}` }));
  const lastRun = stageRuns(stageId).find((r) => r.status === "success");
  if (lastRun && lastRun.jobId) {
    const job = state.jobs.find((j) => j.id === lastRun.jobId);
    (job?.produces || []).forEach((p) => {
      const rel = p
        .replace(/^.*self-data-close\//, "")
        .replace(/\$\{ARTIFACTS\}/g, "artifacts")
        .replace(/\$\{INPUTS\}/g, "inputs")
        .replace(/\$\{DATACLOSE\}\//g, "dataclose/")
        .replace(/\$\{PROJ\}\//g, "");
      if (outputs.some((o) => o.path === rel || o.path.startsWith(rel))) return;
      outputs.push({ path: rel, val: "由最近一次成功运行产出" });
    });
  }

  const fmtList = (arr, emptyText) =>
    arr.length
      ? `<div class="io-list">${arr
          .map((x) => `<div class="io-item"><span class="io-path">${esc(x.path)}</span><span class="io-val">${esc(x.val)}</span></div>`)
          .join("")}</div>`
      : `<p class="io-empty">${esc(emptyText)}</p>`;

  return `<div class="io-grid">
    <div class="panel"><h3 class="panel-title">输入</h3>${fmtList(inputs, "还没有可用的输入，先回到上一站完成采集或语料生成。")}</div>
    <div class="panel"><h3 class="panel-title">产出</h3>${fmtList(outputs, "本阶段的产物尚未生成。运行上方作业后会自动出现。")}</div>
  </div>`;
}

// ── 湖仓服务入口 · 元数据 · SQL 工作台 ─────────────────────────
const SQL_SAMPLES = [
  { label: "查看目录", sql: "SHOW CATALOGS" },
  { label: "查看命名空间", sql: "SHOW SCHEMAS FROM iceberg" },
  { label: "查看表", sql: "SHOW TABLES FROM iceberg.warehouse" },
  { label: "演示数据", sql: "SELECT * FROM iceberg.warehouse.demo ORDER BY id" },
];

function svcCardHTML(s) {
  const dot = s.status === "up" ? "dot dot-ok" : s.status === "down" ? "dot dot-err" : "dot";
  const entries = (s.entries || [])
    .map((e) => {
      if (e.kind === "open") {
        return `<a class="svc-entry" href="${esc(e.href)}" target="_blank" rel="noreferrer">${esc(e.label)} ↗</a>`;
      }
      if (e.kind === "action") {
        return `<button class="svc-entry" data-svc-action="${esc(e.action)}" type="button">${esc(e.label)}</button>`;
      }
      return `<span class="svc-entry is-info">${esc(e.label)}</span>`;
    })
    .join("");
  const svcKp = { minio: "k-service-minio", "iceberg-rest": "k-service-iceberg", spark: "k-service-spark", trino: "k-service-trino" }[s.id];
  return `<article class="svc-card">
    <div class="svc-head"><span class="${dot}" aria-hidden="true"></span><span class="svc-name">${esc(s.name)}</span><span class="chip">${esc(s.role)}</span>${svcKp ? kpChip(svcKp) : ""}</div>
    <p class="svc-desc">${esc(s.desc)}</p>
    <div class="svc-entries">${entries}</div>
    <p class="svc-note">${esc(s.note)}</p>
  </article>`;
}

function svcSectionHTML() {
  const list = state.services || [];
  if (!list.length) {
    return `<div class="empty"><b>还没有服务入口</b>先运行上方「启动湖仓栈」，入口与实时状态会出现在这里。</div>`;
  }
  return `<div class="svc-grid">${list.map(svcCardHTML).join("")}</div>`;
}

function exploreSectionHTML() {
  const ice = state.iceberg || {};
  const ns = Array.isArray(ice.namespaces) ? ice.namespaces : [];
  const nsBtns = ns
    .map((n) => {
      const name = Array.isArray(n) ? n.join(".") : n.namespace ? (Array.isArray(n.namespace) ? n.namespace.join(".") : n.namespace) : String(n);
      return `<button class="ns-chip${ice.nsSel === name ? " is-on" : ""}" data-ns="${esc(name)}" type="button">${esc(name)}</button>`;
    })
    .join("");
  let tablesHTML = "";
  if (ice.tableError) {
    tablesHTML = `<p class="io-empty">读取表列表失败：${esc(ice.tableError)}</p>`;
  } else if (Array.isArray(ice.tables)) {
    tablesHTML = ice.tables.length
      ? `<div class="io-list">${ice.tables
          .map((t) => {
            const name = Array.isArray(t.name) ? t.name.join(".") : t.name;
            return `<div class="io-item"><span class="io-path">${esc(name)}</span><button class="btn btn-quiet btn-sm" data-query-table="${esc(name)}" type="button">查询此表</button></div>`;
          })
          .join("")}</div>`
      : `<p class="io-empty">该命名空间下还没有表。运行「初始化演示表」，或去 Jupyter 里建表。</p>`;
  } else if (ice.nsSel) {
    tablesHTML = `<p class="io-empty">正在读取表列表…</p>`;
  } else {
    tablesHTML = `<p class="io-empty">选择一个命名空间查看表。</p>`;
  }
  return `<div class="panel">
    <div>${nsBtns ? `<div class="ns-chips">${nsBtns}</div>` : `<p class="io-empty">还没有命名空间。运行「初始化演示表」会创建 warehouse。</p>`}</div>
    <div style="margin-top:var(--sp-3)">${tablesHTML}</div>
  </div>`;
}

function workbenchHTML() {
  const q = state.query || {};
  let resultHTML;
  if (q.loading) {
    resultHTML = `<p class="io-empty">执行中…</p>`;
  } else if (q.error) {
    resultHTML = `<div class="wb-error"><b>查询失败</b><p>${esc(q.error)}</p></div>`;
  } else if (q.result) {
    const cols = (q.result.columns || []).map((c) => c.name);
    const rows = q.result.rows || [];
    if (!cols.length) {
      resultHTML = `<p class="io-empty">执行完成，没有返回列（DDL / DML 已生效）。</p>`;
    } else {
      const shown = rows.slice(0, 200);
      const body = shown
        .map((r) => `<tr>${(r || []).map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(String(v))}</td>`).join("")}</tr>`)
        .join("");
      resultHTML = `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>
        <p class="io-empty">返回 ${rows.length} 行 · 耗时 ${q.result.elapsedMs}ms${rows.length > 200 ? " · 仅显示前 200 行" : ""}</p>`;
    }
  } else {
    resultHTML = `<p class="io-empty">在上面的编辑器写 SQL，点「运行 SQL」或按 Ctrl+Enter。示例：SELECT * FROM iceberg.warehouse.demo。</p>`;
  }
  return `<div class="workbench">
    <div class="wb-samples">
      ${SQL_SAMPLES.map((s) => `<button class="svc-entry" data-sample-sql="${esc(s.sql)}" type="button">${esc(s.label)}</button>`).join("")}
    </div>
    <textarea id="wb-sql" class="wb-editor" spellcheck="false" aria-label="SQL 编辑器">${esc(q.sql || "")}</textarea>
    <div class="wb-actions">
      <button class="btn btn-primary" data-run-query type="button">运行 SQL</button>
      <span class="wb-meta">${q.loading ? "执行中…" : q.result ? `上次返回 ${q.result.rows.length} 行 · ${q.result.elapsedMs}ms` : "Trino 8090 · Ctrl+Enter 执行"}</span>
    </div>
    <div class="wb-result">${resultHTML}</div>
  </div>`;
}

async function loadServices() {
  try {
    const d = await getJSON("/api/services");
    state.services = d.services || [];
  } catch (e) {
    state.services = [];
  }
  renderView();
}

function unwrapList(payload, key) {
  if (Array.isArray(payload)) return payload;
  if (payload && Array.isArray(payload[key])) return payload[key];
  return [];
}

async function loadIceberg() {
  state.iceberg.loading = true;
  try {
    const d = await getJSON("/api/iceberg/namespaces");
    state.iceberg.namespaces = unwrapList(d.namespaces, "namespaces");
  } catch (e) {
    state.iceberg.namespaces = [];
    state.iceberg.tableError = e.message;
  }
  state.iceberg.loading = false;
  renderView();
}

async function loadTables(ns) {
  state.iceberg.nsSel = ns;
  state.iceberg.tables = null;
  state.iceberg.tableError = null;
  renderView();
  try {
    const d = await getJSON(`/api/iceberg/tables?ns=${encodeURIComponent(ns)}`);
    state.iceberg.tables = unwrapList(d.tables, "identifiers");
  } catch (e) {
    state.iceberg.tableError = e.message;
    state.iceberg.tables = null;
  }
  renderView();
}

async function runQuery(sql) {
  const q = state.query;
  q.sql = sql;
  q.loading = true;
  q.error = null;
  renderView();
  try {
    const d = await postJSON("/api/query", { sql });
    if (d.ok) {
      q.result = d;
      q.error = null;
    } else {
      q.result = null;
      q.error = d.error || "查询失败";
    }
  } catch (e) {
    q.result = null;
    q.error = e.message;
  }
  q.loading = false;
  renderView();
}

function viewStage(id) {
  const s = stageById(id);
  if (!s) return viewOverview();
  const c = STAGE_CONTENT[id];
  const track = state.stageTrack || "all";
  const jobs = stageJobs(id).filter((j) =>
    track === "all" ? true : track === "main" ? j.track === "ad" : track === "real" ? j.track === "ad" && (j.kind || "real") === "real" : j.track !== "ad"
  );
  const idx = STAGES.findIndex((x) => x.id === id);
  const prev = STAGES[idx - 1];
  const next = STAGES[idx + 1];
  const running = stageRuns(id).some((r) => r.status === "running");

  return `
  <div class="page-head">
    <div class="kicker"><span>${s.code}</span><span class="kicker-sep">/ ${String(STAGES.length).padStart(2, "0")}</span><span class="kicker-cn">${esc(s.name)}</span></div>
    <h1 class="page-title">${esc(s.name)}</h1>
    <p class="page-lead">${esc(c.purpose)}</p>
  </div>

  <div class="callout"><b>为什么这一站重要</b><span>${esc(c.why)}</span></div>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">运行作业</h2>
      <div class="track-filter">
        ${[["main", "主线"], ["real", "主线·真实链路"], ["ext", "实验室"], ["all", "全部"]]
          .map(([k, label]) => `<button class="btn btn-quiet btn-sm${(state.stageTrack || "all") === k ? " is-active" : ""}" data-track-filter="${k}" type="button">${label}</button>`)
          .join("")}
      </div>
      ${(state.stageTrack || "main") === "ext" ? `<p class="lab-note">实验室：大模型数据、具身、流式与早期演示卡，用于学习路径练习，不进主线、结论默认为探索级。</p>` : ""}
      <span class="section-note">${running ? "有作业正在运行 · 日志在右侧抽屉" : "运行后日志实时输出，失败会标红并可直接定位"}</span>
    </div>
    <div class="job-grid">${jobs.length ? jobs.map(jobCardHTML).join("") : '<div class="empty"><b>本阶段的作业在别处</b>当前阶段没有独立脚本，能力通过编排调度与上下游作业体现。</div>'}</div>
  </section>

  ${
    id === "storage"
      ? `<section class="section">
    <div class="section-head">
      <h2 class="section-title">服务入口 ${kpChip("k-service-minio")}</h2>
      <span class="section-note">启动湖仓栈后从这里进入开发、管理或查询 · 状态来自探针</span>
    </div>
    ${svcSectionHTML()}
  </section>

  <section class="section" id="explore">
    <div class="section-head">
      <h2 class="section-title">元数据浏览 ${kpChip("k-service-iceberg")}</h2>
      <span class="section-note">命名空间 → 表 · 来自 Iceberg REST 8181</span>
    </div>
    ${exploreSectionHTML()}
  </section>

  <section class="section" id="workbench">
    <div class="section-head">
      <h2 class="section-title">SQL 工作台 ${kpChip("k-sql-trino")}</h2>
      <span class="section-note">Trino 8090 · 结果直接在这里看</span>
    </div>
    ${workbenchHTML()}
  </section>`
      : ""
  }

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">本项目资产 ${kpChip("k-data-version")}</h2>
      <span class="section-note">${esc((state.projectDetail && state.projectDetail.project && state.projectDetail.project.name) || "当前项目")} · 本节点产出的数据，按版本归属</span>
    </div>
    ${stageAssetsHTML(id)}
  </section>

  <section class="section">
    <div class="section-head"><h2 class="section-title">输入与产出 ${kpChip("k-data-lineage")}</h2><span class="section-note">数据来自本机环境包，计数为实时盘点</span></div>
    ${stageIOHTML(id)}
  </section>

  <section class="section">
    <div class="section-head"><h2 class="section-title">本阶段最近运行</h2><a class="btn btn-quiet btn-sm" href="#/observe">观测中心 →</a></div>
    ${runsTableHTML(stageRuns(id), 5)}
  </section>

  <section class="section">
    <div class="section-head"><h2 class="section-title">如何验证这一站</h2></div>
    <ol class="verify">${c.verify.map((v, i) => `<li><span class="verify-num">${i + 1}</span><span class="verify-text">${esc(v)}</span></li>`).join("")}</ol>
    <div class="callout"><b>备注</b><span>${esc(c.note)}</span></div>
  </section>

  <div class="section" style="display:flex;gap:var(--sp-2);flex-wrap:wrap">
    ${prev ? `<a class="btn btn-quiet" href="#/stage/${prev.id}">← ${esc(prev.name)}</a>` : ""}
    ${next ? `<a class="btn" href="#/stage/${next.id}">${esc(next.name)} →</a>` : '<a class="btn" href="#/observe">观测中心 →</a>'}
  </div>`;
}

// ── 视图：编排调度 ───────────────────────────────────────────────
function dsStateLabel(st) {
  const map = {
    0: "提交成功", 1: "运行中", 2: "就绪暂停", 3: "就绪停止", 4: "失败", 5: "成功",
    6: "失败", 7: "成功", 8: "需要容错", 9: "已终止", 10: "等待线程", 11: "等待依赖",
    12: "延迟执行", 13: "强制成功", 14: "串行等待", 15: "暂停", 16: "阻塞",
  };
  return map[st] || `状态 ${st}`;
}

function dsStateClass(st) {
  if (st === 5 || st === 7 || st === 13) return "ok";
  if ([1, 0, 6, 10, 11, 14, 16].includes(st)) return st === 1 ? "live" : "idle";
  return "err";
}

function viewOrchestration() {
  const ds = state.ds;
  const sess = ds.session;
  const reachable = sess?.reachable;
  const projects = ds.projects || [];
  const sel = projects.find((p) => p.code === ds.selected);

  const sessionRows = sess
    ? `<div class="ds-rows">
        <div>状态：<strong>${reachable ? "已连接" : "不可达"}</strong></div>
        <div>接口：<strong>${esc(sess.api)}</strong></div>
        <div>控制台：<a href="${esc(sess.ui)}" target="_blank" rel="noreferrer">${esc(sess.ui)}</a></div>
        <div>账号：<strong>${esc(sess.user || "—")}</strong></div>
      </div>`
    : `<p class="panel-note">正在读取调度器状态…</p>`;

  const projectRows = projects.length
    ? projects
        .map(
          (p) => `<button class="project-row${p.code === ds.selected ? " is-active" : ""}" data-select-project="${esc(p.code)}" type="button">
            <span><span class="project-name">${esc(p.name)}</span><br><span class="project-meta">code ${esc(p.code)} · 工作流 ${p.defCount ?? "—"} · 运行中 ${p.instRunningCount ?? 0}</span></span>
            <span class="project-meta">${p.createTime ? esc(p.createTime.slice(0, 10)) : ""}</span>
          </button>`
        )
        .join("")
    : "";

  const defs = (ds.defs || [])
    .map(
      (d) => `<tr>
        <td>${esc(d.name)}</td>
        <td class="mono">${esc(d.code)}</td>
        <td class="num">${d.releaseState ?? "—"}</td>
        <td class="row-actions"><button class="btn btn-quiet btn-sm" data-start-def="${esc(d.code)}" data-def-name="${esc(d.name)}" type="button">启动</button></td>
      </tr>`
    )
    .join("");

  const instances = (ds.instances || [])
    .map((i) => `<tr>
        <td>${esc(i.name || "—")}</td>
        <td><span class="state-label ${dsStateClass(i.state)}">${esc(dsStateLabel(i.state))}</span></td>
        <td class="num">${esc((i.startTime || "").slice(0, 19))}</td>
        <td class="num">${fmtDur(i.duration ? Math.round(i.duration / 1e6) : null)}</td>
      </tr>`)
    .join("");

  return `
  <div class="page-head">
    <div class="kicker"><span>编排与调度</span><span class="kicker-sep">/</span><span class="kicker-cn">DolphinScheduler</span></div>
    <h1 class="page-title">编排调度</h1>
    <p class="page-lead">工作流的定义、启动与实例都在 DolphinScheduler 里。这里直连它的 API：项目与实例实时可查，新建项目、启动工作流一步完成，复杂编排去控制台画。</p>
  </div>

  <div class="ds-grid">
    <div class="ds-card">
      <div class="ds-card-head"><span class="${reachable ? "dot dot-ok" : "dot dot-err"}" aria-hidden="true"></span><span class="ds-card-title">连接状态</span></div>
      ${sessionRows}
      ${reachable ? "" : `<p class="panel-note" style="margin-top:var(--sp-2)">调度器不可达：在 dataclose 目录运行 <b>./start.sh scheduler</b>，UI 起来后点「重新连接」。</p>`}
      <div class="ds-actions">
        <button class="btn btn-sm" data-ds-refresh type="button">重新连接</button>
        <a class="btn btn-sm" href="${esc(sess?.ui || "http://localhost:25333/dolphinscheduler/ui/")}" target="_blank" rel="noreferrer">打开控制台</a>
      </div>
    </div>
    <div class="ds-card">
      <div class="ds-card-head"><span class="dot ${projects.length ? "dot-ok" : ""}" aria-hidden="true"></span><span class="ds-card-title">项目</span></div>
      <form class="inline-form" data-create-project>
        <input name="projectName" placeholder="新项目名称，例如 data-loop-demo" aria-label="新项目名称" required maxlength="32">
        <button class="btn btn-sm btn-primary" type="submit">创建示例项目</button>
      </form>
      <p class="panel-note" style="margin-top:var(--sp-2)">项目用于组织工作流；创建后再去控制台定义任务，或直接用下方「启动」触发已定义的工作流。</p>
      <div style="margin-top:var(--sp-3)">${projects.length ? projectRows : `<div class="empty"><b>还没有项目</b>先创建一个示例项目，把闭环作业登记到调度器里。</div>`}</div>
    </div>
  </div>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">工作流${sel ? "：" + esc(sel.name) : ""}</h2>
      <span class="section-note">${sel ? "启动后实例出现在下方，日志去控制台查看" : "在上方选择或创建一个项目"}</span>
    </div>
    ${
      defs
        ? `<div class="table-wrap"><table class="table"><thead><tr><th>工作流</th><th>code</th><th>发布状态</th><th></th></tr></thead><tbody>${defs}</tbody></table></div>`
        : `<div class="empty"><b>还没有工作流</b>在控制台（${esc(sess?.ui || "25333")}）里创建任务与依赖，保存后回到这里即可启动与查看实例。<br><br><a class="btn btn-sm" href="${esc(sess?.ui || "http://localhost:25333/dolphinscheduler/ui/")}" target="_blank" rel="noreferrer">去控制台创建工作流</a></div>`
    }
  </section>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">运行实例</h2>
      <span class="section-note">${instances ? "最近 20 条" : "当前项目暂无实例"}</span>
    </div>
    ${
      instances
        ? `<div class="table-wrap"><table class="table"><thead><tr><th>实例</th><th>状态</th><th>开始时间</th><th>耗时</th></tr></thead><tbody>${instances}</tbody></table></div>`
        : `<div class="empty"><b>暂无运行实例</b>启动工作流或等待调度触发后，实例与状态会实时出现在这里。</div>`
    }
  </section>`;
}

// ── 视图：观测中心 ───────────────────────────────────────────────
function viewObserve() {
  const svc = state.health?.services || [];
  const filter = state.runFilter;
  const runs = state.runs.filter((r) => (filter === "all" ? true : filter === "running" ? r.status === "running" : r.status === filter));
  const filters = [
    { id: "all", label: "全部" },
    { id: "running", label: "运行中" },
    { id: "success", label: "成功" },
    { id: "error", label: "失败" },
  ];

  const probeRows = svc
    .map(
      (s) => `<tr>
        <td>${esc(s.name)}</td>
        <td><span class="state-label ${s.ok ? "ok" : "err"}"><span class="dot ${s.ok ? "dot-ok" : "dot-err"}"></span>${s.ok ? "在线" : "离线"}</span></td>
        <td class="num">${s.ms != null ? s.ms + "ms" : "—"}</td>
        <td>${esc(s.note || "")}</td>
      </tr>`
    )
    .join("");

  const runRows = runs
    .map((r) => {
      const cls = r.status === "success" ? "ok" : r.status === "error" ? "err" : "live";
      const label = r.status === "success" ? "成功" : r.status === "error" ? "失败" : "运行中";
      const dot = r.status === "running" ? "dot-live" : r.status === "success" ? "dot-ok" : "dot-err";
      const cb = r.conclusion;
      const concl = cb
        ? `${verdictBadge(cb.verdict)}${trustBadge(cb.trust)}${cb.grade === "exploratory" ? `<span class="badge trust-partial" title="生产级认证：该结论未达到「可靠生产链路」标准（如代码未提交、探索级输入、非编排实例），只可用于探索，不能作为发布依据">探索级</span>` : ""} <a class="btn btn-quiet btn-sm" href="#/run/${esc(r.runId)}">报告</a>`
        : `<a class="btn btn-quiet btn-sm" href="#/run/${esc(r.runId)}">结论 →</a>`;
      return `<tr>
        <td class="num">${hhmmss(r.startedAt)}</td>
        <td>${esc(r.jobTitle || r.jobId)}</td>
        <td class="mono">${esc(r.stage)}</td>
        <td><span class="state-label ${cls}"><span class="dot ${dot}"></span>${label}</span></td>
        <td class="num">${fmtDur(elapsed(r))}</td>
        <td class="num">${r.exitCode ?? "—"}</td>
        <td>${concl}</td>
        <td class="row-actions"><button class="btn btn-quiet btn-sm" data-open-run="${esc(r.runId)}" type="button">日志</button></td>
      </tr>`;
    })
    .join("");

  const artRows = state.artifacts
    .slice(0, 80)
    .map(
      (a) => `<div class="artifact-row"><span class="artifact-path">${esc(a.path)}</span><span class="artifact-size">${fmtBytes(a.bytes)}</span><span class="artifact-time">${esc(a.mtime.slice(5, 16).replace("T", " "))}</span></div>`
    )
    .join("");

  return `
  <div class="page-head">
    <div class="kicker"><span>观测</span><span class="kicker-sep">/</span><span class="kicker-cn">服务 · 作业 · 产物</span></div>
    <h1 class="page-title">观测中心</h1>
    <p class="page-lead">探针看服务是否可达，运行表看作业成败与耗时，产物看每一步到底留下了什么。失败运行的日志会标出错误行，点开即可定位。</p>
  </div>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">服务探针</h2>
      <button class="btn btn-quiet btn-sm" data-ds-refresh type="button">${ICON.refresh} 重新探测</button>
    </div>
    ${
      probeRows
        ? `<div class="table-wrap"><table class="table probe-table"><thead><tr><th>服务</th><th>状态</th><th>延迟</th><th>备注</th></tr></thead><tbody>${probeRows}</tbody></table></div>`
        : `<div class="empty"><b>探针还没有结果</b>点击右上角刷新。</div>`
    }
  </section>

  <section class="section">
    <div class="section-head">
      <h2 class="section-title">作业运行</h2>
      <span class="section-note">${runs.length} 条 · 点击日志查看完整输出</span>
    </div>
    <div class="filter-row">${filters
      .map((f) => `<button class="filter-btn${filter === f.id ? " is-on" : ""}" data-filter-run="${f.id}" type="button">${f.label}</button>`)
      .join("")}</div>
    ${
      runRows
        ? `<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>作业</th><th>站点</th><th>状态</th><th>耗时</th><th>退出码</th><th>结论</th><th></th></tr></thead><tbody>${runRows}</tbody></table></div>`
        : `<div class="empty"><b>没有符合条件的运行</b>换个筛选，或去站点页运行一个作业。</div>`
    }
  </section>

  <section class="section">
    <div class="section-head"><h2 class="section-title">产物</h2><span class="section-note">data/artifacts 下的文件，按修改时间倒序</span></div>
    ${artRows ? `<div class="artifact-list">${artRows}</div>` : `<div class="empty"><b>还没有产物</b>运行作业后，抽帧、数据集、报告会出现在 data/artifacts。</div>`}
  </section>`;
}

// ── 视图：关于与自检 ─────────────────────────────────────────────
function viewAbout() {
  const cfg = state.config || {};
  return `
  <div class="page-head">
    <div class="kicker"><span>关于</span><span class="kicker-sep">/</span><span class="kicker-cn">设计说明与自检</span></div>
    <h1 class="page-title">关于与自检</h1>
    <p class="page-lead">这是一个本地控制台：一个页面管住闭环数据的九站，直连本机的 DolphinScheduler 与 dataclose 环境包。设计上只押一个记忆点——左侧那条九站管线。</p>
  </div>

  <div class="about-grid">
    <div class="panel">
      <h2 class="panel-title">系统</h2>
      <dl class="kv">
        <dt>环境包</dt><dd>${esc(cfg.dataclose || "—")}</dd>
        <dt>控制台</dt><dd>http://127.0.0.1:${esc(cfg.port || 8400)}</dd>
        <dt>调度接口</dt><dd>${esc(cfg.ds?.api || "—")}</dd>
        <dt>调度控制台</dt><dd>${esc(cfg.ds?.ui || "—")}</dd>
        <dt>湖仓查询</dt><dd>${esc(cfg.lakehouse?.trino || "—")}</dd>
        <dt>元数据目录</dt><dd>${esc(cfg.lakehouse?.rest || "—")}</dd>
        <dt>Jupyter</dt><dd>${esc(cfg.lakehouse?.jupyter || "—")}</dd>
        <dt>启动命令</dt><dd>node server.js</dd>
      </dl>
      <p class="panel-note" style="margin-top:var(--sp-3)">页面每 15 秒刷新探针与运行；作业日志经服务端实时转发，刷新页面不丢历史（日志落盘在 data/runs/）。</p>
    </div>
    <div class="panel">
      <h2 class="panel-title">设计说明</h2>
      <p class="panel-note">纸面仪表盘：暖纸底、墨色正文、火漆红只做信号。数据用等宽字体与表格式对齐，读起来像仪表读数而不是营销页。</p>
      <div class="swatch-row">
        <span class="swatch"><i style="background:#f3ede0"></i>paper</span>
        <span class="swatch"><i style="background:#221b12"></i>ink</span>
        <span class="swatch"><i style="background:#6d5f4d"></i>muted</span>
        <span class="swatch"><i style="background:#b23a1c"></i>signal</span>
        <span class="swatch"><i style="background:#2e6b43"></i>ok</span>
        <span class="swatch"><i style="background:#a92a1c"></i>err</span>
      </div>
      <p class="panel-note" style="margin-top:var(--sp-3)">字号阶梯 12 / 13 / 14 / 16 / 20 / 28 / 40；正文 16px、行高 1.75；圆角只用 3px 与 6px 两档；间距全部落在 4 的倍数上。</p>
    </div>
  </div>

  <section class="section">
    <div class="section-head"><h2 class="section-title">自检摘要</h2><span class="section-note">实测数值，不是声明</span></div>
    <div class="table-wrap"><table class="table"><thead><tr><th>检查项</th><th>结果</th></tr></thead><tbody>
      <tr><td>正文与纸底对比度</td><td class="mono">14.59:1</td></tr>
      <tr><td>次要文字对比度</td><td class="mono">5.30:1</td></tr>
      <tr><td>强调色与纸底对比度</td><td class="mono">5.12:1</td></tr>
      <tr><td>深色日志面板文字对比度</td><td class="mono">12.88:1</td></tr>
      <tr><td>字体家族数量</td><td class="mono">2（正文栈 + 等宽栈）</td></tr>
      <tr><td>字号阶梯</td><td class="mono">7 级（12–40px）</td></tr>
      <tr><td>响应式档位</td><td class="mono">375 / 768 / 1280</td></tr>
      <tr><td>动效降级</td><td class="mono">prefers-reduced-motion 生效</td></tr>
    </tbody></table></div>
    <div class="callout"><b>记忆点</b><span>左侧「闭环管线」：八个站点常驻，状态来自真实探针与产物；有作业在跑时站点状态点转为信号色脉冲。</span></div>
  </section>

  <section class="section">
    <div class="section-head"><h2 class="section-title">使用提示</h2></div>
    <ol class="verify">
      <li><span class="verify-num">1</span><span class="verify-text">在 dataclose 目录运行 <b>./start.sh scheduler</b> 拉起 DolphinScheduler，UI 在 http://localhost:25333。</span></li>
      <li><span class="verify-num">2</span><span class="verify-text">跑项目脚本前先 <b>source env.sh</b> 激活 Python 与 PySpark 环境；控制台里点「运行」已自动处理。</span></li>
      <li><span class="verify-num">3</span><span class="verify-text">水位下不了或失败，在「观测中心」看退出码与日志；日志按作业落盘在 data/runs/，可下载留档。</span></li>
      <li><span class="verify-num">4</span><span class="verify-text">湖仓栈（MinIO / Trino / Spark）需要 <b>./start.sh lakehouse</b> 才会出现在探针里。</span></li>
    </ol>
  </section>`;
}

// ── 项目与数据台账 ─────────────────────────────────────────────
const KIND_LABELS = {
  images: "图像",
  video: "视频",
  dataset: "数据集",
  parquet: "Parquet",
  jsonl: "JSONL",
  json: "JSON",
  csv: "CSV",
  text: "文本",
  table: "Iceberg 表",
  other: "文件",
  "novel-baseline": "小说基线",
  "novel-ingest": "清洗目录",
  "novel-manifest": "划分清单",
  "novel-table": "小说表格",
  "novel-ledger": "因果账本",
  "novel-cpt": "CPT 语料包",
  "novel-sft": "SFT 样本",
  "novel-gate": "门禁报告",
  "novel-report": "对比报告",
};

function kindLabel(kind) {
  return KIND_LABELS[kind] || kind;
}

async function loadProjects() {
  try {
    const d = await getJSON("/api/projects");
    state.projects = d.projects || [];
  } catch (e) {
    state.projects = [];
  }
  if (!state.projects.some((p) => p.id === state.currentProjectId)) {
    state.currentProjectId = "default";
    localStorage.setItem("sdc.project", "default");
  }
  renderProjectPicker();
  renderView();
}

function renderProjectPicker() {
  const sel = document.getElementById("proj-select");
  if (!sel || !Array.isArray(state.projects)) return;
  sel.innerHTML = state.projects
    .map((p) => `<option value="${esc(p.id)}"${p.id === state.currentProjectId ? " selected" : ""}>${esc(p.name)}</option>`)
    .join("");
}

let projectDetailReq = 0;
async function loadProjectDetail(id) {
  const req = ++projectDetailReq;
  if (!state.projectDetail || !state.projectDetail.project || state.projectDetail.project.id !== id) {
    state.projectDetail = { loading: true };
  }
  renderView();
  try {
    const d = await getJSON(`/api/projects/${encodeURIComponent(id)}`);
    if (req !== projectDetailReq) return; // 后发请求已作废本响应
    state.projectDetail = d;
  } catch (e) {
    if (req !== projectDetailReq) return;
    state.projectDetail = { error: e.message };
  }
  renderView();
}

async function createProject(name, desc) {
  const r = await postJSON("/api/projects", { name, description: desc });
  if (!r.ok) {
    toast(r.error || "创建失败", "err");
    return;
  }
  state.currentProjectId = r.project.id;
  localStorage.setItem("sdc.project", r.project.id);
  await loadProjects();
  await loadProjectDetail(r.project.id);
  toast(`项目「${r.project.name}」已创建，之后的作业与数据归属到它`, "ok");
}

async function editProject(projectId) {
  const pd = state.projectDetail;
  if (!pd || !pd.project) return;
  const p = pd.project;
  
  // 创建对话框
  const dialog = document.createElement("dialog");
  dialog.className = "modal project-edit-modal";
  dialog.innerHTML = `
    <div class="modal-head">
      <h2 class="modal-title">编辑项目说明</h2>
      <button class="btn btn-quiet modal-close" type="button" aria-label="关闭">${ICON.close}</button>
    </div>
    <form class="modal-body" method="dialog">
      <div class="form-field">
        <label for="project-description">描述</label>
        <textarea id="project-description" name="description" placeholder="一句话说明这个项目要做什么（500 字以内）" maxlength="500">${esc(p.description || "")}</textarea>
      </div>
      <div class="form-field">
        <label for="project-background">背景</label>
        <textarea id="project-background" name="background" placeholder="项目背景、业务场景、数据来源（1000 字以内）" maxlength="1000">${esc(p.background || "")}</textarea>
      </div>
      <div class="form-field">
        <label for="project-goal">目标</label>
        <textarea id="project-goal" name="goal" placeholder="要达成的具体目标、量化指标（1000 字以内）" maxlength="1000">${esc(p.goal || "")}</textarea>
      </div>
      <div class="form-field">
        <label for="project-features">功能作用</label>
        <textarea id="project-features" name="features" placeholder="项目包含的功能模块、在闭环中的位置（1000 字以内）" maxlength="1000">${esc(p.features || "")}</textarea>
      </div>
    </form>
    <div class="modal-foot">
      <button class="btn btn-secondary" type="button" data-cancel>取消</button>
      <button class="btn btn-primary" type="button" data-save>保存</button>
    </div>
  `;
  
  document.body.appendChild(dialog);
  dialog.showModal();
  
  const close = () => {
    dialog.close();
    dialog.remove();
  };
  
  dialog.querySelector(".modal-close").addEventListener("click", close);
  dialog.querySelector("[data-cancel]").addEventListener("click", close);
  
  dialog.querySelector("[data-save]").addEventListener("click", async () => {
    const description = dialog.querySelector("#project-description").value.trim();
    const background = dialog.querySelector("#project-background").value.trim();
    const goal = dialog.querySelector("#project-goal").value.trim();
    const features = dialog.querySelector("#project-features").value.trim();
    
    try {
      const r = await patchJSON(`/api/projects/${encodeURIComponent(projectId)}`, {
        description,
        background,
        goal,
        features
      });
      
      if (r.ok) {
        toast("项目说明已更新", "ok");
        // 更新本地状态
        if (state.projectDetail && state.projectDetail.project) {
          state.projectDetail.project.description = description;
          state.projectDetail.project.background = background;
          state.projectDetail.project.goal = goal;
          state.projectDetail.project.features = features;
        }
        close();
        renderView();
      } else {
        toast(r.error || "更新失败", "err");
      }
    } catch (e) {
      toast("更新失败: " + e.message, "err");
    }
  });
  
  // 点击背景关闭
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) {
      close();
    }
  });
}

function projStatsHTML(p) {
  return `<div class="proj-stats"><span>资产 <b>${p.assets}</b></span><span>节点 <b>${p.stageCount}</b>/${STAGES.length}</span><span>版本 <b>v${p.versions}</b></span><span>运行 <b>${p.runs}</b></span></div>`;
}

function viewProjects() {
  const list = state.projects || [];
  const cards = list
    .map(
      (p) => `<a class="proj-card" href="#/data/${esc(p.id)}">
      <div class="proj-card-top"><span class="proj-name">${esc(p.name)}</span>${p.id === state.currentProjectId ? '<span class="chip chip-run">当前项目</span>' : ""}</div>
      <p class="proj-desc">${esc(p.description || "未填写描述")}</p>
      ${projStatsHTML(p)}
      <span class="proj-go">进入台账 →</span>
    </a>`
    )
    .join("");
  return `<div class="page-head">
    <div class="kicker"><span>数据台账</span><span class="kicker-sep">/</span><span class="kicker-cn">项目与数据</span></div>
    <h1 class="page-title">项目与数据</h1>
    <p class="page-lead">每个项目是一条完整的闭环流水线：从采集到回流，每一步产出的数据都归属到具体节点，保留版本，可预览、可查询。作业在当前项目里运行，成功后自动入账。</p>
  </div>
  <section class="section">
    <div class="section-head"><h2 class="section-title">新建项目</h2><span class="section-note">名称必填；可在顶栏切换当前项目</span></div>
    <form class="inline-form" data-create-proj>
      <input name="name" placeholder="项目名称，例如 环视数据闭环" aria-label="项目名称" required maxlength="40">
      <input name="desc" placeholder="一句话说明这个项目要做什么" aria-label="项目描述" maxlength="80">
      <button class="btn btn-primary" type="submit">新建项目</button>
    </form>
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">项目</h2><span class="section-note">${list.length} 个</span></div>
    ${list.length ? `<div class="proj-grid">${cards}</div>` : `<div class="empty"><b>还没有项目</b>先创建一个，把它当作一条完整的闭环流水线。</div>`}
  </section>`;
}


// ── 编排流水线：DS 工作流的节点 = 控制台作业卡片（紧凑版），按依赖从左到右串联，叠加所选实例的节点状态 ──
const ORCH_STATE_LABEL = {
  SUBMITTED_SUCCESS: "已提交", RUNNING_EXECUTION: "运行中", DISPATCH: "派发中", SUCCESS: "成功", FAILURE: "失败",
  STOP: "已停止", KILL: "已终止", PAUSE: "已暂停", NEED_FAULT_TOLERANCE: "容错重跑", DELAY_EXECUTION: "延迟", FORCED_SUCCESS: "强制成功",
};
const ORCH_RUNNING = /RUNNING|SUBMITTED|DISPATCH|DELAY|SERIAL_WAIT|READY/;
function orchClass(st) {
  if (!st) return "is-idle";
  if (/SUCCESS/.test(st)) return "is-ok";
  if (/FAILURE|KILL/.test(st)) return "is-err";
  if (/STOP|PAUSE/.test(st)) return "is-stop";
  if (/FAULT_TOLERANCE/.test(st)) return "is-warn";
  if (ORCH_RUNNING.test(st)) return "is-live";
  return "is-idle";
}
const VERDICT_ZH = { pass: "通过", warn: "关注", fail: "不通过", done: "仅执行", insufficient: "数据不足", pending: "结论中" };
const TRUST_ZH = { trusted: "可信", partial: "部分可信", untrusted: "不可作结论", none: "无数据结论" };
function orchStripHTML(code) {
  const o = state.orch;
  const n = o.data && o.data.nodes ? o.data.nodes[code] : null;
  if (!o.data || !o.data.instance || (o.workflow && o.data.instance.workflow !== o.workflow)) return `<div class="orch-strip is-idle" data-orch-strip="${esc(code)}">未叠加实例 · 卡片显示该作业最近一次运行</div>`;
  if (!n) return `<div class="orch-strip is-idle" data-orch-strip="${esc(code)}">实例 #${esc(o.data.instance.id)}：未执行</div>`;
  const bits = [ORCH_STATE_LABEL[n.state] || n.state];
  if (n.retries > 0) bits.push(`重跑 ${n.retries} 次`);
  // 调度器侧卡住：worker 掉线后节点进入「需容错」或重新提交后迟迟不派发，作业侧没有任何运行
  if (/NEED_FAULT_TOLERANCE/.test(String(n.state)) || (n.state === "SUBMITTED_SUCCESS" && !n.runId && n.retries > 0)) {
    bits.push("调度器卡住：worker 掉线，需在调度器里停止实例后重跑");
  }
  if (n.verdict) bits.push(VERDICT_ZH[n.verdict] || n.verdict);
  if (n.trust) bits.push(TRUST_ZH[n.trust] || n.trust);
  const label = bits.join(" · ");
  return n.runId
    ? `<a class="orch-strip ${orchClass(n.state)}" data-orch-strip="${esc(code)}" href="#/run/${esc(n.runId)}" title="${esc(n.headline || "打开这次运行的报告")}">${esc(label)}</a>`
    : `<div class="orch-strip ${orchClass(n.state)}" data-orch-strip="${esc(code)}">${esc(label)}</div>`;
}
// 叠加实例时，卡片的「上次运行 / 运行·停止 / 本轮结论」都取本实例这个节点的运行，不取该作业全局最近一次
function orchOverlay() {
  const o = state.orch;
  return o.data && o.data.instance && (!o.workflow || o.data.instance.workflow === o.workflow) ? o.data : null;
}
function orchJobView(job, code) {
  const d = orchOverlay();
  const nodeTitle = {
    "novel-sft-b0": "B0 少样本基线（不训练）",
    "novel-sft-b1": "B1 Base → SFT",
    "novel-cpt-train": "CPT 持续预训练",
    "novel-sft-b2": "B2 CPT → SFT",
    "novel-dpo": "B3 on-policy DPO",
  }[code];
  if (!d) return nodeTitle ? Object.assign({}, job, { title: nodeTitle }) : job;
  const n = d.nodes ? d.nodes[code] : null;
  const r = orchNodeRun(n);
  const view = Object.assign({}, job, nodeTitle ? { title: nodeTitle } : {}, { lastRun: r || null, running: Boolean(r && r.status === "running") });
  if (!r) view.lastRunLabel = !n ? `实例 #${d.instance.id}：该节点未执行` : n.runId ? `实例 #${d.instance.id}：运行 ${n.runId} 的记录读取中` : `实例 #${d.instance.id}：调度器状态${ORCH_STATE_LABEL[n.state] || n.state}，还没从节点日志里找到对应的作业运行`;
  return view;
}
// 节点对应的作业运行：服务端带了完整运行信息就用它；只带了 runId（旧服务端）就从运行列表里找，再不行按 runId + 状态拼一个
function orchNodeRun(n) {
  if (!n || !n.runId) return null;
  if (n.run) return n.run;
  const r = (state.runs || []).find((x) => x.runId === n.runId);
  if (r) return r;
  return { runId: n.runId, status: n.runStatus || (/SUCCESS/.test(String(n.state)) ? "success" : /FAIL|KILL|STOP/.test(String(n.state)) ? "error" : "running"), startedAt: n.startTime ? n.startTime.replace(" ", "T") + "+08:00" : null, endedAt: n.endTime ? n.endTime.replace(" ", "T") + "+08:00" : null };
}
function orchCardSig(code) {
  const d = orchOverlay();
  const r = d && d.nodes && orchNodeRun(d.nodes[code]);
  return d ? `${d.instance.id}:${r ? r.runId + ":" + r.status : "-"}` : "none";
}
// 把编号列表压成区间：[2,3,4,5,6,7,9] → "02–07、09"
function orchRangeLabel(nums) {
  const pad = (x) => String(x).padStart(2, "0");
  const out = [];
  let i = 0;
  while (i < nums.length) {
    let j = i;
    while (j + 1 < nums.length && nums[j + 1] === nums[j] + 1) j++;
    out.push(j > i ? `${pad(nums[i])}–${pad(nums[j])}` : pad(nums[i]));
    i = j + 1;
  }
  return out.join("、");
}
// 执行编号：按 DAG 层级（依赖深度）排 1..N，同层保持工作流里的先后。
// 并排：两个节点互不为祖先/后代，即可同时执行，列出对方的编号。
function orchSeqMap(wf) {
  const order = wf.tasks.slice().sort((a, b) => a.level - b.level);
  const pre = {};
  for (const t of wf.tasks) pre[t.code] = [];
  for (const e of wf.edges || []) (pre[e.to] = pre[e.to] || []).push(e.from);
  const ancestors = (c, acc = new Set()) => {
    for (const p of pre[c] || []) if (!acc.has(p)) { acc.add(p); ancestors(p, acc); }
    return acc;
  };
  const anc = {};
  for (const t of wf.tasks) anc[t.code] = ancestors(t.code);
  const out = {};
  order.forEach((t, i) => { out[t.code] = { n: i + 1, par: [] }; });
  for (const a of wf.tasks) {
    for (const b of wf.tasks) {
      if (a.code === b.code || anc[a.code].has(b.code) || anc[b.code].has(a.code)) continue;
      out[a.code].par.push(out[b.code].n);
    }
    out[a.code].par.sort((x, y) => x - y);
  }
  return out;
}
function orchPipelineHTML() {
  const o = state.orch;
  const head = (inner) => `<section class="section" id="orch-section">
    <div class="section-head"><h2 class="section-title">编排流水线</h2><span class="section-note">一键启动完整工作流 · DS 按依赖自动串行 / 并行调度 · 单张卡片「运行」只跑该作业</span></div>${inner}</section>`;
  if (!o.data && o.loading) return head(`<p class="io-empty">正在读取调度器…</p>`);
  if (!o.data) return head(`<p class="io-empty">尚未读取。</p>`);
  const d = o.data;
  if (d.reachable === false) return head(`<div class="empty"><b>调度器不可达</b>${esc(d.error || "")}<br>在 dataclose 目录运行 <code>./start.sh scheduler</code>，起来后刷新本页。</div>`);
  if (!d.workflows || !d.workflows.length) return head(`<div class="empty"><b>本项目还没有已同步的工作流</b>${esc(d.note || "")}
    <p style="margin-top:var(--sp-3)">点击一次后，系统会先把项目绑定的链路同步到 DolphinScheduler，再由调度器按依赖自动完成串行与并行节点。</p>
    <button class="btn btn-primary" data-orch-run="" data-orch-name="项目完整流水线" type="button">${ICON.play} 一键同步并启动完整流水线</button>
    <p class="panel-note" style="margin-top:var(--sp-2)">首次同步只需执行一次；后续点击会直接新起一个 DS 工作流实例。</p>
  </div>`);
  const wf = d.workflows.find((w) => w.code === (o.workflow || d.workflow)) || d.workflows[0];
  const insts = (d.instances || []).filter((x) => x.workflow === wf.code);
  const sel = d.instance && d.instance.workflow === wf.code ? d.instance : null;
  const running = insts.some((x) => ORCH_RUNNING.test(String(x.state)));
  const wfOpts = d.workflows.map((w) => `<option value="${esc(w.code)}"${w.code === wf.code ? " selected" : ""}>${esc(w.name)}${w.release !== "ONLINE" ? "（未上线）" : ""}</option>`).join("");
  const instOpts = [`<option value="">不叠加实例（看各作业最近一次运行）</option>`]
    .concat(insts.map((x) => `<option value="${esc(x.id)}"${sel && String(sel.id) === String(x.id) ? " selected" : ""}>#${esc(x.id)} · ${esc(ORCH_STATE_LABEL[x.state] || x.state)} · ${esc(String(x.startTime || "").slice(5, 16))}</option>`))
    .join("");
  const cols = {};
  for (const t of wf.tasks) (cols[t.level] = cols[t.level] || []).push(t);
  const levels = Object.keys(cols).map(Number).sort((a, b) => a - b);
  const seqs = orchSeqMap(wf);
  const colHTML = levels
    .map((lv, i) => {
      const cards = cols[lv]
        .map((t) => {
          const job = state.jobs.find((j) => j.id === t.jobId);
          if (!job) return `<div class="job job-compact is-missing">节点 ${esc(t.name)}：作业 ${esc(t.jobId)} 不存在</div>`;
          return jobCardHTML(orchJobView(job, t.code), { compact: true, node: t.code, strip: orchStripHTML(t.code), seq: seqs[t.code] });
        })
        .join("");
      return `${i ? `<div class="orch-arrow" aria-hidden="true">→</div>` : ""}<div class="orch-col" data-level="${lv}">${cards}</div>`;
    })
    .join("");
  const instLine = sel
    ? `实例 #${esc(sel.id)} · ${esc(ORCH_STATE_LABEL[sel.state] || sel.state)} · 开始 ${esc(String(sel.startTime || "").slice(5, 19))}${sel.endTime ? " · 结束 " + esc(String(sel.endTime).slice(11, 19)) : ""}`
    : "未叠加实例";
  const uiBase = String(d.ui || "").replace(/\/ui\/?$/, "/ui");
  const dsLink = sel && uiBase ? `${uiBase}/projects/${esc(d.dsProjectCode)}/workflow/instances/${esc(sel.id)}` : uiBase ? `${uiBase}/projects/${esc(d.dsProjectCode)}/workflow-definition` : "";
  return head(`
    <div class="orch-bar">
      <label class="orch-field">工作流 <select data-orch-wf>${wfOpts}</select></label>
      <label class="orch-field">实例 <select data-orch-inst>${instOpts}</select></label>
      <span class="orch-meta" data-orch-meta>${instLine}</span>
      <span class="orch-spacer"></span>
      ${(() => {
        const busy = insts.find((x) => ORCH_RUNNING.test(String(x.state)));
        const btn = `<button class="btn btn-primary btn-sm" data-orch-run="${esc(wf.code)}" data-orch-name="${esc(wf.name)}" type="button"${busy || wf.release !== "ONLINE" ? " disabled" : ""} title="${busy ? `新起一个实例；实例 #${esc(busy.id)} 正在运行，主线节点共用湖仓与训练资源，同一时间只跑一个实例` : wf.release !== "ONLINE" ? "工作流未上线" : "通过调度器新起一个实例，按依赖自动串行或并行执行完整工作流"}">${ICON.play} 一键启动完整流水线</button>`;
        const note = busy ? `<span class="orch-busy">实例 #${esc(busy.id)} 运行中，结束后可新起${!sel || String(sel.id) !== String(busy.id) ? ` · <a href="javascript:void 0" data-orch-goto="${esc(busy.id)}">切到 #${esc(busy.id)}</a>` : ""}</span>` : "";
        return btn + note;
      })()}
      ${dsLink ? `<a class="btn btn-quiet btn-sm" href="${dsLink}" target="_blank" rel="noreferrer">在调度器里打开 ↗</a>` : ""}
    </div>
    ${orchStageNavHTML(wf)}
    <div class="orch-scroller" data-orch-scroller>
      <button class="orch-nav orch-nav-l" type="button" data-orch-step="-1" aria-label="向左滚动一屏">‹</button>
      <div class="orch-flow" role="list" aria-label="${esc(wf.name)} 节点" data-orch-flow>${colHTML}</div>
      <button class="orch-nav orch-nav-r" type="button" data-orch-step="1" aria-label="向右滚动一屏">›</button>
    </div>
    ${pipeSummaryHTML(sel, d, wf)}
    ${pipeHistoryHTML(wf)}`);
}
// ── dbt 用例管理页 #/dbt/<项目>[?instance=N] ─────────────────────────────
async function loadDbtCases(pid, instance, opts = {}) {
  // detail（用例定义/代码）与实例、加载时机无关，非 soft 重置也保留——否则换实例后已展开的行会永远停在「正在读取…」
  if (!opts.soft) state.dbtCases = { pid, instance, loading: true, filter: (state.dbtCases && state.dbtCases.filter) || "all", open: (state.dbtCases && state.dbtCases.open) || null, detail: (state.dbtCases && state.dbtCases.detail) || {} };
  try {
    const q = new URLSearchParams({ project: pid });
    if (instance) q.set("instance", instance);
    const [d, o] = await Promise.all([getJSON(`/api/dbt/cases?${q}`), getJSON(`/api/projects/${encodeURIComponent(pid)}/orchestration?instance=none`).catch(() => null)]);
    if (!state.dbtCases || state.dbtCases.pid !== pid || state.dbtCases.instance !== instance) return;
    Object.assign(state.dbtCases, { loading: false, data: d, instances: (o && o.instances) || [], error: null });
  } catch (e) {
    Object.assign(state.dbtCases, { loading: false, error: e.message });
  }
  renderView();
}
const CASE_ST = { pass: ["通过", "ok"], fail: ["失败", "err"], error: ["出错", "err"], warn: ["告警", "warn"], skipped: ["跳过", "warn"] };
function caseStatusChip(r) {
  if (!r) return `<span class="muted">—</span>`;
  const [zh, cls] = CASE_ST[r.status] || [r.status, ""];
  return `<a class="case-chip ${cls}" href="#/run/${esc(r.runId)}" title="${esc(`${r.node} · ${r.scope} · 用例版本 ${r.version || "—"} · ${fmtDateTime(r.at)}`)}">${esc(zh)}${r.failures ? ` ${esc(r.failures)}` : ""}</a>`;
}
// 用例的可读标签：列级断言名字很长（source_not_null_iceberg_raw_dataset_manifest_image_id），展示为「not_null · image_id」
function caseLabel(c) {
  if (c.kind !== "generic") return c.id;
  const [, tab, col] = ((c.targets || [])[0] || "").split(".");
  return `${tab || ""}${col ? "." + col : ""}  ${c.test || "test"}`;
}
function caseGroupKey(c) {
  if (c.origin === "custom") return "自定义用例";
  if (c.kind === "singular") return "SQL 断言 · 跨表与方法学";
  const sch = ((c.targets || [])[0] || "").split(".")[0];
  return { iceberg_raw: "列级断言 · raw 数据集表", iceberg_staging: "列级断言 · staging 聚合表", iceberg_marts: "列级断言 · marts 闭环表" }[sch] || "列级断言";
}
const CASE_DOT = { pass: "ok", fail: "err", error: "err", warn: "warn", skipped: "warn" };
function caseDot(r, label) {
  if (!r) return `<span class="cdot is-none" title="${esc(label)}：本实例没有这条用例的记录"></span>`;
  const [zh] = CASE_ST[r.status] || [r.status];
  return `<a class="cdot is-${CASE_DOT[r.status] || "none"}" href="#/run/${esc(r.runId)}" title="${esc(`${label}：${zh}${r.failures ? `（${r.failures} 行违规）` : ""} · ${r.scope} · 用例版本 ${r.version || "—"} · ${fmtDateTime(r.at)}`)}"></a>`;
}
function viewDbtCases(pid, instance) {
  const st = state.dbtCases;
  const back = `<p class="crumb"><a href="#/stage/storage">← 存储与湖仓</a>${instance ? ` · <a href="#/data/${esc(pid)}">编排流水线</a>` : ""}</p>`;
  if (!st || st.loading) return `<div class="dbtc">${back}<h1 class="page-title">dbt 用例</h1><p class="empty-hint">正在读取用例目录…</p></div>`;
  if (st.error) return `<div class="dbtc">${back}<h1 class="page-title">dbt 用例</h1><div class="error-board"><p>${esc(st.error)}</p></div></div>`;
  const d = st.data;
  const gateNodes = d.gateNodes && d.gateNodes.length ? d.gateNodes : [...new Set(d.cases.flatMap((c) => c.runs.filter((r) => r.mode === "gate").map((r) => r.node)))].map((n) => ({ name: n, perCase: true }));
  const latest = (c) => c.runs[0];
  const failing = d.cases.filter((c) => latest(c) && /fail|error/.test(latest(c).status));
  const f = st.filter || "all";
  const shown = d.cases.filter((c) => f === "all" || (f === "fail" ? failing.includes(c) : f === "custom" ? c.origin === "custom" : f === "disabled" ? !c.enabled : f === "stale" ? c.stale : true));
  // 头部结论：用一句话说清本实例的门禁状态（最显眼的元素）
  const perNode = gateNodes.map((g) => {
    if (g.perCase === false) return { g, text: "只有汇总结果（升级前运行）" };
    const rs = d.cases.map((c) => c.runs.find((r) => r.mode === "gate" && r.node === g.name)).filter(Boolean);
    if (!rs.length) return { g, text: "未执行" };
    const bad = rs.filter((r) => /fail|error/.test(r.status)).length;
    return { g, bad, text: bad ? `${bad} 条失败` : `${rs.length} 条全部通过` };
  });
  const anyBad = failing.length > 0;
  const headline = instance
    ? anyBad ? `实例 #${instance}：${failing.length} 条用例最近一次执行失败` : `实例 #${instance}：门禁用例没有失败`
    : anyBad ? `${failing.length} 条用例最近一次执行失败` : "最近的门禁用例没有失败";
  const instOpts = [`<option value="">不限实例</option>`].concat((st.instances || []).map((x) => `<option value="${esc(x.id)}"${String(x.id) === String(instance) ? " selected" : ""}>#${esc(x.id)} · ${esc(ORCH_STATE_LABEL[x.state] || x.state)} · ${esc(String(x.startTime || "").slice(5, 16))}</option>`)).join("");
  const counts = { all: d.cases.length, fail: failing.length, custom: d.cases.filter((c) => c.origin === "custom").length, disabled: d.cases.filter((c) => !c.enabled).length, stale: d.cases.filter((c) => c.stale).length };
  const seg = [["all", "全部"], ["fail", "失败"], ["custom", "自定义"], ["disabled", "已停用"], ["stale", "用例已变更"]]
    .filter(([k]) => k === "all" || counts[k] > 0 || k === f)
    .map(([k, l]) => `<button type="button" class="seg${f === k ? " is-on" : ""}" data-case-filter="${k}">${l}<span>${counts[k]}</span></button>`).join("");
  // 分组：按检查对象（表）分组，组内按名字排序
  const groups = new Map();
  for (const c of shown) {
    const k = caseGroupKey(c);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  const RANK = ["自定义用例", "SQL 断言 · 跨表与方法学", "列级断言 · raw 数据集表", "列级断言 · staging 聚合表", "列级断言 · marts 闭环表"];
  const order = [...groups.keys()].sort((a, b) => (RANK.indexOf(a) + 1 || 99) - (RANK.indexOf(b) + 1 || 99));
  const detail = st.detail || {};
  const rowHTML = (c) => {
    const single = c.runs.find((r) => r.mode === "single");
    const open = st.open === c.id;
    const dots = gateNodes.map((g) => (g.perCase === false ? `<span class="cdot is-legacy" title="${esc(g.name)}：升级前运行，只有汇总结果"></span>` : caseDot(c.runs.find((r) => r.mode === "gate" && r.node === g.name), g.name))).join("")
      + `<span class="cdot-sep"></span>` + caseDot(single, "单独执行");
    const scope = c.scoped === null ? "" : c.scoped ? `<span class="tag">按版本</span>` : `<span class="tag is-warn" title="检查的是带版本的表，但没有限定版本">全量</span>`;
    const dt = detail[c.id];
    return `<li class="crow${c.enabled ? "" : " is-off"}${open ? " is-open" : ""}" data-search="${esc((c.id + " " + (c.doc || "") + " " + (c.targets || []).join(" ")).toLowerCase())}">
      <button type="button" class="crow-main" data-case-open="${esc(c.id)}" aria-expanded="${open}">
        <span class="crow-name"><code title="${esc(c.id)}">${esc(caseLabel(c))}</code>${c.origin === "custom" ? `<span class="tag is-custom">自定义</span>` : ""}${scope}${c.enabled ? "" : `<span class="tag is-off">已停用</span>`}${c.stale ? `<span class="tag is-warn" title="本实例的执行记录用的是旧版用例">已变更</span>` : ""}</span>
        <span class="crow-doc">${esc((c.doc || "").split("\n")[0])}</span>
      </button>
      <span class="crow-dots" aria-label="门禁节点与单独执行结果">${dots}</span>
      <span class="crow-ops">
        <button class="btn btn-quiet btn-xs" type="button" data-case-run="${esc(c.id)}"${d.runningCase ? " disabled" : ""}>执行</button>
        ${c.origin === "custom" && d.devMode ? `<button class="btn btn-quiet btn-xs" type="button" data-case-toggle="${esc(c.id)}" data-enable="${c.enabled ? "0" : "1"}">${c.enabled ? "停用" : "启用"}</button>` : ""}
      </span>
      ${open ? `<div class="crow-detail">${dt && dt.error ? `<div class="error-board"><p>详情读取失败：${esc(dt.error)}</p><button class="btn btn-quiet btn-xs" type="button" data-case-retry="${esc(c.id)}">重试</button></div>` : dt ? caseDetailHTML(dt, c, gateNodes) : `<p class="muted">正在读取…</p>`}</div>` : ""}
    </li>`;
  };
  const groupsHTML = order.map((k) => {
    const list = groups.get(k).sort((a, b) => caseLabel(a).localeCompare(caseLabel(b)));
    const bad = list.filter((c) => failing.includes(c)).length;
    return `<section class="cgroup"><h3><span>${esc(k)}</span><span class="cgroup-n">${list.length} 条${bad ? ` · <b class="err-text">${bad} 失败</b>` : ""}</span></h3><ul>${list.map(rowHTML).join("")}</ul></section>`;
  }).join("");
  const legend = gateNodes.map((g) => `<span>${esc(g.name)}</span>`).join("") + `<span>单独执行</span>`;
  return `<div class="dbtc">${back}
    <header class="dbtc-head">
      <h1 class="${anyBad ? "is-bad" : ""}">${esc(headline)}</h1>
      <p class="dbtc-sub">${d.cases.length} 条用例 · 用例集版本 <code>${esc(d.suiteVersion)}</code>${perNode.length ? " · " + perNode.map((x) => `${esc(x.g.name)} <span class="${x.bad ? "err-text" : ""}">${esc(x.text)}</span>`).join(" · ") : ""}</p>
    </header>
    <div class="dbtc-bar">
      <select class="input" data-case-inst aria-label="实例">${instOpts}</select>
      <div class="segs" role="tablist">${seg}</div>
      <input class="input dbtc-q" type="search" placeholder="搜用例名、说明或表" data-case-q value="${esc(st.q || "")}">
      <span class="orch-spacer"></span>
      ${d.alwaysEdit ? "" : d.devMode
        ? `<span class="edit-on" title="30 分钟后自动关闭">编辑中 · ${esc(new Date(d.editUntil).toLocaleTimeString("zh-CN", { hour12: false }).slice(0, 5))} 前</span><button class="btn btn-quiet btn-sm" type="button" data-case-edit="0">结束编辑</button>`
        : `<button class="btn btn-quiet btn-sm" type="button" data-case-edit="1">开启编辑</button>`}
      <button class="btn btn-primary btn-sm" type="button" data-case-new${d.devMode ? "" : " disabled title=\"先点「开启编辑」\""}>新增用例</button>
    </div>
    ${d.runningCase ? `<p class="dbtc-running">一条用例正在执行 · <a href="#/run/${esc(d.runningCase)}">看日志</a></p>` : ""}
    <div class="dbtc-legend"><span class="muted">每行右侧的点，从左到右：</span>${legend}<span class="cdot is-ok"></span>通过<span class="cdot is-err"></span>失败<span class="cdot is-none"></span>无记录</div>
    ${groupsHTML || `<p class="empty-hint">没有符合条件的用例。</p>`}
    <p class="dbtc-foot">内置用例只能看、不能停。自定义用例停用要写原因，记在 <code>dbt/case_state.json</code>，门禁报告会逐条列出。单独执行是探索级，不替代门禁。新增用例写到 <code>dbt/tests/custom/</code>，提交 git 前跑出的门禁是探索级。</p>
  </div>`;
}
function caseDetailHTML(c, meta, gateNodes) {
  const runs = meta.runs || [];
  return `<div class="cdet-meta"><span><code>${esc(c.id)}</code></span><span>${esc(c.path)}</span><span>版本 <code>${esc(c.version)}</code></span><span>检查 ${esc((c.targets || []).join("、") || "—")}</span></div>
    ${c.doc ? `<p class="cdet-doc">${esc(c.doc)}</p>` : ""}
    <div class="cdet-grid">
      <div><h4>${c.kind === "singular" ? "SQL" : "定义（sources.yml）"}</h4><pre class="cdet-code">${esc(c.code)}</pre>
        ${c.compiled ? `<details><summary>编译后在 Trino 上执行的 SQL</summary><pre class="cdet-code">${esc(c.compiled)}</pre></details>` : ""}</div>
      <div><h4>执行记录</h4>${runs.length ? `<ol class="cdet-runs">${runs.map((r) => `<li><span class="cdot is-${CASE_DOT[r.status] || "none"}"></span><b>${esc((CASE_ST[r.status] || [r.status])[0])}</b>${r.failures ? ` · ${esc(r.failures)} 行违规` : ""}<span class="muted"> ${esc(r.node)} · ${esc(r.scope)} · ${esc(fmtDateTime(r.at))}</span>${r.version && r.version !== c.version ? ` <span class="tag is-warn">旧版用例</span>` : ""} <a href="#/run/${esc(r.runId)}">日志</a></li>`).join("")}</ol>` : `<p class="muted">本实例还没有这条用例的执行记录。</p>`}</div>
    </div>`;
}
async function openDbtCase(id, force) {
  const st = state.dbtCases;
  // force=true：换实例 / 重进页面后恢复展开（st.open 已等于 id，不能再按 toggle 逻辑关掉）
  st.open = force ? id : (st.open === id ? null : id);
  st.detail = st.detail || {};
  // 上次读取失败的不缓存：清掉占位，这次展开重新拉取
  if (st.detail[id] && st.detail[id].error) delete st.detail[id];
  renderView();
  if (!st.open || st.detail[id]) return;
  try {
    const { case: c } = await getJSON(`/api/dbt/cases/${encodeURIComponent(id)}`);
    st.detail[id] = c;
  } catch (e) {
    // 只存错误占位（带 error 标记），渲染成「重试」按钮，不把错误文本塞进 SQL 代码块
    st.detail[id] = { id, error: e.message };
  }
  if (st.open === id) renderView();
}
async function runDbtCase(id) {
  const st = state.dbtCases;
  const inputs = st.instance ? { dataset: "pinned" } : {};
  try {
    const body = { projectId: st.pid, case: id, scope: "version", inputs };
    if (st.instance) body.orch = { instance: st.instance, source: "用例管理" };
    const r = await postJSON(`/api/jobs/quality.dbt-case/run`, body);
    toast(`已开始执行 ${id}${st.instance ? `（实例 #${st.instance} 的数据版本）` : ""}`, "ok");
    // 轮询兜底：最多 100 次（约 5 分钟）；运行记录查不到（服务重启/被清理）也不会永久轮询
    let tries = 0;
    const poll = setInterval(async () => {
      if (++tries > 100) { clearInterval(poll); toast("执行状态轮询超时，请手动刷新查看结果", "warn"); return; }
      const d = await getJSON(`/api/runs/${r.run.runId}`).catch(() => null);
      if (!d || !d.run) return;
      if (d.run.status !== "running") {
        clearInterval(poll);
        if (st.detail) delete st.detail[id]; // 清掉旧详情缓存：重新展开能看到这次执行
        loadDbtCases(st.pid, st.instance, { soft: true });
      }
    }, 3000);
    loadDbtCases(st.pid, st.instance, { soft: true });
  } catch (e) {
    toast("执行失败：" + e.message, "err");
  }
}
async function toggleDbtCase(id, enable) {
  let reason = "";
  if (!enable) {
    const ok = await openDialog({ title: `停用用例 ${id}`, body: `<p>停用后，下一次门禁不再执行这条自定义用例，门禁报告会逐条列出停用项。必须写明原因：</p><textarea class="input" id="case-reason" rows="3" style="width:100%" placeholder="例如：阈值待产品确认，先停用观察"></textarea>`, confirmText: "停用", danger: true });
    if (!ok) return;
    reason = (document.getElementById("case-reason") || {}).value || "";
  }
  try {
    const r = await postJSON(`/api/dbt/cases/${encodeURIComponent(id)}/toggle`, { enable, reason });
    toast(r.note || "已更新", "ok");
    loadDbtCases(state.dbtCases.pid, state.dbtCases.instance, { soft: true });
  } catch (e) {
    toast(e.message, "err");
  }
}
async function newDbtCase() {
  const st = state.dbtCases;
  const ok = await openDialog({
    title: "新增 dbt 用例（SQL 断言）",
    body: `<p class="muted">返回的每一行 = 一条违规；没有行 = 通过。必须用 <code>{{ source('schema','table') }}</code> 引用表；建议保留 <code>where {{ version_scope() }}</code>，让断言只检查本次门禁的数据版本。保存前会在${st.instance ? `实例 #${esc(st.instance)} 的数据版本` : "最新数据版本"}上试跑一次：编译或执行出错会自动撤回。</p>
      <label class="orch-field">用例名 <input class="input" id="case-name" value="custom_" style="width:280px"></label>
      <textarea class="input code-input" id="case-sql" rows="14" spellcheck="false" style="width:100%">${esc(st.data.template)}</textarea>`,
    confirmText: "校验并试跑",
  });
  if (!ok) return;
  const name = document.getElementById("case-name") ? document.getElementById("case-name").value : "";
  const sql = document.getElementById("case-sql") ? document.getElementById("case-sql").value : "";
  try {
    const r = await postJSON(`/api/dbt/cases`, { projectId: st.pid, name: name.trim(), sql, instance: st.instance });
    if (!r.ok) return toast("校验没通过：" + (r.errors || []).join("；"), "err");
    toast("已开始试跑：完成后自动保存（出错会撤回）", "ok");
    // 轮询兜底：最多 100 次（约 5 分钟），运行记录丢失时也不会永久轮询
    let tries = 0;
    const poll = setInterval(async () => {
      if (++tries > 100) { clearInterval(poll); toast("试跑状态轮询超时，请手动刷新确认用例是否保存", "warn"); return; }
      const d = await getJSON(`/api/runs/${r.runId}`).catch(() => null);
      if (!d || !d.run) return;
      if (d.run.status !== "running") {
        clearInterval(poll);
        const kept = d.run.dryRunCase && d.run.dryRunCase.kept;
        toast(kept ? `用例 ${name} 已保存（记得提交 git）` : `试跑没有成功执行，已撤回 ${name}：看运行日志`, kept ? "ok" : "err");
        loadDbtCases(st.pid, st.instance, { soft: true });
      }
    }, 3000);
  } catch (e) {
    toast(e.message, "err");
  }
}
function bindDbtCases(root) {
  const st = state.dbtCases;
  if (!st || !root.querySelector(".dbtc")) return;
  root.querySelectorAll("[data-case-filter]").forEach((b) => b.addEventListener("click", () => { st.filter = b.dataset.caseFilter; renderView(); }));
  root.querySelectorAll("[data-case-open]").forEach((b) => b.addEventListener("click", () => openDbtCase(b.dataset.caseOpen)));
  root.querySelectorAll("[data-case-retry]").forEach((b) => b.addEventListener("click", () => openDbtCase(b.dataset.caseRetry, true)));
  root.querySelectorAll("[data-case-run]").forEach((b) => b.addEventListener("click", () => runDbtCase(b.dataset.caseRun)));
  root.querySelectorAll("[data-case-toggle]").forEach((b) => b.addEventListener("click", () => toggleDbtCase(b.dataset.caseToggle, b.dataset.enable === "1")));
  root.querySelectorAll("[data-case-edit]").forEach((b) =>
    b.addEventListener("click", async () => {
      const on = b.dataset.caseEdit === "1";
      if (on && !(await openDialog({ title: "开启用例编辑", body: "<p>开启后 30 分钟内可以新增、停用、启用<b>自定义</b>用例（内置用例始终禁止停用），每次操作记入 <code>data/dbt_case_audit.log</code>。</p><p class=\"muted\">改动写进 dbt/ 目录：提交 git 之前，跑出的门禁按「代码未提交」判为探索级。</p>", confirmText: "开启" }))) return;
      try {
        await postJSON("/api/dbt/cases/edit-mode", { on });
        loadDbtCases(st.pid, st.instance, { soft: true });
      } catch (e) {
        toast(e.message, "err");
      }
    })
  );
  const nb = root.querySelector("[data-case-new]");
  if (nb) nb.addEventListener("click", newDbtCase);
  const sel = root.querySelector("[data-case-inst]");
  if (sel) sel.addEventListener("change", () => { location.hash = `#/dbt/${st.pid}${sel.value ? `?instance=${sel.value}` : ""}`; });
  const q = root.querySelector("[data-case-q]");
  if (q) {
    const apply = () => {
      st.q = q.value;
      const k = q.value.trim().toLowerCase();
      root.querySelectorAll(".crow").forEach((li) => (li.hidden = Boolean(k) && !li.dataset.search.includes(k)));
      root.querySelectorAll(".cgroup").forEach((g) => (g.hidden = ![...g.querySelectorAll(".crow")].some((li) => !li.hidden)));
    };
    q.addEventListener("input", apply);
    if (st.q) apply();
  }
  // 换实例 / 重进页面后恢复展开：st.open 还在但详情可能没拉过（非 soft 重置现在保留缓存，缺了才补拉）
  if (st.open && root.querySelector(".crow.is-open") && !st.detail[st.open]) openDbtCase(st.open, true);
  // 编辑窗口倒计时：到点自动 soft 刷新，让「编辑中 · xx:xx 前」和按钮状态如实过期，而不是残留到下一次手动刷新
  const d = st.data || {};
  if (d.devMode && d.editUntil && !d.alwaysEdit) {
    const wait = d.editUntil - Date.now() + 800;
    if (!st._editTimer && wait > 0 && wait < 31 * 60 * 1000) st._editTimer = setTimeout(() => { st._editTimer = null; loadDbtCases(st.pid, st.instance, { soft: true }); }, wait);
  }
}
// 阶段导航：按节点作业归类，点击滚到该阶段第一张卡片
const ORCH_STAGES = [
  ["数据准备", ["lakehouse.ingest", "quality.dbt", "lakehouse.read", "mine.hard", "dataset.extend", "dataset.extend-rand"]],
  ["训练", ["train.yolo-ft"]],
  ["评测", ["eval.coco-map", "eval.slices", "eval.shift"]],
  ["闭环决策", ["loop.badcase-ledger", "loop.requirement", "eval.regression", "loop.rounds", "release.promote"]],
  ["入湖与报告", ["lakehouse.loop", "pipeline.report"]],
  ["Grokking", ["grok.gen-algo", "grok.train", "grok.curve", "grok.sweep"]],
  ["算术涌现", ["arith.gen", "arith.train", "arith.curve"]],
  // 小说长程状态追踪：节点多、名字长，编排页按这一组做跳转（第一个节点是 n6 配比）
  ["小说状态追踪", ["novel.cpt-mix", "novel.sft-build", "novel.gate", "novel.cpt-train", "novel.sft", "novel.dpo", "novel.compare"]],
];
function orchStageNavHTML(wf) {
  const byLevel = wf.tasks.slice().sort((a, b) => a.level - b.level);
  const seen = new Set();
  const items = [];
  for (const [title, jobs] of ORCH_STAGES) {
    // quality.dbt 出现两次：第一次归数据准备，之后的归入湖
    const t = byLevel.find((x) => jobs.includes(x.jobId) && !seen.has(x.code));
    if (!t) continue;
    byLevel.filter((x) => jobs.includes(x.jobId) && (x.jobId !== "quality.dbt" || title === "数据准备")).forEach((x) => seen.add(x.code));
    items.push(`<button type="button" class="orch-stage-btn" data-orch-goto-node="${esc(t.code)}">${esc(title)}</button>`);
  }
  return items.length ? `<div class="orch-stage-nav" role="tablist" aria-label="按阶段跳转">${items.join('<span aria-hidden="true">›</span>')}</div>` : "";
}
// 触控板横向滑动：滚到尽头后继续往外的横向手势不能交给浏览器（否则触发前进 / 后退）
function bindOrchScroller(root) {
  root.querySelectorAll("[data-orch-scroller]").forEach((box) => {
    const flow = box.querySelector("[data-orch-flow]");
    if (!flow || flow.dataset.bound) return;
    flow.dataset.bound = "1";
    const sync = () => {
      const max = flow.scrollWidth - flow.clientWidth - 1;
      box.classList.toggle("at-start", flow.scrollLeft <= 1);
      box.classList.toggle("at-end", flow.scrollLeft >= max);
      box.classList.toggle("no-overflow", max <= 0);
    };
    flow.addEventListener("scroll", sync, { passive: true });
    // Safari 对 overscroll-behavior 支持不完整：在边界处吃掉继续往外的横向滚动
    flow.addEventListener(
      "wheel",
      (e) => {
        if (Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return; // 竖向滚动照常交给页面
        const max = flow.scrollWidth - flow.clientWidth;
        if ((e.deltaX < 0 && flow.scrollLeft <= 0) || (e.deltaX > 0 && flow.scrollLeft >= max - 1)) e.preventDefault();
      },
      { passive: false }
    );
    box.querySelectorAll("[data-orch-step]").forEach((b) =>
      b.addEventListener("click", () => flow.scrollBy({ left: Number(b.dataset.orchStep) * flow.clientWidth * 0.85, behavior: "smooth" }))
    );
    sync();
    requestAnimationFrame(sync);
  });
  root.querySelectorAll("[data-orch-goto-node]").forEach((b) =>
    b.addEventListener("click", () => {
      const card = root.querySelector(`[data-orch-node="${b.dataset.orchGotoNode}"]`);
      const flow = card && card.closest("[data-orch-flow]");
      if (!card || !flow) return;
      const col = card.closest(".orch-col") || card;
      flow.scrollTo({ left: col.offsetLeft - flow.offsetLeft - 8, behavior: "smooth" });
      card.classList.add("is-flash");
      setTimeout(() => card.classList.remove("is-flash"), 1200);
    })
  );
}
const PIPE_VERDICT = { pass: { cls: "is-ok", zh: "通过" }, warn: { cls: "is-warn", zh: "完成·需关注" }, fail: { cls: "is-err", zh: "失败" } };
function pipeVerdictHTML(v) {
  const m = PIPE_VERDICT[v] || { cls: "is-idle", zh: v || "—" };
  return `<span class="pipe-verdict ${m.cls}">${esc(m.zh)}</span>`;
}
function pipeSummaryHTML(sel, d, wf) {
  const pid = state.orch.projectId;
  if (!sel) {
    const list = (state.pipeReports && state.pipeReports.list) || [];
    const rp = wf ? list.find((r) => !r.supersededBy && (r.workflow === wf.name || r.workflowCode === wf.code)) : null;
    if (!rp) return "";
    return `<div class="pipe-sum" data-pipe-sum><span class="pipe-sum-title">流水线总报告</span>${pipeVerdictHTML(rp.verdict)}<span class="pipe-sum-head">${esc(rp.headline || "")}</span>
       <a class="btn btn-primary btn-sm" href="#/pipeline/${esc(pid)}/${esc(rp.version)}">打开总报告 v${esc(rp.version)}</a></div>`;
  }
  const rp = d.report;
  const body = rp
    ? `${pipeVerdictHTML(rp.verdict)}<span class="pipe-sum-head">${esc(rp.headline || "")}</span>
       <span class="pipe-sum-kpis"><b>${esc(rp.counts ? `${rp.counts.ok}/${rp.counts.total}` : "—")}</b> 节点成功 · Δ <b>${esc(rp.delta != null ? rp.delta : "—")}</b> · 门禁 <b>${rp.gatePassed == null ? "—" : rp.gatePassed ? "通过" : "不通过"}</b> · 可信度问题 <b>${esc(rp.warnings)}</b></span>
       <a class="btn btn-primary btn-sm" href="#/pipeline/${esc(pid)}/${esc(rp.version)}">打开总报告 v${esc(rp.version)}</a>`
    : d.reportRunning
      ? `<span class="pipe-verdict is-live">生成中</span><span class="pipe-sum-head">实例 #${esc(sel.id)} 的总报告正在生成…</span><a class="btn btn-quiet btn-sm" href="#/run/${esc(d.reportRunning)}">看运行</a>`
      : ORCH_RUNNING.test(String(sel.state))
        ? `<span class="pipe-verdict is-idle">未生成</span><span class="pipe-sum-head">实例还在运行，跑完后自动生成总报告（中途失败也会补一份）。</span>`
        : `<span class="pipe-verdict is-idle">未生成</span><span class="pipe-sum-head">实例 #${esc(sel.id)} 还没有总报告。</span><button class="btn btn-quiet btn-sm" type="button" data-pipe-gen="${esc(sel.id)}">生成总报告</button>`;
  return `<div class="pipe-sum" data-pipe-sum>${`<span class="pipe-sum-title">流水线总报告 · 实例 #${esc(sel.id)}</span>`}${body}</div>`;
}
function pipeHistoryHTML(wf) {
  const st = state.pipeReports;
  const pid = state.orch.projectId;
  if (st.projectId !== pid || (!st.list && !st.loading)) {
    setTimeout(() => loadPipeReports(pid), 0);
    return `<div class="pipe-hist" data-pipe-hist><p class="io-empty">正在读取历次报告…</p></div>`;
  }
  if (!st.list) return `<div class="pipe-hist" data-pipe-hist><p class="io-empty">正在读取历次报告…</p></div>`;
  const list = st.list.filter((r) => !wf || r.workflow === wf.name || r.workflowCode === wf.code); // 按名称匹配：编码变过也不断档
  if (!list.length) return `<div class="pipe-hist" data-pipe-hist><h3 class="pipe-hist-title">历次运行报告</h3><p class="io-empty">这条工作流还没有总报告：运行一次整条工作流，结束后自动生成。</p></div>`;
  const cmp = st.compare || [];
  const rows = list
    .map((r) => `<tr class="${r.supersededBy ? "is-superseded" : ""}">
      <td><input type="checkbox" data-pipe-cmp="${esc(r.version)}"${cmp.includes(r.version) ? " checked" : ""} aria-label="选中对比"></td>
      <td><a href="#/pipeline/${esc(pid)}/${esc(r.version)}">v${esc(r.version)}</a>${r.supersededBy ? ` <span class="muted">已被 v${esc(r.supersededBy)} 取代</span>` : ""}</td>
      <td>#${esc(r.instance)}</td>
      <td>${esc(String(r.startTime || "").slice(5, 16))}</td>
      <td>${pipeVerdictHTML(r.verdict)}</td>
      <td class="num">${esc(r.counts ? `${r.counts.ok}/${r.counts.total}` : "—")}</td>
      <td class="num">${esc(r.delta != null ? r.delta : "—")}</td>
      <td>${r.gatePassed == null ? "—" : r.gatePassed ? "通过" : "不通过"}</td>
      <td>${r.round ? `第 ${esc(r.round)} 轮${r.replica ? "（复现）" : ""}` : "—"}</td>
      <td class="num">${esc(r.warnings)}</td>
      <td>${r.lake ? "✓" : "—"}</td>
      <td>${r.supersededBy ? "" : `<button class="btn btn-quiet btn-xs" type="button" data-pipe-gen="${esc(r.instance)}" title="按当前规则重新生成该实例的总报告（产出新版本，旧版本保留并标为已取代）">重新生成</button>`}</td></tr>`)
    .join("");
  return `<div class="pipe-hist" data-pipe-hist>
    <div class="pipe-hist-bar"><h3 class="pipe-hist-title">历次运行报告</h3><span class="muted">每个实例一份，带版本；勾两份可对比</span><span class="orch-spacer"></span>
      ${(() => {
        const has = new Set(list.map((r) => String(r.instance)));
        const miss = ((state.orch.data && state.orch.data.instances) || []).filter((x) => (!wf || x.workflow === wf.code) && !has.has(String(x.id)) && !ORCH_RUNNING.test(String(x.state)));
        return miss.length ? `<label class="orch-field">补录 <select data-pipe-backfill><option value="">选择没有报告的实例</option>${miss.map((x) => `<option value="${esc(x.id)}">#${esc(x.id)} · ${esc(ORCH_STATE_LABEL[x.state] || x.state)}</option>`).join("")}</select></label>` : "";
      })()}
      <button class="btn btn-quiet btn-sm" type="button" data-pipe-cmp-go${cmp.length === 2 ? "" : " disabled"}>对比所选（${cmp.length}/2）</button></div>
    <div class="table-wrap"><table class="table"><thead><tr><th></th><th>报告</th><th>实例</th><th>开始</th><th>判定</th><th class="num">节点</th><th class="num">Δ</th><th>门禁</th><th>轮次</th><th class="num">问题</th><th>入湖</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
  </div>`;
}
async function loadPipeReports(pid) {
  const st = state.pipeReports;
  if (st.loading && st.projectId === pid) return;
  if (st.projectId !== pid) Object.assign(st, { projectId: pid, list: null, compare: [] });
  st.loading = true;
  try {
    const d = await getJSON(`/api/projects/${encodeURIComponent(pid)}/pipeline-reports`);
    st.list = d.reports || [];
  } catch {
    st.list = st.list || [];
  }
  st.loading = false;
  const box = document.querySelector("[data-pipe-hist]");
  if (box && state.orch.data && state.orch.data.workflows) {
    const wf = state.orch.data.workflows.find((w) => w.code === (state.orch.workflow || state.orch.data.workflow));
    const tmp = document.createElement("div");
    tmp.innerHTML = pipeHistoryHTML(wf);
    const hist = tmp.firstElementChild;
    box.replaceWith(hist);
    const sumHtml = pipeSummaryHTML(state.orch.data.instance, state.orch.data, wf);
    const sum = document.querySelector("[data-pipe-sum]");
    if (sumHtml) {
      const holder = document.createElement("div");
      holder.innerHTML = sumHtml;
      if (sum) sum.replaceWith(holder.firstElementChild);
      else hist.before(holder.firstElementChild);
    }
    bindPipeEvents(document);
  }
}
function bindPipeEvents(root) {
  root.querySelectorAll("[data-pipe-cmp]").forEach((cb) =>
    cb.addEventListener("change", () => {
      const v = Number(cb.dataset.pipeCmp);
      const st = state.pipeReports;
      st.compare = cb.checked ? st.compare.filter((x) => x !== v).concat(v).slice(-2) : st.compare.filter((x) => x !== v);
      root.querySelectorAll("[data-pipe-cmp]").forEach((x) => (x.checked = st.compare.includes(Number(x.dataset.pipeCmp))));
      const go = root.querySelector("[data-pipe-cmp-go]");
      if (go) {
        go.disabled = st.compare.length !== 2;
        go.textContent = `对比所选（${st.compare.length}/2）`;
      }
    })
  );
  const go = root.querySelector("[data-pipe-cmp-go]");
  if (go) go.addEventListener("click", () => {
    const [a, b] = state.pipeReports.compare.slice().sort((x, y) => x - y);
    location.hash = `#/pipeline/${state.orch.projectId}/${b}?vs=${a}`;
  });
  root.querySelectorAll("[data-pipe-backfill]").forEach((sel) =>
    sel.addEventListener("change", async () => {
      if (!sel.value) return;
      try {
        await postJSON(`/api/jobs/pipeline.report/run`, { projectId: state.orch.projectId, instance: sel.value });
        toast(`已开始补录实例 #${sel.value} 的总报告`, "ok");
        setTimeout(() => loadPipeReports(state.orch.projectId), 8000);
      } catch (e) {
        toast("补录失败：" + e.message, "err");
      }
      sel.value = "";
    })
  );
  root.querySelectorAll("[data-pipe-gen]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await postJSON(`/api/jobs/pipeline.report/run`, { projectId: state.orch.projectId, instance: b.dataset.pipeGen });
        toast(`已开始生成实例 #${b.dataset.pipeGen} 的总报告`, "ok");
        setTimeout(() => loadOrchestration(state.orch.projectId), 1500);
      } catch (e) {
        b.disabled = false;
        toast("生成失败：" + e.message, "err");
      }
    })
  );
}
// ── 流水线总报告页 #/pipeline/<项目>/<版本>[?vs=<版本>] ──
async function loadPipeReport(pid, version, vs) {
  state.pipeReport = { pid, version, vs, loading: true };
  try {
    const [d, b] = await Promise.all([
      getJSON(`/api/projects/${encodeURIComponent(pid)}/pipeline-reports/${version}`),
      vs ? getJSON(`/api/projects/${encodeURIComponent(pid)}/pipeline-reports/${vs}`) : Promise.resolve(null),
    ]);
    if (!state.pipeReport || state.pipeReport.version !== version || state.pipeReport.vs !== vs) return;
    Object.assign(state.pipeReport, { loading: false, data: d, other: b });
  } catch (e) {
    Object.assign(state.pipeReport, { loading: false, error: e.message });
  }
  renderView();
}
const P_STATE = { SUCCESS: "成功", FAILURE: "失败", KILL: "已终止", STOP: "已停止", NEED_FAULT_TOLERANCE: "需容错" };
function pfmt(s) {
  if (s == null) return "—";
  return s >= 60 ? `${Math.floor(s / 60)} 分 ${String(s % 60).padStart(2, "0")} 秒` : `${s} 秒`;
}
function viewPipelineReport(pid, version, vs) {
  const st = state.pipeReport;
  const back = `<p class="crumb"><a href="#/data/${esc(pid)}">← 项目台账 · 编排流水线</a></p>`;
  if (!st || st.loading || st.pid !== pid || st.version !== version || st.vs !== vs) return `<div class="report">${back}<h1 class="page-title">流水线总报告</h1><p class="empty-hint">正在读取…</p></div>`;
  if (st.error) return `<div class="report">${back}<h1 class="page-title">流水线总报告</h1><div class="error-board"><p>${esc(st.error)}</p></div></div>`;
  const r = st.data.report;
  if (!r.stages) return viewPipelineReportV1(pid, version, vs); // 旧格式报告（schema 1）
  const k = r.key || {};
  const ST = { ok: "✓", warn: "!", fail: "✗" };
  const V2 = { pass: "通过", warn: "关注", fail: "不通过", insufficient: "数据不足", done: "仅执行" };
  const vcls = (v) => (v === "pass" ? "is-ok" : v === "fail" ? "is-err" : v === "warn" ? "is-warn" : "is-idle");
  const chartBox = (spec) => (spec ? reportChartHTML(spec) : "");
  const covers = (r.covers || []).map((c) => `<div class="report-kpi${c.good === true ? " good" : c.good === false ? " bad" : ""}"><div class="v">${esc(c.display)}</div><div class="l">${esc(c.label)}</div>${c.sub ? `<div class="s">${esc(c.sub)}</div>` : ""}</div>`).join("");
  const anchor = (name) => `pr-node-${String(name).replace(/[^\w-]/g, "")}`;
  const summary = (r.summary || []).map((x) => `<li>${esc(x.text)} ${x.refs.map((n) => `<a class="pr-ref" href="javascript:void 0" data-pr-jump="${anchor(n)}">${esc(n)}</a>`).join("")}</li>`).join("");
  const band = (r.stages || []).map((s) => `<a class="pr-stage ${vcls(s.verdict)}" href="javascript:void 0" data-pr-jump="pr-stage-${esc(s.id)}"><b>${esc(s.title)}</b><span>${esc(V2[s.verdict] || s.verdict)} · ${esc(pfmt(s.duration_s))}</span><em>${esc(s.nodes.map((n) => n.name).join(" → "))}</em></a>`).join('<span class="pr-arrow">→</span>');
  const stages = (r.stages || []).map((s, si) => {
    const cards = s.nodes.map((n) => `
      <article class="pr-node" id="${anchor(n.name)}">
        <header><span class="pipe-verdict ${vcls(n.verdict)}">${esc(V2[n.verdict] || n.verdict || "—")}</span>
          <h4>${esc(n.name)} · ${esc(n.jobTitle)}</h4>
          <span class="muted">${esc(TRUST_ZH[n.trustLevel] || n.trustLevel || "—")} · ${esc(pfmt(n.duration_s))}</span>
          ${n.grade ? `<span class="grade-chip ${n.grade === "生产级" ? "is-prod" : ""}" title="${esc((n.grade_reasons || []).join("；") || "编排实例产出 · 代码干净 · 全链可信")}">${esc(n.grade)}</span>` : ""}
          ${n.runId ? `<a class="btn btn-quiet btn-sm" href="#/run/${esc(n.runId)}">节点报告</a>` : ""}</header>
        <p class="pr-head">${esc(n.headline || (n.state ? "" : "未执行"))}</p>
        ${n.metrics.length ? `<div class="pr-metrics">${n.metrics.map((m) => `<div class="${m.good === true ? "good" : m.good === false ? "bad" : ""}"><b>${esc(m.display)}</b><span>${esc(m.label)}</span></div>`).join("")}</div>` : ""}
        ${n.summary ? `<details class="pr-interp"><summary>${esc(n.summary)}</summary><p>${esc(n.interpretation)}</p></details>` : ""}
        ${n.charts.length ? `<div class="pr-charts${n.charts.length > 1 ? " two" : ""}">${n.charts.map(chartBox).join("")}</div>` : ""}
        ${n.caveats.length || n.trust_issues.length ? `<p class="pr-foot">${n.caveats.length ? `注意：${esc(n.caveats.join("；"))}` : ""}${n.trust_issues.length ? `${n.caveats.length ? "<br>" : ""}可信度问题：${esc(n.trust_issues.join("、"))}` : ""}</p>` : ""}
      </article>`).join("");
    return `<section class="pr-stage-sec" id="pr-stage-${esc(s.id)}"><h3><span class="pipe-verdict ${vcls(s.verdict)}">${esc(V2[s.verdict] || s.verdict)}</span> 3.${si + 1} ${esc(s.title)} <span class="muted">${esc(pfmt(s.duration_s))}</span></h3>
      <p class="pr-stage-sum"><b>阶段小结</b>${esc(s.summary)}</p>${cards}</section>`;
  }).join("");
  const ov = r.overview || {};
  const selfc = (r.self_checks || []).map((s) => `<li class="trust-${esc(s.status)}"><span class="mark">${ST[s.status] || "—"}</span><b>${esc(s.label)}</b>：${esc(s.detail)}</li>`).join("");
  const warns = (r.warnings || []).length
    ? `<div class="table-wrap"><table class="table"><thead><tr><th>问题</th><th>级别</th><th>涉及节点</th><th>原因</th><th>怎么消除</th></tr></thead><tbody>${r.warnings.map((w) => `<tr><td>${esc(w.label)}</td><td class="${w.status === "fail" ? "err" : "warn"}">${w.status === "fail" ? "失败" : "警告"}</td><td>${esc(w.count)} 个：${esc(w.nodes.join("、"))}</td><td>${esc(w.sample || "")}</td><td>${esc(w.fix || "")}</td></tr>`).join("")}</tbody></table></div>`
    : `<p class="muted">各节点可信度检查没有警告。</p>`;
  let cmpHTML;
  const o = st.other && st.other.report;
  if (o) {
    const ok = o.key || {};
    const row = (lab, a, b) => `<tr><td>${esc(lab)}</td><td>${esc(a == null ? "—" : a)}</td><td>${esc(b == null ? "—" : b)}</td><td class="num">${typeof a === "number" && typeof b === "number" ? esc((b - a).toFixed(4)) : ""}</td></tr>`;
    const spec = { kind: "grouped-bar", title: `v${st.vs} vs v${version}`, categories: ["整体 Δ", "微调 mAP50", "基线 mAP50"], series: [{ name: `v${st.vs}`, values: [ok.delta || 0, ok.map50_ft || 0, ok.map50_bl || 0] }, { name: `v${version}`, values: [k.delta || 0, k.map50_ft || 0, k.map50_bl || 0], color: "var(--chart-2)" }], digits: 4 };
    cmpHTML = `<p>对比 v${esc(st.vs)}（实例 #${esc(o.instance.id)}）→ v${esc(version)}（实例 #${esc(r.instance.id)}）${ok.experiment_key && ok.experiment_key === k.experiment_key ? "：<b>同一组实验的复现</b>" : ""}</p>${chartBox(spec)}
      <div class="table-wrap"><table class="table"><thead><tr><th>指标</th><th>v${esc(st.vs)}</th><th>v${esc(version)}</th><th class="num">变化</th></tr></thead><tbody>${row("整体 ΔmAP50", ok.delta, k.delta)}${row("微调 mAP50", ok.map50_ft, k.map50_ft)}${row("基线 mAP50", ok.map50_bl, k.map50_bl)}${row("门禁", ok.gate_passed == null ? null : ok.gate_passed ? "通过" : "不通过", k.gate_passed == null ? null : k.gate_passed ? "通过" : "不通过")}</tbody></table></div>`;
  } else if (r.compare) {
    const cm = r.compare;
    cmpHTML = `<p>上一次：实例 #${esc(cm.prev_instance)}${cm.note ? ` —— ${esc(cm.note)}` : ""}</p>${chartBox(ov.compare)}
      <div class="table-wrap"><table class="table"><thead><tr><th>指标</th><th>上一次</th><th>本次</th><th class="num">变化</th></tr></thead><tbody>${cm.rows.map((x) => `<tr><td>${esc(x.field)}</td><td>${esc(x.prev == null ? "—" : x.prev)}</td><td>${esc(x.cur == null ? "—" : x.cur)}</td><td class="num">${esc(x.change == null ? "" : x.change)}</td></tr>`).join("")}</tbody></table></div>
      <p>新出现的警告：${esc(cm.new_warnings.join("、") || "无")}；已消除的警告：${esc(cm.cleared_warnings.join("、") || "无")}</p>`;
  } else cmpHTML = `<p class="muted">这是该工作流的第一份报告，没有可对比的上一次运行。</p>`;
  const actions = (r.actions || []).map((x) => `<li><span class="pr-p p${esc(x.p)}">P${esc(x.p)}</span><b>${esc(x.text)}</b><br><span class="muted">依据：${esc(x.basis)}</span></li>`).join("");
  const appendix = (r.nodes || []).map((n, i) => `<tr><td class="num">${i + 1}</td><td>${esc(n.name)}</td><td><code>${esc(n.jobId)}</code></td><td>${esc(P_STATE[n.state] || n.state || "未执行")}</td><td class="num">${esc(pfmt(n.duration_s))}</td><td>${esc(V2[n.verdict] || n.verdict || "—")}</td><td>${esc(TRUST_ZH[n.trustLevel] || n.trustLevel || "—")}</td><td>${n.runId ? `<a href="#/run/${esc(n.runId)}"><code>${esc(n.runId)}</code></a>` : "—"}</td><td>${esc((n.assets || []).map((a) => `${a.node} v${a.version}`).join("、") || "—")}</td></tr>`).join("");
  const sup = st.data.supersededBy ? `<p class="callout warn">本报告已被 v${esc(st.data.supersededBy)} 取代（同一实例重新生成过）。<a href="#/pipeline/${esc(pid)}/${esc(st.data.supersededBy)}">打开 v${esc(st.data.supersededBy)}</a></p>` : "";
  const toc = ["一、执行摘要", "二、过程总览", "三、分阶段结论", "四、跨节点汇总", "五、可信度与风险", "六、与上一次对比", "七、下一步行动", "附录"].map((t, i) => `<a href="javascript:void 0" data-pr-jump="pr-sec-${i + 1}">${esc(t)}</a>`).join("");
  return `<div class="report pipe-report pr2">${back}
    <section class="pr-cover pr-${esc(r.verdict)}">
      <div class="pr-cover-top"><span class="pipe-verdict ${vcls(r.verdict)} big">${esc(r.verdict_zh)}</span>
        <h1 class="page-title">流水线总报告 v${esc(version)} · ${esc(r.workflow)} · 实例 #${esc(r.instance.id)}</h1></div>
      <p class="pr-lead">${esc(r.headline)}</p>
      <p class="muted">实例${esc(P_STATE[r.instance.state] || r.instance.state)} · ${esc(r.instance.startTime || "")} → ${esc(r.instance.endTime || "—")} · 生成于 ${esc(r.generatedAt)} · ${r.lake && r.lake.ok ? "已入湖" : "未入湖"}${r.instance.note ? ` · ${esc(r.instance.note)}` : ""}</p>
      <div class="report-kpis">${covers}</div>
      <div class="pr-actions-bar"><a class="btn btn-primary btn-sm" href="/api/projects/${esc(pid)}/pipeline-reports/${esc(version)}/bundle.zip">下载 Markdown + 图表（zip）</a>
        <a class="btn btn-quiet btn-sm" href="${esc(st.data.md)}" download="pipeline-report-v${esc(version)}.md">仅 Markdown</a>
        ${st.data.runId ? `<a class="btn btn-quiet btn-sm" href="#/run/${esc(st.data.runId)}">报告节点运行</a>` : ""}</div>
      <nav class="pr-toc">${toc}</nav>
    </section>
    ${sup}
    <h2 class="section-title" id="pr-sec-1">一、执行摘要</h2><ul class="pr-summary">${summary}</ul>
    <h2 class="section-title" id="pr-sec-2">二、过程总览</h2><div class="pr-band">${band}</div>${chartBox(ov.timeline)}
    <h2 class="section-title" id="pr-sec-3">三、分阶段结论</h2>${stages}
    ${r.recipes && r.recipes.length ? `<h2 class="section-title">配方对照</h2>${chartBox(ov.recipes)}
      <div class="table-wrap"><table class="table"><thead><tr><th>配方</th><th>冻结层</th><th>优化器</th><th>lr0</th><th>预热</th><th class="num">ΔmAP50</th><th>95% CI</th><th>训练结论</th></tr></thead><tbody>${r.recipes.map((x) => `<tr><td><b>${esc(x.tag)}</b></td><td>${esc(x.params.freeze ?? "—")}</td><td>${esc(x.params.optimizer ?? "—")}</td><td>${esc(x.params.lr0 ?? "—")}</td><td>${esc(x.params.warmup ?? "—")}</td><td class="num">${esc(x.delta ?? "—")}</td><td>${x.ci ? esc(`[${x.ci[0]}, ${x.ci[1]}]`) : "—"}</td><td>${esc(x.train || "")}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted">同一份湖仓导出、同一训练种子；区间不重叠才说明配方之间差异显著。</p>` : ""}
    <h2 class="section-title" id="pr-sec-4">四、跨节点汇总</h2>
      ${ov.delta ? `<p class="muted">整体、各切片、各退化域的 Δ 放在同一坐标上：区间整体在 0 左侧 = 显著变差；浅色带 = 门禁非劣性容忍区。</p>${chartBox(ov.delta)}` : ""}
      ${ov.trend ? chartBox(ov.trend) : `<p class="muted">历次运行趋势：至少两份有评测结果的报告后显示。</p>`}
      ${chartBox(ov.trust)}
    <h2 class="section-title" id="pr-sec-5">五、可信度与风险</h2><h3 class="pipe-sub">报告自检</h3><ul class="pipe-checks">${selfc}</ul><h3 class="pipe-sub">节点可信度问题（去重合并）</h3>${warns}
    ${(r.case_runs || []).length ? `<h3 class="pipe-sub">实例内 dbt 用例单独执行（不计入总判定）</h3><div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>用例</th><th>结果</th><th class="num">违规行</th><th>数据范围</th><th>用例版本</th></tr></thead><tbody>${r.case_runs.map((x) => `<tr><td>${esc(fmtDateTime(x.at))}</td><td><code>${esc(x.case)}</code>${x.dryRun ? " （新增试跑）" : ""}</td><td>${caseStatusChip({ ...x, node: "单独执行" })}</td><td class="num">${esc(x.failures ?? "—")}</td><td>${esc(x.scope)}</td><td><code>${esc(x.version || "—")}</code></td></tr>`).join("")}</tbody></table></div>` : ""}
    <h2 class="section-title" id="pr-sec-6">六、与${o ? "所选报告" : "上一次运行"}对比</h2>${cmpHTML}
    <h2 class="section-title" id="pr-sec-7">七、下一步行动</h2>${actions ? `<ol class="pr-todo">${actions}</ol>` : `<p class="muted">没有需要处理的行动项。</p>`}
    <h2 class="section-title" id="pr-sec-8">附录 · 节点明细</h2>
    <div class="table-wrap"><table class="table"><thead><tr><th class="num">#</th><th>节点</th><th>作业</th><th>状态</th><th class="num">耗时</th><th>判定</th><th>可信度</th><th>运行</th><th>产物版本</th></tr></thead><tbody>${appendix}</tbody></table></div>
    <p class="muted" style="margin-top:var(--sp-4)">入湖：${esc((r.lake && r.lake.note) || "—")}</p>
  </div>`;
}
function viewPipelineReportV1(pid, version, vs) {
  const st = state.pipeReport;
  const back = `<p class="crumb"><a href="#/data/${esc(pid)}">← 项目台账 · 编排流水线</a></p>`;
  if (!st || st.loading || st.pid !== pid || st.version !== version || st.vs !== vs) return `<div class="report">${back}<h1 class="page-title">流水线总报告</h1><p class="empty-hint">正在读取…</p></div>`;
  if (st.error) return `<div class="report">${back}<h1 class="page-title">流水线总报告</h1><div class="error-board"><p>${esc(st.error)}</p></div></div>`;
  const r = st.data.report;
  const k = r.key || {};
  const c = r.counts || {};
  const ST = { ok: "✓", warn: "!", fail: "✗" };
  const nodes = (r.nodes || [])
    .map((n, i) => `<tr><td class="num">${i + 1}</td><td>${esc(n.name)}</td><td><code>${esc(n.jobId)}</code></td>
      <td class="${/SUCCESS/.test(n.state) ? "ok" : n.state ? "err" : "muted"}">${esc(P_STATE[n.state] || n.state || "未执行")}${n.retries ? ` · 重跑 ${esc(n.retries)}` : ""}</td>
      <td class="num">${esc(pfmt(n.duration_s))}</td><td>${esc(VERDICT_ZH[n.verdict] || n.verdict || "—")}</td><td>${esc(TRUST_ZH[n.trustLevel] || n.trustLevel || "—")}</td>
      <td>${esc(n.headline || "—")}</td><td>${n.runId ? `<a href="#/run/${esc(n.runId)}">节点报告</a>` : ""}</td></tr>`)
    .join("");
  const chain = [
    ["入湖", k.ingest_headline], ["dbt（数据集）", k.dbt_headline], ["训练", k.train_headline],
    ["评测", k.delta != null ? `微调 ${k.map50_ft} vs 基线 ${k.map50_bl}，Δ=${k.delta}${k.ci ? `，95% CI [${k.ci[0]}, ${k.ci[1]}]` : ""}` : null],
    ["切片", k.slices_headline], ["域偏移", k.shift_headline], ["门禁", k.gate_headline], ["坏例台账", k.ledger_headline], ["需求单", k.requirement_headline], ["轮次", k.round ? `第 ${k.round} 轮 · ${k.round_action || ""}` : null], ["marts", k.marts_headline], ["dbt（marts）", k.dbt_marts_headline],
  ].filter((x) => x[1]).map((x) => `<li><b>${esc(x[0])}</b>：${esc(x[1])}</li>`).join("");
  const selfc = (r.self_checks || []).map((s) => `<li class="trust-${esc(s.status)}"><span class="mark">${ST[s.status] || "—"}</span><b>${esc(s.label)}</b>：${esc(s.detail)}</li>`).join("");
  const warns = (r.warnings || []).length
    ? `<div class="table-wrap"><table class="table"><thead><tr><th>问题</th><th>级别</th><th>涉及节点</th><th>示例</th></tr></thead><tbody>${r.warnings
        .map((w) => `<tr><td>${esc(w.label)}</td><td class="${w.status === "fail" ? "err" : "warn"}">${w.status === "fail" ? "失败" : "警告"}</td><td>${esc(w.count)} 个：${esc(w.nodes.join("、"))}</td><td>${esc(w.sample || "")}</td></tr>`)
        .join("")}</tbody></table></div>`
    : `<p class="muted">各节点可信度检查没有警告。</p>`;
  // 对比：显式选了两份就比那两份，否则用报告里的「上一次」
  let cmpHTML;
  const o = st.other && st.other.report;
  if (o) {
    const ok = o.key || {};
    const row = (lab, a, b) => `<tr><td>${esc(lab)}</td><td>${esc(a == null ? "—" : a)}</td><td>${esc(b == null ? "—" : b)}</td><td class="num">${typeof a === "number" && typeof b === "number" ? esc((b - a).toFixed(4)) : ""}</td></tr>`;
    const ow = new Set((o.warnings || []).map((w) => w.label));
    const cw = new Set((r.warnings || []).map((w) => w.label));
    cmpHTML = `<p>对比 v${esc(st.vs)}（实例 #${esc(o.instance.id)}）→ v${esc(version)}（实例 #${esc(r.instance.id)}）${ok.experiment_key && ok.experiment_key === k.experiment_key ? "：<b>同一组实验的复现</b>，指标差异只反映随机性" : ok.experiment_key && k.experiment_key ? "：不同实验" : ""}</p>
      <div class="table-wrap"><table class="table"><thead><tr><th>指标</th><th>v${esc(st.vs)}</th><th>v${esc(version)}</th><th class="num">变化</th></tr></thead><tbody>
      ${row("判定", (PIPE_VERDICT[o.verdict] || {}).zh, (PIPE_VERDICT[r.verdict] || {}).zh)}${row("节点成功", `${o.counts.ok}/${o.counts.total}`, `${c.ok}/${c.total}`)}
      ${row("整体 ΔmAP50", ok.delta, k.delta)}${row("微调 mAP50", ok.map50_ft, k.map50_ft)}${row("基线 mAP50", ok.map50_bl, k.map50_bl)}
      ${row("门禁", ok.gate_passed == null ? null : ok.gate_passed ? "通过" : "不通过", k.gate_passed == null ? null : k.gate_passed ? "通过" : "不通过")}
      ${row("耗时", pfmt(o.duration_s), pfmt(r.duration_s))}</tbody></table></div>
      <p>新出现的警告：${esc([...cw].filter((x) => !ow.has(x)).join("、") || "无")}；已消除的警告：${esc([...ow].filter((x) => !cw.has(x)).join("、") || "无")}</p>`;
  } else if (r.compare) {
    const cm = r.compare;
    cmpHTML = `<p>上一次：实例 #${esc(cm.prev_instance)}（报告 ${esc(cm.prev_generated || "—")}）${cm.note ? ` —— ${esc(cm.note)}` : ""}</p>
      <div class="table-wrap"><table class="table"><thead><tr><th>指标</th><th>上一次</th><th>本次</th><th class="num">变化</th></tr></thead><tbody>${cm.rows
        .map((x) => `<tr><td>${esc(x.field)}</td><td>${esc(x.prev == null ? "—" : x.prev)}</td><td>${esc(x.cur == null ? "—" : x.cur)}</td><td class="num">${esc(x.change == null ? "" : x.change)}</td></tr>`)
        .join("")}</tbody></table></div>
      <p>新出现的警告：${esc(cm.new_warnings.join("、") || "无")}；已消除的警告：${esc(cm.cleared_warnings.join("、") || "无")}</p>`;
  } else cmpHTML = `<p class="muted">这是该工作流的第一份报告，没有可对比的上一次运行。</p>`;
  const sup = st.data.supersededBy ? `<p class="callout warn">本报告已被 v${esc(st.data.supersededBy)} 取代（同一实例重新生成过）。</p>` : "";
  return `<div class="report pipe-report">${back}
    <h1 class="page-title">流水线总报告 v${esc(version)} · ${esc(r.workflow)} · 实例 #${esc(r.instance.id)}</h1>
    <div class="report-head"><div class="meta">${pipeVerdictHTML(r.verdict)}
      <span>实例${esc(P_STATE[r.instance.state] || r.instance.state)}</span><span>${esc(r.instance.startTime || "")} → ${esc(r.instance.endTime || "—")}（${esc(pfmt(r.duration_s))}）</span>
      <span>生成于 ${esc(r.generatedAt)}</span><span>${r.lake && r.lake.ok ? "已入湖" : "未入湖"}</span></div>
      <div class="actions"><a class="btn btn-quiet btn-sm" href="${esc(st.data.md)}" download="pipeline-report-v${esc(version)}-instance-${esc(r.instance.id)}.md">下载 Markdown</a>
      ${st.data.runId ? `<a class="btn btn-quiet btn-sm" href="#/run/${esc(st.data.runId)}">报告节点运行</a>` : ""}</div></div>
    ${sup}
    <h2 class="section-title">一、总判定</h2>
    <p class="pipe-lead">${esc(r.headline)}</p>
    <div class="report-kpis">
      <div class="report-kpi"><div class="v">${esc(c.ok)}/${esc(c.total)}</div><div class="l">节点成功</div></div>
      <div class="report-kpi"><div class="v">${esc(c.failed)}</div><div class="l">失败</div></div>
      <div class="report-kpi"><div class="v">${esc(c.missing)}</div><div class="l">未执行</div></div>
      <div class="report-kpi"><div class="v">${esc(c.trusted)} / ${esc(c.partial)} / ${esc(c.untrusted)}</div><div class="l">可信 / 部分 / 不可作结论</div></div>
      <div class="report-kpi"><div class="v">${esc(k.delta != null ? k.delta : "—")}</div><div class="l">整体 ΔmAP50</div></div>
      <div class="report-kpi"><div class="v">${k.gate_passed == null ? "—" : k.gate_passed ? "通过" : "不通过"}</div><div class="l">门禁</div></div>
    </div>
    ${r.instance.note ? `<p class="muted">${esc(r.instance.note)}</p>` : ""}
    ${r.findings && r.findings.points ? `<h3 class="pipe-sub">本次结论</h3><ul class="pipe-chain">${r.findings.points.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${r.findings && r.findings.next && r.findings.next.length ? `<h3 class="pipe-sub">下一步</h3><ul class="pipe-chain">${r.findings.next.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${r.blocker ? `<p class="callout err">卡点：<b>${esc(r.blocker.name)}</b>（${esc(r.blocker.jobId)}）—— ${esc(r.blocker.headline || P_STATE[r.blocker.state] || r.blocker.state || "")}</p>` : ""}
    <h2 class="section-title">二、节点逐项</h2>
    <div class="table-wrap"><table class="table"><thead><tr><th class="num">#</th><th>节点</th><th>作业</th><th>状态</th><th class="num">耗时</th><th>判定</th><th>可信度</th><th>关键结论</th><th></th></tr></thead><tbody>${nodes}</tbody></table></div>
    <h2 class="section-title">三、关键指标链</h2><ul class="pipe-chain">${chain || "<li>没有可用的指标。</li>"}</ul>
    <h2 class="section-title">四、可信度问题汇总</h2><h3 class="pipe-sub">报告自检</h3><ul class="pipe-checks">${selfc}</ul><h3 class="pipe-sub">节点可信度问题（去重合并）</h3>${warns}
    <h2 class="section-title">五、与${o ? "所选报告" : "上一次运行"}对比</h2>${cmpHTML}
    <p class="muted" style="margin-top:var(--sp-6)">入湖：${esc((r.lake && r.lake.note) || "—")}</p>
  </div>`;
}
let orchReq = 0;
async function loadOrchestration(pid, opts = {}) {
  const req = ++orchReq;
  const o = state.orch;
  if (o.projectId !== pid) {
    o.projectId = pid;
    o.data = null;
    o.workflow = null;
    o.instance = null;
  }
  o.loading = true;
  if (!o.data) renderView();
  try {
    const qs = new URLSearchParams();
    if (o.workflow) qs.set("workflow", o.workflow);
    if (o.instance) qs.set("instance", o.instance);
    else if (o.instance === "") qs.set("instance", "none");
    const q = qs.toString() ? "?" + qs : "";
    const d = await getJSON(`/api/projects/${encodeURIComponent(pid)}/orchestration${q}`);
    if (req !== orchReq || state.orch.projectId !== pid) return;
    o.data = d;
    if (!o.workflow && d.workflow) o.workflow = d.workflow; // 服务端按「最近实例所属 / 节点最多」选的默认工作流
  } catch (e) {
    if (req !== orchReq) return;
    o.data = { reachable: false, error: e.message };
  }
  o.loading = false;
  if (opts.soft && patchOrchestration()) return;
  renderView();
}
// 轮询时只更新状态条与实例信息，不重画卡片（避免清空正在填写的参数 / 关闭展开的配置）
function patchOrchestration() {
  const sec = document.getElementById("orch-section");
  const d = state.orch.data;
  if (!sec || !d || !d.workflows) return false;
  const wfSel = sec.querySelector("[data-orch-wf]");
  if (!wfSel || (state.orch.workflow && wfSel.value !== state.orch.workflow)) return false;
  let ok = true;
  // 某张卡片在本实例里的运行变了（开始 / 结束 / 换了实例）：整页重画，按钮由 bindViewEvents 统一绑定一次
  for (const card of sec.querySelectorAll("[data-orch-node]")) {
    if (card.dataset.orchSig !== orchCardSig(card.dataset.orchNode)) return false;
  }
  sec.querySelectorAll("[data-orch-strip]").forEach((el) => {
    const tmp = document.createElement("div");
    tmp.innerHTML = orchStripHTML(el.dataset.orchStrip);
    const fresh = tmp.firstElementChild;
    if (fresh) el.replaceWith(fresh);
    else ok = false;
  });
  const sel = d.instance;
  const meta = sec.querySelector("[data-orch-meta]");
  if (meta) meta.textContent = sel ? `实例 #${sel.id} · ${ORCH_STATE_LABEL[sel.state] || sel.state} · 开始 ${String(sel.startTime || "").slice(5, 19)}${sel.endTime ? " · 结束 " + String(sel.endTime).slice(11, 19) : ""}` : "未叠加实例";
  const btn = sec.querySelector("[data-orch-run]");
  const wf = (d.workflows || []).find((w) => w.code === (state.orch.workflow || d.workflow));
  const running = (d.instances || []).some((x) => wf && x.workflow === wf.code && ORCH_RUNNING.test(String(x.state)));
  if (btn && btn.disabled !== (running || !wf || wf.release !== "ONLINE")) return false; // 占用状态变了：整页重画（按钮旁的说明一起更新）
  const sum = sec.querySelector("[data-pipe-sum]");
  const fresh = pipeSummaryHTML(d.instance, d, wf);
  if (sum && fresh) {
    const tmp = document.createElement("div");
    tmp.innerHTML = fresh;
    if (sum.outerHTML !== tmp.firstElementChild.outerHTML) {
      const hadReport = sum.querySelector('a[href^="#/pipeline/"]');
      sum.replaceWith(tmp.firstElementChild);
      bindPipeEvents(sec);
      if (!hadReport && d.report) loadPipeReports(state.orch.projectId); // 新报告出来了：刷新历史列表
    }
  } else if (!sum && fresh) ok = false;
  return ok;
}
async function waitForOrchestrationSync(pid, syncRunId, code, name, attempt = 0) {
  if (state.currentProjectId !== pid || attempt > 120) {
    if (attempt > 120) toast("工作流同步时间较长，请稍后刷新编排流水线", "warn");
    return;
  }
  try {
    const d = await getJSON(`/api/runs/${encodeURIComponent(syncRunId)}`);
    const run = d.run || {};
    if (run.status === "error") {
      toast(`工作流同步失败：${run.note || "请打开同步运行查看日志"}`, "err");
      location.hash = `#/run/${encodeURIComponent(syncRunId)}`;
      return;
    }
    if (run.status === "success") {
      // 同步脚本结束后，DS 的定义已上线；让后端重新读取定义，再启动一次实例。
      const started = await postJSON(`/api/projects/${encodeURIComponent(pid)}/orchestration/launch`, { workflow: code, sync: false });
      if (started.phase === "syncing") return setTimeout(() => waitForOrchestrationSync(pid, started.syncRun.runId, code, name, attempt + 1), 1500);
      toast(`已通过调度器启动「${name}」`, "ok");
      state.orch.instance = null;
      return setTimeout(() => loadOrchestration(pid), 1500);
    }
  } catch (e) {
    if (attempt > 5) {
      toast("等待工作流同步失败：" + e.message, "err");
      return;
    }
  }
  setTimeout(() => waitForOrchestrationSync(pid, syncRunId, code, name, attempt + 1), 2500);
}
async function runOrchestration(code, name) {
  const pid = state.currentProjectId;
  const ok = await openDialog({
    title: `一键启动完整流水线「${name}」`,
    body: `<p>系统会先确保项目当前绑定的流水线已同步到 DolphinScheduler，再启动整条工作流。调度器按节点依赖自动串行或并行执行，前置条件、湖仓门禁与可信度检查仍由控制台在每个节点强制。</p><p style="margin-top:var(--sp-3);color:var(--muted)">首次启动和后续启动都会校准工作流定义；主线含训练，通常 15–60 分钟，可以离开本页，状态会保留。</p>`,
    confirmText: "一键启动",
  });
  if (!ok) return;
  try {
    const r = await postJSON(`/api/projects/${encodeURIComponent(pid)}/orchestration/launch`, { workflow: code || undefined });
    if (r.phase === "syncing") {
      toast("正在同步工作流，完成后会自动启动整条流水线", "ok");
      return waitForOrchestrationSync(pid, r.syncRun.runId, code || undefined, name);
    }
    if (r && r.ok === false) throw new Error(r.error || "启动失败");
    toast(`已通过调度器启动「${name}」`, "ok");
    state.orch.instance = null; // 自动切到最新实例
    setTimeout(() => loadOrchestration(pid), 2500);
  } catch (e) {
    toast("启动失败：" + e.message, "err");
  }
}
function viewProjectDetail(id) {
  const pd = state.projectDetail;
  if (!pd || pd.loading) {
    return `<div class="page-head"><div class="kicker"><span>数据台账</span></div><h1 class="page-title">项目台账</h1><p class="page-lead">正在读取…</p></div>`;
  }
  if (pd.error) {
    return `<div class="page-head"><div class="kicker"><span>数据台账</span></div><h1 class="page-title">项目台账</h1><div class="empty"><b>读取失败</b>${esc(pd.error)}</div></div>`;
  }
  const p = pd.project;
  const assets = pd.assets || [];
  const filtered = state.dataFilter === "all" ? assets : assets.filter((a) => a.stage === state.dataFilter);
  const stageCounts = {};
  for (const a of assets) stageCounts[a.stage] = (stageCounts[a.stage] || 0) + 1;
  const filters = [{ id: "all", label: `全部 ${assets.length}` }].concat(
    STAGES.map((x) => ({ id: x.id, label: `${x.code} ${x.name}${stageCounts[x.id] ? "　" + stageCounts[x.id] : ""}` }))
  );
  const filterHTML = filters
    .map((f) => `<button class="filter-btn${state.dataFilter === f.id ? " is-on" : ""}" data-data-filter="${f.id}" type="button">${esc(f.label)}</button>`)
    .join("");
  const stagesHTML = (pd.stages || [])
    .map((st) => {
      const s = STAGES.find((x) => x.id === st.stage) || { code: "--", name: st.name };
      const run = st.lastRun;
      const runText = run
        ? `${esc(run.jobTitle || run.jobId)} · ${run.status === "success" ? "成功" : run.status === "error" ? "失败" : "运行中"}`
        : "未运行";
      return `<tr class="stage-row" data-data-filter="${st.stage}">
        <td><span class="station-code">${s.code}</span> <span class="stage-name">${esc(st.name)}</span></td>
        <td class="num">${st.jobs}</td>
        <td class="num">${st.assets}</td>
        <td class="num">${st.latestVersion ? "v" + st.latestVersion : "—"}</td>
        <td>${runText}</td>
        <td><span class="${st.ok ? "dot dot-ok" : "dot"}" aria-hidden="true"></span></td>
      </tr>`;
    })
    .join("");
  const assetRows = filtered
    .map((a) => {
      const st = STAGES.find((x) => x.id === a.stage) || { code: "--" };
      return `<tr>
        <td><span class="asset-name">${esc(a.name)}</span></td>
        <td class="mono">${st.code} · ${esc(a.nodeTitle || a.node)}</td>
        <td><span class="vchip">v${a.version}</span></td>
        <td><span class="chip">${kindLabel(a.kind)}</span></td>
        <td class="num">${fmtBytes(a.bytes)}</td>
        <td class="num">${esc((a.createdAt || "").slice(5, 16).replace("T", " "))}</td>
        <td class="row-actions">
          <button class="btn btn-quiet btn-sm" data-asset="${esc(a.id)}" type="button">预览</button>
          <button class="btn btn-quiet btn-sm" data-asset-sql="${esc(a.id)}" type="button">SQL</button>
        </td>
      </tr>`;
    })
    .join("");
  return `<div class="page-head">
    <div class="kicker"><span>台账</span><span class="kicker-sep">/</span><span class="kicker-cn">${esc(p.name)}</span></div>
    <h1 class="page-title">${esc(p.name)} <button class="btn btn-sm btn-secondary" data-project-edit="${esc(p.id)}" style="margin-left:var(--sp-2)">编辑说明</button></h1>
    <p class="page-lead">${esc(p.description || "未填写描述")}</p>
    <div class="proj-details" style="margin-top:var(--sp-3)">
      <div class="proj-detail-section">
        <h3 class="proj-detail-title">背景</h3>
        <p class="proj-detail-content">${p.background ? esc(p.background) : "<span style='color:var(--muted)'>未填写</span>"}</p>
      </div>
      <div class="proj-detail-section">
        <h3 class="proj-detail-title">目标</h3>
        <p class="proj-detail-content">${p.goal ? esc(p.goal) : "<span style='color:var(--muted)'>未填写</span>"}</p>
      </div>
      <div class="proj-detail-section">
        <h3 class="proj-detail-title">功能作用</h3>
        <p class="proj-detail-content">${p.features ? esc(p.features) : "<span style='color:var(--muted)'>未填写</span>"}</p>
      </div>
    </div>
    <div class="proj-stats" style="margin-top:var(--sp-3)">
      <span>创建 ${esc((p.createdAt || "").slice(0, 10))}</span><span>资产 <b>${assets.length}</b></span><span>运行 <b>${(pd.runs || []).length}</b></span>
    </div>
  </div>
  <section class="section">
    <div class="section-head"><h2 class="section-title">闭环节点 ${kpChip("k-data-lineage")}</h2><span class="section-note">一个项目走完 9 站 · 点节点筛选下方资产</span></div>
    <div class="table-wrap"><table class="table"><thead><tr><th>节点</th><th class="num">作业</th><th class="num">资产</th><th class="num">版本</th><th>最近运行</th><th></th></tr></thead><tbody>${stagesHTML}</tbody></table></div>
  </section>
  ${orchPipelineHTML()}
  <section class="section">
    <div class="section-head"><h2 class="section-title">资产台账 ${kpChip("k-data-version")}</h2><span class="section-note">按节点与版本归属 · 预览与查询终端</span></div>
    <div class="filter-row">${filterHTML}</div>
    ${
      filtered.length
        ? `<div class="table-wrap"><table class="table"><thead><tr><th>资产</th><th>节点</th><th>版本</th><th>类型</th><th class="num">大小</th><th class="num">入账时间</th><th></th></tr></thead><tbody>${assetRows}</tbody></table></div>`
        : `<div class="empty"><b>暂无资产</b>在当前项目里运行作业（例如「生成演示语料」「构建训练集」），成功后数据会自动入账到这里，并按节点保留版本。</div>`
    }
  </section>`;
}

function stageAssetsHTML(stageId) {
  const pd = state.projectDetail;
  if (!pd || pd.loading) return `<p class="io-empty">正在读取项目资产…</p>`;
  if (pd.error) return `<p class="io-empty">读取失败：${esc(pd.error)}</p>`;
  const list = (pd.assets || []).filter((a) => a.stage === stageId);
  if (!list.length) return `<p class="io-empty">当前项目在这个节点还没有资产。运行上方作业后会自动入账，并保留版本。</p>`;
  return `<div class="table-wrap"><table class="table"><thead><tr><th>资产</th><th>节点</th><th>版本</th><th>类型</th><th class="num">大小</th><th></th></tr></thead><tbody>${list
    .map(
      (a) => `<tr>
      <td class="asset-name">${esc(a.name)}</td>
      <td class="mono">${esc(a.nodeTitle || a.node)}</td>
      <td><span class="vchip">v${a.version}</span></td>
      <td><span class="chip">${kindLabel(a.kind)}</span></td>
      <td class="num">${fmtBytes(a.bytes)}</td>
      <td class="row-actions"><button class="btn btn-quiet btn-sm" data-asset="${esc(a.id)}" type="button">预览</button><button class="btn btn-quiet btn-sm" data-asset-sql="${esc(a.id)}" type="button">SQL</button></td>
    </tr>`
    )
    .join("")}</tbody></table></div>`;
}

// ── 资产预览 / 查询抽屉 ─────────────────────────────────────────
function assetEscHandler(e) {
  if (e.key === "Escape") closeAssetDrawer();
}

function copyText(t) {
  if (!t) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(t).then(() => toast("SQL 已复制", "ok")).catch(() => toast("复制失败", "err"));
  } else {
    toast("当前环境不允许复制", "warn");
  }
}

let assetReq = 0;
function closeOutputDrawer() {
  const root = document.getElementById("drawer-root");
  const el = root.querySelector(".output-drawer");
  if (!el) return;
  el.classList.remove("is-open");
  const bd = root.querySelector(".drawer-backdrop.output-backdrop");
  if (bd) bd.classList.remove("is-open");
  setTimeout(() => { el.remove(); bd?.remove(); }, 220);
}
// 隐藏查看输出抽屉但不销毁 DOM（点预览时用这个，而不是 closeOutputDrawer）：保留里面所有 <details> 的展开/折叠状态，
// 这样「返回」时能看到和刚才一模一样的页面，不是重新请求数据、重新渲染成默认折叠态
function hideOutputDrawer() {
  const root = document.getElementById("drawer-root");
  const el = root.querySelector(".output-drawer");
  const bd = root.querySelector(".drawer-backdrop.output-backdrop");
  if (el) el.classList.remove("is-open");
  if (bd) bd.classList.remove("is-open");
}
// 把 hideOutputDrawer 隐藏的抽屉重新显示出来，原样恢复，不重新加载；若已被彻底关闭（DOM 不在了）则返回 false，调用方可退回重新打开
function showOutputDrawer() {
  const root = document.getElementById("drawer-root");
  const el = root.querySelector(".output-drawer");
  const bd = root.querySelector(".drawer-backdrop.output-backdrop");
  if (!el) return false;
  requestAnimationFrame(() => { if (bd) bd.classList.add("is-open"); el.classList.add("is-open"); });
  return true;
}
let outputReq = 0;
async function openRunOutputs(runId, jobId) {
  closeDrawer();
  closeAssetDrawer();
  closeCodeDrawer();
  closeOutputDrawer();
  const root = document.getElementById("drawer-root");
  const backdrop = document.createElement("div");
  backdrop.className = "drawer-backdrop output-backdrop";
  backdrop.addEventListener("click", closeOutputDrawer);
  root.appendChild(backdrop);
  const el = document.createElement("aside");
  el.className = "drawer output-drawer";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-modal", "true");
  el.innerHTML = `<div class="drawer-head"><div class="drawer-title-wrap"><div class="drawer-title">运行输出</div><div class="drawer-meta">${esc(jobId)} · ${esc(runId)}</div></div><button class="btn btn-quiet drawer-close" data-output-close type="button" aria-label="关闭">${ICON.close}</button></div><div class="drawer-body" data-output-body><p class="io-empty">正在读取输出目录…</p></div><div class="drawer-foot"><button class="btn btn-quiet" data-output-close type="button">关闭</button></div>`;
  root.appendChild(el);
  el.querySelectorAll("[data-output-close]").forEach((b) => b.addEventListener("click", closeOutputDrawer));
  requestAnimationFrame(() => { backdrop.classList.add("is-open"); el.classList.add("is-open"); });
  const req = ++outputReq;
  try {
    const [d, out] = await Promise.all([
      getJSON(`/api/runs/${encodeURIComponent(runId)}`),
      getJSON(`/api/jobs/${encodeURIComponent(jobId)}/outputs?project=${encodeURIComponent(state.currentProjectId)}`).catch(() => null), // 旧作业/异常情况下新接口可能缺失，退回只展示本次运行数据
    ]);
    if (req !== outputReq) return;
    const body = el.querySelector("[data-output-body]");
    if (!out) {
      // 新接口不可用时，退回旧的「本次运行资产 + 声明路径」平铺展示，保证功能不中断
      const assets = d.assets || [];
      const declared = d.artifacts || [];
      body.innerHTML = (assets.length
        ? `<section class="asset-section"><h3 class="panel-title">本次运行的输出</h3><div class="output-assets">${assets.map((a) => `<div class="output-asset"><div><b>${esc(a.name)}</b><p class="muted">${esc(a.kind)} · ${esc(a.path || "")} · ${a.files || 0} 个文件 · ${fmtBytes(a.bytes || 0)}</p></div><button class="btn btn-primary btn-sm" data-output-asset="${esc(a.id)}" type="button">打开目录</button></div>`).join("")}</div></section>`
        : `<div class="empty"><b>还没有版本化输出</b></div>`)
        + (declared.length ? `<section class="asset-section"><h3 class="panel-title">作业声明的输出</h3><div class="io-list">${declared.map((a) => `<div class="io-item"><span class="io-path">${esc(a.path)}</span><span class="io-val">${a.exists ? `${a.files} 个文件 · ${fmtBytes(a.bytes)}` : "未生成"}</span></div>`).join("")}</div></section>` : "");
      body.querySelectorAll("[data-output-asset]").forEach((b) => b.addEventListener("click", () => { const id = b.dataset.outputAsset; hideOutputDrawer(); openAsset(id, "preview", { runId, jobId }); })); // 隐藏而不销毁，返回时原样恢复
      return;
    }
    body.innerHTML = renderOutputTree(out);
    body.querySelectorAll("[data-output-asset]").forEach((b) => b.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); const id = b.dataset.outputAsset; hideOutputDrawer(); openAsset(id, "preview", { runId, jobId }); })); // preventDefault 避免触发所在 <details> 的展开/折叠；隐藏而不销毁，传 backTo 让预览能原样返回
  } catch (e) {
    if (req === outputReq) el.querySelector("[data-output-body]").innerHTML = `<div class="wb-error"><b>读取输出失败</b><p>${esc(e.message)}</p></div>`;
  }
}

// 「查看输出」抽屉的三级折叠树：一级 流水线产出/非流水线产出（分类标签，非磁盘真实路径）
// → 二级 版本目录（显示磁盘上的完整真实路径，而不是只显示 v4 这种短名）→ 三级 该目录下的真实文件（完整文件名+扩展名）
function renderOutputTree(out) {
  const pipeline = out.pipeline || [];
  const nonPipeline = out.nonPipeline || [];
  // 统计一棵真实子树里的目录数/文件数，用于版本行的汇总文案（递归，不拍平）
  const countTree = (nodes) => nodes.reduce((acc, n) => {
    if (n.type === "dir") { const c = countTree(n.children || []); return { dirs: acc.dirs + 1 + c.dirs, files: acc.files + c.files }; }
    return { dirs: acc.dirs, files: acc.files + 1 };
  }, { dirs: 0, files: 0 });
  // 文件行（末级）：图标 + 完整文件名（带扩展名，单行截断）+ 大小（靠右，不参与撑宽）——磁盘真实文件名，点击可预览的才带 data-output-asset
  const fileRow = (f) => `<div class="fs-row fs-file"${f.id ? ` data-output-asset="${esc(f.id)}" title="点击预览"` : ""}><span class="fs-icon">${ICON.file}</span><span class="fs-name" title="${esc(f.name)}">${esc(f.name)}</span><span class="fs-size">${f.bytes != null ? fmtBytes(f.bytes) : ""}</span></div>`;
  // 子目录行：按磁盘真实层级递归展开，而不是把所有文件拍平挂在版本节点下——这样 03_dedup 这种嵌套目录会单独显示一层
  // function 声明相互递归不受定义顺序限制（会被提升），避免 const 箭头函数的前向引用报错
  function treeHTML(nodes) { return nodes.length ? nodes.map((n) => (n.type === "dir" ? subDirRow(n) : fileRow(n))).join("") : `<p class="io-empty">空目录</p>`; }
  function subDirRow(n) { const c = countTree(n.children || []); return dirRow({ open: false, name: n.name, sub: `${c.dirs} 个子目录 · ${c.files} 个文件`, body: treeHTML(n.children || []), assetId: n.id }); }
  // 版本目录行（二级）：折叠箭头 + 文件夹图标 + 真实完整路径，次要信息换行显示，绝不横向撑宽；
  // summary 整行只负责展开/折叠（原生 <details> 行为），预览改成旁边独立的小按钮，否则点目录名会被预览点击劫持、打不开子目录
  const dirRow = (opts) => `
      <details class="fs-dir" ${opts.open ? "open" : ""}>
        <summary class="fs-row fs-dir-head">
          <span class="fs-caret">${ICON.caret}</span><span class="fs-icon">${ICON.folder}</span>
          <span class="fs-name-wrap"><span class="fs-name" title="${esc(opts.name)}">${esc(opts.name)}</span><span class="fs-sub">${esc(opts.sub)}</span></span>
          ${opts.assetId ? `<button class="fs-preview-btn" data-output-asset="${esc(opts.assetId)}" type="button" title="预览该目录">预览</button>` : ""}
        </summary>
        <div class="fs-children">${opts.body}</div>
      </details>`;
  // 一级分类行：只是分组标签，不是真实目录层级——不用文件夹图标，避免被误认成磁盘上真实存在的一层目录
  const categoryRow = (opts) => `
      <details class="fs-category" ${opts.open ? "open" : ""}>
        <summary class="fs-row fs-category-head">
          <span class="fs-caret">${ICON.caret}</span>
          <span class="fs-name-wrap"><span class="fs-name">${esc(opts.name)}</span><span class="fs-sub">${esc(opts.sub)} · 分类标签，非磁盘路径</span></span>
        </summary>
        <div class="fs-children fs-category-children">${opts.body}</div>
      </details>`;
  // 版本目录名直接用磁盘上的完整相对路径（g.dirPath），子节点按 g.tree 的真实层级递归渲染（不拍平、不重复）
  const versionGroupHTML = (versions, emptyText) => versions.length
    ? versions.map((g, idx) => { const c = countTree(g.tree || []); return dirRow({
        open: idx === 0,
        name: g.dirPath,
        sub: `${g.createdAt ? new Date(g.createdAt).toLocaleString() : ""} · ${c.dirs} 个子目录 · ${c.files} 个文件`,
        body: treeHTML(g.tree || []),
      }); }).join("")
    : `<p class="io-empty">${esc(emptyText)}</p>`;
  const pipelineHTML = versionGroupHTML(pipeline, "暂无流水线产出：该作业还没有被流水线调度触发过");
  const nonPipelineHTML = versionGroupHTML(nonPipeline, "暂无非流水线产出：该作业还没有被单独调度运行过");
  return `<div class="fs-tree">${categoryRow({ open: true, name: "流水线产出", sub: `${pipeline.length} 个版本`, body: pipelineHTML })}${categoryRow({ open: false, name: "非流水线产出", sub: `${nonPipeline.length} 个版本`, body: nonPipelineHTML })}</div>`;
}
async function openAsset(assetId, mode, backTo) {
  closeDrawer();
  closeAssetDrawer();
  closeCodeDrawer();
  const root = document.getElementById("drawer-root");
  const backdrop = document.createElement("div");
  backdrop.className = "drawer-backdrop";
  backdrop.addEventListener("click", closeAssetDrawer);
  root.appendChild(backdrop);
  const el = document.createElement("aside");
  el.className = "drawer asset-drawer";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-modal", "true");
  el.setAttribute("aria-label", "数据资产");
  // backTo 只在从「查看输出」抽屉点预览打开时才有值，带了就显示「返回」按钮回到那个抽屉；其余入口（卡片列表等）调用 openAsset 不传则不显示
  const backBtn = backTo ? `<button class="btn btn-quiet" id="asset-back" type="button">← 返回输出目录</button>` : "";
  el.innerHTML = `
    <div class="drawer-head">
      <div class="drawer-title-wrap">
        <div class="drawer-title" id="asset-title">数据资产</div>
        <div class="drawer-meta" id="asset-meta">正在读取…</div>
      </div>
      <button class="btn btn-quiet drawer-close" id="asset-close" type="button" aria-label="关闭">${ICON.close}</button>
    </div>
    <div class="drawer-body" id="asset-body"><p class="io-empty">正在读取资产…</p></div>
    <div class="drawer-foot">${backBtn}<button class="btn btn-quiet" id="asset-close2" type="button">关闭</button></div>`;
  root.appendChild(el);
  requestAnimationFrame(() => {
    backdrop.classList.add("is-open");
    el.classList.add("is-open");
  });
  el.querySelector("#asset-close").addEventListener("click", closeAssetDrawer);
  el.querySelector("#asset-close2").addEventListener("click", closeAssetDrawer);
  if (backTo) el.querySelector("#asset-back").addEventListener("click", () => {
    document.removeEventListener("keydown", assetEscHandler);
    const restored = showOutputDrawer(); // 先同步把输出抽屉的 is-open 加回去，避免下面移除资产抽屉时出现「drawer-root 下暂时没有任何 is-open 元素」的竞态窗口
    el.classList.remove("is-open");
    const bd0 = root.querySelector(".drawer-backdrop:not(.output-backdrop)");
    if (bd0) bd0.classList.remove("is-open");
    setTimeout(() => { el.remove(); bd0?.remove(); }, 220); // 只移除资产抽屉自己的 DOM，不碰 drawer-root 里的其它抽屉（尤其是刚恢复显示的输出抽屉）
    if (!restored) openRunOutputs(backTo.runId, backTo.jobId); // 兜底：输出抽屉 DOM 已经不存在了（例如被彻底关闭过），才退回重新打开
  });
  document.addEventListener("keydown", assetEscHandler);

  const myReq = ++assetReq;
  state.asset = { id: assetId, asset: null, project: null, preview: null, previewError: null, loading: true, q: { sql: "", loading: false, error: null, result: null } };

  try {
    const d = await getJSON(`/api/assets/${assetId}`);
    if (myReq !== assetReq) return;
    state.asset.asset = d.asset;
    state.asset.project = d.project;
    const prev = await getJSON(`/api/assets/${assetId}/preview`);
    if (myReq !== assetReq) return;
    state.asset.preview = prev.data || prev;
    if (prev.ok === false) {
      state.asset.previewError = (prev.data && prev.data.error) || prev.error || "预览失败";
    }
  } catch (e) {
    if (myReq !== assetReq) return;
    state.asset.previewError = e.message;
  }
  state.asset.loading = false;
  renderAssetBody();
  if (mode === "sql") {
    setTimeout(() => document.getElementById("asset-sql")?.focus(), 60);
  }
}

let codeDrawerReq = 0;
function disposeCodeEditor() {
  if (!state.code.editor) return;
  try {
    state.code.editor.toTextArea();
  } catch {
    /* 忽略 */
  }
  state.code.editor = null;
}

function closeCodeDrawer() {
  const root = document.getElementById("drawer-root");
  const el = root.querySelector(".code-drawer");
  if (!el) return;
  disposeCodeEditor();
  document.removeEventListener("keydown", codeEscHandler);
  el.classList.remove("is-open");
  const bd = root.querySelector(".drawer-backdrop");
  if (bd) bd.classList.remove("is-open");
  setTimeout(() => {
    // 同 closeAssetDrawer：有别的抽屉打开时不清空 drawer-root
    if (!root.querySelector(".code-drawer.is-open") && !root.querySelector(".is-open")) root.innerHTML = "";
  }, 260);
  state.code.open = null;
}

async function openCode(path, editMode) {
  if (!state.code.entries) await loadCodeEntries();
  const entry = (state.code.entries || []).find((e) => e.path === path);
  if (!entry) {
    toast("代码条目不存在：先刷新页面", "err");
    return;
  }
  closeDrawer();
  closeAssetDrawer();
  closeCodeDrawer();
  const root = document.getElementById("drawer-root");
  const backdrop = document.createElement("div");
  backdrop.className = "drawer-backdrop";
  backdrop.addEventListener("click", closeCodeDrawer);
  root.appendChild(backdrop);
  const el = document.createElement("aside");
  el.className = "drawer code-drawer";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-modal", "true");
  el.setAttribute("aria-label", "作业代码");
  el.innerHTML = `
    <div class="drawer-head">
      <div class="drawer-title-wrap">
        <div class="drawer-title" id="code-title">${esc(entry.label)}</div>
        <div class="drawer-meta" id="code-meta">${esc(entry.path)} · ${esc(entry.lang)} · ${entry.lines} 行${entry.editable ? "" : " · 只读"}</div>
      </div>
      <button class="btn btn-quiet drawer-close" id="code-close" type="button" aria-label="关闭">${ICON.close}</button>
    </div>
    <div class="code-body" id="code-body"><p class="io-empty">正在读取代码…</p></div>
    <div class="drawer-foot" id="code-foot"></div>`;
  root.appendChild(el);
  requestAnimationFrame(() => {
    backdrop.classList.add("is-open");
    el.classList.add("is-open");
  });
  el.querySelector("#code-close").addEventListener("click", closeCodeDrawer);
  document.addEventListener("keydown", codeEscHandler);
  state.code.open = path;
  state.code.entry = entry;
  state.code.saving = false;

  const myReq = ++codeDrawerReq;
  try {
    const d = await getJSON(`/api/code?path=${encodeURIComponent(path)}`);
    if (myReq !== codeDrawerReq) return;
    state.code.content = d.content;
    state.code.backups = d.backups || [];
  } catch (e) {
    document.getElementById("code-body").innerHTML = `<div class="wb-error"><b>读取失败</b><p>${esc(e.message)}</p></div>`;
    return;
  }
  renderCodeBody(editMode === "edit" && entry.editable);
}

function codeEscHandler(e) {
  if (e.key === "Escape") {
    closeCodeDrawer();
    document.removeEventListener("keydown", codeEscHandler);
  }
}

function renderCodeBody(editMode) {
  disposeCodeEditor();
  const body = document.getElementById("code-body");
  const foot = document.getElementById("code-foot");
  const entry = state.code.entry;
  if (!body || !entry) return;
  const editable = Boolean(entry.editable && editMode);
  const lang = entry.lang || "text";
  body.innerHTML = `<div class="code-editor-wrap"><textarea id="code-ta" class="code-ta"></textarea></div>
    <div class="code-status" id="code-status">${editable ? "编辑中：保存前会做语法检查，原文件自动备份" : "只读预览"}</div>`;
  const ta = document.getElementById("code-ta");
  ta.value = state.code.content || "";
  let cm = null;
  if (window.CodeMirror && window.CodeMirror.fromTextArea) {
    try {
      cm = window.CodeMirror.fromTextArea(ta, {
        mode: lang === "python" ? "python" : lang === "sql" ? "text/x-sql" : lang === "yaml" ? "yaml" : lang === "markdown" ? "markdown" : lang === "shell" ? "shell" : lang === "javascript" ? "javascript" : null,
        lineNumbers: true,
        readOnly: !editable,
        theme: "sdc",
        lineWrapping: false,
        indentUnit: 4,
        tabSize: 4,
      });
      state.code.editor = cm;
    } catch {
      /* 回退到 textarea */
    }
  }
  if (cm) {
    body.querySelector(".CodeMirror").style.height = "100%";
    setTimeout(() => cm.refresh(), 30);
  }
  const getVal = () => (state.code.editor ? state.code.editor.getValue() : ta.value);

  foot.innerHTML = editable
    ? `<button class="btn btn-primary" id="code-save" type="button">保存</button>
       <button class="btn btn-quiet" id="code-restore" type="button" title="${esc((state.code.backups || []).slice(0, 5).join("，"))}">恢复备份</button>
       <span class="wb-meta" id="code-save-msg"></span>
       <button class="btn btn-quiet" id="code-close2" type="button">关闭</button>`
    : `<button class="btn btn-primary" id="code-edit" type="button">编辑</button>
       <span class="wb-meta">只读预览${entry.editable ? " · 可切到编辑（保存前语法检查+备份）" : " · 只读（网页编辑仅在开发模式开放：.env 设 SDC_DEV_MODE=1；生产脚本走 git 提交）"}</span>
       <button class="btn btn-quiet" id="code-close2" type="button">关闭</button>`;
  foot.querySelector("#code-close2").addEventListener("click", closeCodeDrawer);
  const editBtn = foot.querySelector("#code-edit");
  if (editBtn) editBtn.addEventListener("click", () => renderCodeBody(true));
  if (editable) {
    foot.querySelector("#code-save").addEventListener("click", async () => {
      const msg = document.getElementById("code-save-msg");
      msg.textContent = "保存中…";
      try {
        const d = await postJSON("/api/code/save", { path: entry.path, content: getVal() });
        if (d.ok) {
          state.code.content = getVal();
          entry.lines = d.lines || entry.lines;
          msg.textContent = `已保存（${d.lines} 行；备份：${d.backup || ""}）`;
          document.getElementById("code-meta").textContent = `${entry.path} · ${entry.lang} · ${entry.lines} 行`;
          toast("代码已保存，下次运行作业即生效", "ok");
        } else {
          msg.innerHTML = `<span class="err-text">未保存：语法检查失败</span>`;
          document.getElementById("code-status").innerHTML = `<pre class="code-check">${esc(d.detail || d.error || "")}</pre>`;
        }
      } catch (e) {
        msg.innerHTML = `<span class="err-text">保存失败：${esc(e.message)}</span>`;
      }
    });
    foot.querySelector("#code-restore").addEventListener("click", async () => {
      const backups = state.code.backups || [];
      if (!backups.length) {
        toast("没有可用的备份", "warn");
        return;
      }
      const n = Math.min(10, backups.length);
      const list = backups.slice(0, n).map((b, i) => `${i + 1}. ${esc(b)}`).join("<br>");
      const ok = await openDialog({
        title: `恢复备份：${entry.path}`,
        body: `<p>当前内容会先自动备份；恢复后立即做语法检查，失败则回滚。</p><p class="mono" style="white-space:normal;word-break:break-all">${list}</p><p>要恢复的备份编号（1–${n}）：</p><input id="restore-idx" class="code-search" type="number" min="1" max="${n}" value="1">`,
        confirmText: "恢复",
        danger: true,
      });
      if (!ok) return;
      const input = document.getElementById("restore-idx");
      const idx = input ? Number(input.value) - 1 : -1;
      if (!Number.isInteger(idx) || idx < 0 || idx >= n) return;
      try {
        const d = await postJSON("/api/code/restore", { path: entry.path, backup: backups[idx] });
        if (d.ok) {
          toast("已恢复备份", "ok");
          const dd = await getJSON(`/api/code?path=${encodeURIComponent(entry.path)}`);
          state.code.content = dd.content;
          state.code.backups = dd.backups || [];
          renderCodeBody(true);
        } else {
          toast(d.error || "恢复失败", "err");
        }
      } catch (e) {
        toast("恢复失败：" + e.message, "err");
      }
    });
  }
}

// 上一次写入 #main 的 HTML：定时刷新内容没变时跳过重画（DOM、滚动位置、动画、事件都原样保留）
let lastMainHTML = null;
let mainSkipped = false;
function setMain(html) {
  const main = document.getElementById("main");
  // 定时刷新会整页重画：同一路由下保存并恢复横向滚动容器（编排流水线）与页面纵向位置，避免跳回起点
  const hash = currentHash();
  const sameRoute = main.dataset.renderedHash === hash;
  mainSkipped = sameRoute && html === lastMainHTML;
  if (mainSkipped) return;
  const saved = [];
  const pageY = window.scrollY;
  if (sameRoute) {
    main.querySelectorAll("[data-orch-flow]").forEach((el, i) => {
      if (el.scrollLeft > 0) saved.push({ key: el.getAttribute("aria-label") || "", i, left: el.scrollLeft });
    });
  }
  try {
    main.innerHTML = html;
    lastMainHTML = html;
  } catch (e) {
    main.innerHTML = `<div class="empty"><b>渲染失败</b><p>${esc(e.message)}</p></div>`;
    lastMainHTML = null;
    console.error(e);
  }
  main.dataset.renderedHash = hash;
  if (!sameRoute) return;
  if (saved.length) {
    const flows = [...main.querySelectorAll("[data-orch-flow]")];
    for (const s of saved) {
      const el = flows.find((f) => (f.getAttribute("aria-label") || "") === s.key) || flows[s.i];
      if (!el) continue;
      // .orch-flow 设了 scroll-behavior: smooth，直接赋值会从 0 动画滑回去（就是那一下“闪”）：恢复时临时改成瞬时
      el.style.scrollBehavior = "auto";
      el.scrollLeft = s.left;
      el.style.scrollBehavior = "";
    }
  }
  if (window.scrollY !== pageY) window.scrollTo(0, pageY);
}

// 可折叠表格：默认只渲染前 collapsedN 行，<details> 展开后渲染到 expandedN 行，可再折叠回默认行数——用原生 details/summary，无需额外 JS 绑定
// 可折叠表格：只渲染一份 <table>（最多 expandedN 行），超出 collapsedN 的行默认 display:none；
// 折叠/展开只是切换同一批 <tr> 的显示隐藏，不会出现两份重复表格占两块地方
let tableToggleSeq = 0;
function collapsibleTableHTML(cols, rows, opts) {
  const collapsedN = (opts && opts.collapsedN) || 5;
  const expandedN = (opts && opts.expandedN) || 100;
  if (!cols.length) return "";
  const visibleRows = rows.slice(0, expandedN);
  if (visibleRows.length <= collapsedN) { // 总行数本就不超过默认行数，没必要提供展开/折叠按钮
    const body = visibleRows.map((r) => `<tr>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`).join("");
    return `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
  }
  const tid = `tbl-toggle-${++tableToggleSeq}`; // 每个表格一个唯一 id，toggle 按钮只控制自己这张表的隐藏行
  const body = visibleRows.map((r, i) => `<tr${i >= collapsedN ? ` class="row-extra" data-tbl="${tid}" hidden` : ""}>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`).join("");
  return `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>
    <button class="table-toggle-btn" type="button" data-table-toggle="${tid}" data-collapsed-text="展开查看前 ${visibleRows.length} 行（共 ${rows.length} 行）" data-expanded-text="折叠回默认 ${collapsedN} 行">展开查看前 ${visibleRows.length} 行（共 ${rows.length} 行）</button>`;
}
// 展开/折叠按钮的点击委托：挂在 document 上一次即可覆盖所有已渲染和之后新渲染的表格，避免每次 renderAssetBody 都要重新绑定
document.addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-table-toggle]");
  if (!btn) return;
  const tid = btn.dataset.tableToggle;
  const expanding = btn.getAttribute("aria-expanded") !== "true";
  document.querySelectorAll(`tr.row-extra[data-tbl="${tid}"]`).forEach((tr) => { tr.hidden = !expanding; });
  btn.setAttribute("aria-expanded", expanding ? "true" : "false");
  btn.textContent = expanding ? btn.dataset.expandedText : btn.dataset.collapsedText;
});

function renderAssetBody() {
  const box = document.getElementById("asset-body");
  if (!box) return;
  const a = state.asset;
  if (a.loading) {
    box.innerHTML = `<p class="io-empty">正在读取资产…</p>`;
    return;
  }
  if (a.previewError) {
    box.innerHTML = `<div class="wb-error"><b>读取失败</b><p>${esc(a.previewError)}</p></div>`;
    return;
  }
  const asset = a.asset || {};
  const p = a.preview || {};
  if (a.asset) {
    const st = STAGES.find((x) => x.id === asset.stage) || { code: "--", name: asset.stage };
    document.getElementById("asset-title").textContent = asset.name;
    document.getElementById("asset-meta").innerHTML = `<span>${esc((a.project && a.project.name) || "")}</span><span>${st.code} ${esc(st.name)}</span><span>${esc(asset.nodeTitle || asset.node)}</span><span class="vchip">v${asset.version}</span>`;
  }

  let previewHTML = "";
  if (p.kind === "images") {
    previewHTML = `<div class="img-grid">${(p.files || [])
      .map((f) => `<figure class="img-cell"><img src="${esc(f.url)}" alt="${esc(f.name)}" loading="lazy"><figcaption>${esc(f.name)}</figcaption></figure>`)
      .join("")}</div>${p.total > (p.files || []).length ? `<p class="io-empty">共 ${p.total} 张，仅显示前 ${p.files.length} 张。</p>` : ""}`;
  } else if (p.kind === "video") {
    previewHTML = `<video class="asset-video" controls preload="metadata" src="${esc(p.url)}"></video>`;
  } else if (p.kind === "text") {
    previewHTML = `<pre class="asset-text">${esc(p.text || "")}</pre>`;
  } else if ((p.kind === "jsonl" || p.kind === "json") && p.columns && p.columns.some((c) => c.name === "image") && p.columns.some((c) => c.name === "boxes")) {
    const cols = p.columns.map((c) => c.name);
    const iImg = cols.indexOf("image");
    const iBox = cols.indexOf("boxes");
    const gridRows = (p.rows || []).slice(0, 12);
    let grid = `<div class="prelabel-grid">${gridRows
      .map((r) => {
        const img = r[iImg];
        let boxes = [];
        try {
          boxes = Array.isArray(r[iBox]) ? r[iBox] : JSON.parse(r[iBox] || "[]");
        } catch {
          boxes = [];
        }
        const name = String(img || "").split("/").pop();
        const smoke = boxes.length && boxes[0] && boxes[0].label === "smoke";
        return `<figure class="prelabel-cell">
          <div class="prelabel-img-wrap">
            <img src="/api/preview-image?path=${encodeURIComponent(img)}" alt="${esc(name)}" loading="lazy" data-boxes="${esc(JSON.stringify(boxes))}">
          </div>
          <figcaption>${esc(name)}<span class="prelabel-meta">${boxes.length} 框${smoke ? " · 占位框（冒烟）" : ""}</span></figcaption>
        </figure>`;
      })
      .join("")}</div><p class="io-empty">共 ${p.total || gridRows.length} 行，仅展示前 ${gridRows.length} 张；框坐标叠加在图上方，下方是原始 JSON 行。</p>`;
    const cols2 = p.columns.map((c) => c.name);
    const rows2 = p.rows || [];
    const body = rows2
      .slice(0, 100)
      .map((r) => `<tr>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`)
      .join("");
    grid += `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols2.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
    previewHTML = grid;
  } else if (p.kind === "dataset") {
    const cols = (p.columns || []).map((c) => c.name);
    const rows = p.rows || [];
    previewHTML = `${p.card ? `<pre class="asset-text">${esc(p.card)}</pre>` : ""}${collapsibleTableHTML(cols, rows, { collapsedN: 5, expandedN: 100 })}${(p.files || []).length ? `<div class="io-list">${p.files.map((f) => `<div class="io-item"><span class="io-path">${esc(f.name)}</span><span class="io-val">${fmtBytes(f.bytes)}</span></div>`).join("")}</div>` : ""}`;
  } else if (String(p.kind || "").startsWith("novel-")) {
    const tableHTML = (t) => {
      if (!t) return "";
      const cols = (t.columns || []).map((c) => c.name || c);
      const rows = (t.rows || []).slice(0, 50);
      return `<section class="asset-subsection"><h4>${esc(t.title || t.file || "表格")}</h4>${t.error ? `<p class="wb-error">${esc(t.error)}</p>` : ""}${cols.length ? `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`).join("")}</tbody></table></div><p class="io-empty">显示 ${rows.length} 行</p>` : `<p class="io-empty">没有可读取的表格行。</p>`}</section>`;
    };
    const docsHTML = (p.documents || []).map((d) => {
      const meta = d.role
        ? `<div class="asset-doc-meta"><span class="asset-doc-role">${esc(d.role)}</span><span class="asset-doc-source">来源：${esc(d.source || "—")}</span>${d.detail ? `<p class="asset-doc-detail">${esc(d.detail)}</p>` : ""}</div>`
        : "";
      return `<section class="asset-subsection"><h4>${esc(d.title)}</h4>${meta}${d.text != null ? `<pre class="asset-text">${esc(d.text)}</pre>` : `<pre class="asset-text">${esc(JSON.stringify(d.value, null, 2))}</pre>`}</section>`;
    }).join("");
    const sampleHTML = (p.samples || []).map((s) => `<section class="asset-subsection"><h4>${esc(s.title)} <span class="muted">${s.total} 条，展示前 ${s.rows.length} 条</span></h4><div class="novel-sample-list">${s.rows.map((r) => `<details><summary>${esc(r.sample_id || r.fact_id || "样本")}</summary><pre class="asset-text">${esc(JSON.stringify(r, null, 2))}</pre></details>`).join("")}</div></section>`).join("");
    previewHTML = `${docsHTML}${(p.tables || []).map(tableHTML).join("")}${sampleHTML || ""}${(p.files || []).length ? `<section class="asset-subsection"><h4>目录文件</h4><div class="io-list">${p.files.map((f) => `<div class="io-item"><a class="io-path" href="${esc(f.url)}">${esc(f.name)}</a><span class="io-val">${fmtBytes(f.bytes)}</span></div>`).join("")}</div></section>` : ""}`;
  } else if (p.kind === "model") {
    const pts = p.curve || [];
    const W = 640, H = 160, pad = 8;
    let curveHTML;
    if (pts.length > 1) {
      const ys = pts.map((d) => d.loss).concat(pts.filter((d) => d.val != null).map((d) => d.val));
      const lo = Math.min(...ys), hi = Math.max(...ys);
      const x = (i) => pad + (i * (W - 2 * pad)) / (pts.length - 1);
      const y = (v) => H - pad - ((v - lo) / Math.max(1e-9, hi - lo)) * (H - 2 * pad);
      const line = (key) => pts.map((d, i) => (d[key] == null ? null : `${x(i).toFixed(1)},${y(d[key]).toFixed(1)}`)).filter(Boolean).join(" ");
      const hasVal = pts.some((d) => d.val != null);
      curveHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="loss 曲线" style="width:100%;height:auto;border:1px solid var(--line,#e5e7eb);border-radius:6px">
        <polyline fill="none" stroke="#3b82f6" stroke-width="1.6" points="${line("loss")}" />
        ${hasVal ? `<polyline fill="none" stroke="#f59e0b" stroke-width="1.6" stroke-dasharray="4 3" points="${line("val")}" />` : ""}
      </svg><p class="io-empty">${pts.length} 点 · 实线 train_loss${hasVal ? "，虚线 val_novel_loss" : ""} · 区间 ${lo.toFixed(4)} ~ ${hi.toFixed(4)}${p.curveFrom ? " · " + esc(p.curveFrom) : ""}</p>`;
    } else {
      curveHTML = `<p class="io-empty">没有可画的训练曲线（缺 train_curve.jsonl）。</p>`;
    }
    const fl = (p.files || []).length
      ? `<div class="io-list">${p.files.map((f) => `<div class="io-item"><a class="io-path" href="${esc(f.url)}">${esc(f.name)}</a><span class="io-val">${fmtBytes(f.bytes)}</span></div>`).join("")}</div>`
      : "";
    previewHTML = `${curveHTML}${fl}`;
  } else if (p.columns) {
    const cols = p.columns.map((c) => c.name);
    const rows = p.rows || [];
    const body = rows
      .slice(0, 100)
      .map((r) => `<tr>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`)
      .join("");
    previewHTML = `<div class="table-wrap"><table class="table result-table"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div><p class="io-empty">${rows.length} 行${p.elapsedMs ? " · " + p.elapsedMs + "ms" : ""}</p>`;
  } else if ((p.files || []).length) {
    previewHTML = `<div class="io-list">${p.files.map((f) => `<div class="io-item"><span class="io-path">${esc(f.name)}</span><span class="io-val">${fmtBytes(f.bytes)}</span></div>`).join("")}</div>`;
  } else {
    previewHTML = `<p class="io-empty">此类型没有表格预览。</p>`;
  }

  const canQuery = p.engine === "duckdb" || p.engine === "trino";
  const q = a.q;
  const hasSQL = Boolean(((q.sql || p.sql) || "").trim());
  const engineLabel = p.engine === "trino" ? "Trino" : p.engine === "duckdb" ? "DuckDB" : p.engine === "spark" ? "Spark" : "SQL";
  const resultTable = q.result && q.result.columns
    ? `<div class="table-wrap"><table class="table result-table"><thead><tr>${q.result.columns.map((c) => `<th>${esc(c.name)}</th>`).join("")}</tr></thead><tbody>${(q.result.rows || [])
        .slice(0, 100)
        .map((r) => `<tr>${r.map((v) => `<td class="mono">${v === null ? '<span class="result-null">NULL</span>' : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`).join("")}</tr>`)
        .join("")}</tbody></table></div>`
    : "";
  const terminal = hasSQL
    ? `<div class="asset-terminal">
        <span class="wb-meta">${engineLabel} 查询终端 · ${canQuery ? "对这份数据直接跑 SQL（SQL 可编辑）" : "平台只提供编辑与复制，执行需在本地 Spark/Trino"}</span>
        <textarea id="asset-sql" class="wb-editor" spellcheck="false" aria-label="SQL 编辑器">${esc(q.sql || p.sql || "")}</textarea>
        <div class="wb-actions">
          ${canQuery
            ? `<button class="btn btn-primary btn-sm" data-asset-run type="button">运行 SQL</button>`
            : `<button class="btn btn-sm" data-asset-copy type="button">复制 SQL</button>`}
          <span class="wb-meta">${canQuery ? (q.loading ? "执行中…" : q.result ? `返回 ${(q.result.rows || []).length} 行 · ${q.result.elapsedMs}ms` : "Ctrl+Enter 执行") : esc(p.note || "该类型需在本地执行")}</span>
        </div>
        ${q.error ? `<div class="wb-error"><b>查询失败</b><p>${esc(q.error)}</p></div>` : ""}
        ${resultTable}
      </div>`
    : `<div class="sql-snippet">
        <span class="wb-meta">${esc(p.note || "该资产没有可查询的表格文件")}</span>
        <pre class="asset-text">—</pre>
      </div>`;

  box.innerHTML = `<div class="asset-meta-row"><span>类型</span><b>${kindLabel(p.kind || asset.kind)}</b><span>来源节点</span><b>${esc(asset.nodeTitle || asset.node)}</b><span>路径</span><b class="mono asset-path">${esc(asset.path || "（Iceberg 表）")}</b></div>
    <section class="asset-section"><h3 class="panel-title">数据预览</h3>${previewHTML}</section>
    <section class="asset-section"><h3 class="panel-title">查询终端</h3>${terminal}</section>`;

  box.querySelectorAll("[data-asset-run]").forEach((b) =>
    b.addEventListener("click", () => {
      const ed = document.getElementById("asset-sql");
      runAssetQuery((ed && ed.value) || q.sql || "");
    })
  );
  const editor = box.querySelector("#asset-sql");
  if (editor && canQuery) {
    editor.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        runAssetQuery(editor.value);
      }
    });
  }
  box.querySelectorAll("[data-asset-copy]").forEach((b) =>
    b.addEventListener("click", () => {
      const ed = document.getElementById("asset-sql");
      copyText((ed && ed.value) || p.sql || "");
    })
  );
  decorateImageCells(box);
  drawPrelabelBoxes(box);
}

function drawPrelabelBoxes(root) {
  root.querySelectorAll(".prelabel-img-wrap img").forEach((img) => {
    if (img.dataset.boxed) return;
    img.dataset.boxed = "1";
    let boxes = [];
    try {
      boxes = JSON.parse(img.dataset.boxes || "[]");
    } catch {
      boxes = [];
    }
    const draw = () => {
      const wrap = img.parentElement;
      if (!wrap) return;
      wrap.querySelectorAll(".box-overlay").forEach((el) => el.remove());
      if (!img.naturalWidth) return;
      const scale = img.clientWidth / img.naturalWidth;
      boxes.forEach((b) => {
        const xy = b && (b.xyxy || b);
        if (!xy || !Number.isFinite(xy[0])) return;
        const el = document.createElement("span");
        el.className = "box-overlay";
        el.style.left = `${xy[0] * scale}px`;
        el.style.top = `${xy[1] * scale}px`;
        el.style.width = `${Math.max(2, (xy[2] - xy[0]) * scale)}px`;
        el.style.height = `${Math.max(2, (xy[3] - xy[1]) * scale)}px`;
        el.title = `${(b && b.label) || "box"}${b && b.conf != null ? " · " + b.conf : ""}`;
        wrap.appendChild(el);
      });
    };
    img.addEventListener("load", draw);
    if (img.complete) draw();
        try {
      new ResizeObserver(draw).observe(img);
    } catch (e) {
      /* 旧浏览器忽略 */
    }
  });
}

function decorateImageCells(root) {
  const rx = /\.(jpe?g|png|webp|gif|bmp)$/i;
  let tipEl = null;
  const hide = () => {
    if (!tipEl) return;
    tipEl.remove();
    tipEl = null;
    document.removeEventListener("scroll", hide, true);
  };
  const show = (td) => {
    if (tipEl) return;
    const raw = (td.textContent || "").trim();
    if (!rx.test(raw)) return;
    tipEl = document.createElement("div");
    tipEl.className = "img-hover-tip";
    tipEl.dataset.name = raw.split("/").pop();
    const img = document.createElement("img");
    img.alt = "图片预览";
    img.loading = "eager";
    img.src = `/api/preview-image?path=${encodeURIComponent(raw)}`;
    tipEl.appendChild(img);
    document.body.appendChild(tipEl);
    const r = td.getBoundingClientRect();
    const w = 320;
    let left = r.right + 10;
    if (left + w > window.innerWidth - 8) left = Math.max(8, r.left - w - 10);
    tipEl.style.left = `${left}px`;
    tipEl.style.top = `${Math.max(8, Math.min(r.top, window.innerHeight - 260))}px`;
    document.addEventListener("scroll", hide, true);
  };
  root.querySelectorAll("td").forEach((td) => {
    if (td.dataset.imgHover) return;
    const t = (td.textContent || "").trim();
    if (!rx.test(t) || t.length > 512) return;
    td.dataset.imgHover = "1";
    td.classList.add("cell-img");
    td.tabIndex = 0;
    td.title = "悬浮或聚焦查看图片 · 点击放大";
    td.addEventListener("mouseenter", () => show(td));
    td.addEventListener("mouseleave", hide);
    td.addEventListener("focus", () => show(td));
    td.addEventListener("blur", hide);
    td.addEventListener("click", () => {
      hide();
      window.open(`/api/preview-image?path=${encodeURIComponent(t)}`, "_blank", "noopener");
    });
  });
}

async function runAssetQuery(sql) {
  const a = state.asset;
  if (!a.asset || !sql) return;
  a.q.sql = sql;
  a.q.loading = true;
  a.q.error = null;
  renderAssetBody();
  try {
    const d = await postJSON(`/api/assets/${a.asset.id}/query`, { sql });
    if (d.ok) {
      a.q.result = d;
      a.q.error = null;
    } else {
      a.q.result = null;
      a.q.error = d.error || "查询失败";
    }
  } catch (e) {
    a.q.result = null;
    a.q.error = e.message;
  }
  a.q.loading = false;
  renderAssetBody();
}

function closeAssetDrawer() {
  document.removeEventListener("keydown", assetEscHandler);
  const root = document.getElementById("drawer-root");
  const el = root.querySelector(".asset-drawer");
  if (!el) return;
  el.classList.remove("is-open");
  const bd = root.querySelector(".drawer-backdrop");
  if (bd) bd.classList.remove("is-open");
  setTimeout(() => {
    // 只在本抽屉确实关了、且没有别的抽屉（如运行日志抽屉）正在打开时才清空，避免 260ms 定时器误伤新开抽屉
    if (!root.querySelector(".asset-drawer.is-open") && !root.querySelector(".is-open")) root.innerHTML = "";
  }, 260);
}

// ── 实战教程（四个简历级项目）────────────────────────────────
function labStepDone(lab, idx, step) {
  if (step.job) {
    return state.runs.some(
      (r) => r.jobId === step.job && r.status === "success" && (r.projectId || "default") === state.currentProjectId
    );
  }
  return localStorage.getItem(`sdc.lab.${lab.id}.${idx}`) === "1";
}

const TUTORIAL_DOCS = [
  { group: "数据工程实操", items: [
    { id: "pretrain", title: "项目 A 做深 · 预训练数据（7 步）", file: "/tutorials/pretrain-data-engineering-course.html" },
    { id: "posttrain", title: "项目 B · 后训练数据（9 步）", file: "/tutorials/posttrain-data-engineering-course.html" },
    { id: "surround", title: "环视闭环 · 数据工程（阶段 1–5）", file: "/tutorials/surround-data-engineering-course.html" },
    { id: "coco", title: "COCO 检测闭环 · 分层实验 L1–L4", file: "/tutorials/coco-experiments-tutorial.html" },
  ] },
  { group: "平台步骤卡", items: [{ id: "cards", title: "四个项目的步骤与进度", file: "" }] },
];
function viewLabs() {
  // 左侧文档导航 + 右侧阅读区：HTML 教程用 iframe 原样嵌入（教程自带样式和目录，互不干扰）；「步骤卡」沿用原来的进度卡片
  const all = TUTORIAL_DOCS.flatMap((g) => g.items);
  const cur = all.find((d) => d.id === state.labDoc) || all[0];
  const nav = TUTORIAL_DOCS.map((g) => `<div class="tut-group">${esc(g.group)}</div>` + g.items.map((d) =>
    `<button type="button" class="tut-link${d.id === cur.id ? " is-active" : ""}" data-lab-doc="${d.id}">${esc(d.title)}</button>`).join("")).join("");
  const body = cur.file ? `<iframe class="tut-frame" src="${cur.file}" title="${esc(cur.title)}"></iframe>` : labCardsHTML();
  const railHidden = document.body.classList.contains("rail-collapsed");
  const tools = `<div class="tut-tools">
      <button type="button" class="btn btn-quiet btn-sm" data-toggle-rail title="折叠 / 展开最左侧的闭环管线导航">${railHidden ? "» 展开管线栏" : "« 收起管线栏"}</button>
      <button type="button" class="btn btn-quiet btn-sm" data-toggle-tutnav title="折叠 / 展开教程目录">${state.tutNavHidden ? "» 展开目录" : "« 收起目录"}</button>
    </div>`;
  const bar = cur.file
    ? `<div class="tut-bar">${tools}<b class="tut-title">${esc(cur.title)}</b><a class="btn btn-quiet btn-sm" href="${cur.file}" target="_blank" rel="noopener">新窗口打开</a></div>`
    : `<div class="tut-bar">${tools}</div>`;
  return `<div class="tut-layout${state.tutNavHidden ? " nav-hidden" : ""}"><nav class="tut-nav" aria-label="教程目录"><div class="tut-nav-title">实战教程</div>${nav}</nav><section class="tut-main">${bar}${body}</section></div>`;
}
function labCardsHTML() {
  if (typeof LABS === "undefined") return `<div class="empty">教程数据未加载</div>`;
  const cards = LABS.map((lab) => {
    const done = lab.steps.map((st, i) => labStepDone(lab, i, st)).filter(Boolean).length;
    const pct = Math.round((done / lab.steps.length) * 100);
    const stepsHTML = lab.steps
      .map((st, i) => {
        const ok = labStepDone(lab, i, st);
        const manual = !!st.manual;
        return `<li class="lab-step${ok ? " is-done" : ""}">
        <span class="lab-step-num">${String(st.num ?? i + 1).padStart(2, "0")}</span>
        <div class="lab-step-body">
          <div class="lab-step-title">${esc(st.title)} ${ok ? '<span class="chip chip-run">已跑通</span>' : ""}${manual ? '<span class="chip">手动</span>' : ""}${st.par ? `<span class="chip">与 ${String(st.par).padStart(2, "0")} 并排</span>` : ""}</div>
          <p class="lab-step-desc">${esc(st.desc)}</p>
          ${st.cmd ? `<pre class="lab-cmd">${esc(st.cmd)}</pre>` : ""}
          <div class="lab-step-foot">
            <span class="lab-check">检查点：${esc(st.checkpoint || "")}</span>
            ${st.href ? `<a class="lab-link" href="${esc(st.href)}">进入 →</a>` : ""}
            ${manual ? `<button class="btn btn-quiet btn-sm" data-lab-step="${lab.id}:${i}" type="button">${ok ? "取消完成" : "标记完成"}</button>` : ""}
          </div>
        </div>
      </li>`;
      })
      .join("");
    return `<article class="lab-card">
      <div class="lab-head">
        <div>
          <h2 class="lab-name">${esc(lab.name)}</h2>
          <p class="lab-goal">${esc(lab.goal)}</p>
        </div>
        <div class="lab-progress-wrap"><span class="lab-progress-text">${done}/${lab.steps.length} 步</span><div class="lab-progress"><i style="width:${pct}%"></i></div></div>
      </div>
      <div class="proj-stats"><span>耗时 ${esc(lab.time)}</span><span>磁盘 ${esc(lab.disk)}</span><span>数据 ${esc(lab.data)}</span></div>
      <ol class="lab-steps">${stepsHTML}</ol>
      <div class="lab-foot">
        <p><b>交付物：</b>${esc(lab.deliverable)}</p>
        <p><b>面试讲法：</b>${esc(lab.interview)}</p>
        <p><b>注意：</b>${esc((lab.risks || []).join("；"))}</p>
        <p class="io-empty">完整图文教程见仓库 docs/labs/ 目录（project-a/b/c/d.md）。</p>
      </div>
    </article>`;
  }).join("");
  return `<div class="page-head">
    <h1 class="page-title">四个项目的步骤与进度</h1>
    <p class="page-lead">四个项目都在当前平台上跑：步骤状态自动跟作业运行记录联动，手动步骤（建项目、DS 编排等）可自行标记。按 A → B → C → D 顺序做，每个项目结束都能拿出一份可讲的交付物。</p>
  </div>
  ${cards}`;
}

// ── 知识点提示与学习地图 ───────────────────────────────────────
const KP_MAP = {};
const JOB_KP = {};
if (typeof KNOWLEDGE !== "undefined") {
  for (const k of KNOWLEDGE) {
    KP_MAP[k.id] = k;
    for (const j of k.jobs || []) JOB_KP[j] = k.id;
  }
}

function covClass(cov) {
  return cov === "平台演示" ? "demo" : cov === "部分覆盖" ? "partial" : "doc";
}

function kpChip(id, label) {
  const k = KP_MAP[id];
  if (!k) return "";
  return `<button class="kp-chip" data-kp="${esc(id)}" type="button" title="查看概念">${esc(label || "概念")}</button>`;
}

function showKpTip(el) {
  const id = el.dataset.kp;
  const k = KP_MAP[id];
  if (!k) return;
  let tip = document.getElementById("kp-tooltip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "kp-tooltip";
    tip.className = "kp-tooltip";
    document.body.appendChild(tip);
  }
  tip.innerHTML = `<div class="kp-tip-head"><span class="kp-week">${esc(k.week)}</span><span class="kp-cov cov-${covClass(k.coverage)}">${esc(k.coverage)}</span></div>
    <div class="kp-tip-title">${esc(k.title)}</div>
    <p class="kp-tip-concept">${esc(k.concept)}</p>
    <div class="kp-tip-links">${(k.links || [])
      .map((l) => `<a class="kp-link" href="${esc(l.href)}">${esc(l.label)}</a>`)
      .join("")}<a class="kp-link" href="#/knowledge">学习地图</a></div>`;
  tip.classList.add("is-open");
  const r = el.getBoundingClientRect();
  const tw = tip.offsetWidth;
  const th = tip.offsetHeight;
  let left = Math.max(12, Math.min(r.left, window.innerWidth - tw - 12));
  let top = r.bottom + 8;
  if (top + th > window.innerHeight - 8) top = Math.max(8, r.top - th - 8);
  tip.style.left = left + "px";
  tip.style.top = top + "px";
}

function hideKpTip() {
  const tip = document.getElementById("kp-tooltip");
  if (tip) tip.classList.remove("is-open");
}

function bindKpEvents() {
  document.addEventListener("mouseover", (e) => {
    const el = e.target.closest && e.target.closest("[data-kp]");
    if (el) showKpTip(el);
  });
  document.addEventListener("mouseout", (e) => {
    const el = e.target.closest && e.target.closest("[data-kp]");
    if (el && !el.contains(e.relatedTarget)) hideKpTip();
  });
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest && e.target.closest("[data-kp]");
    if (el) showKpTip(el);
  });
  document.addEventListener("focusout", (e) => {
    const el = e.target.closest && e.target.closest("[data-kp]");
    if (el) hideKpTip();
  });
  document.addEventListener("click", (e) => {
    const el = e.target.closest && e.target.closest("[data-kp]");
    if (el && el.classList.contains("kp-chip")) showKpTip(el);
    else if (!e.target.closest || !e.target.closest("#kp-tooltip")) hideKpTip();
  });
}

function showParamTip(el) {
  const text = el.dataset.tip || el.getAttribute("aria-label") || "";
  if (!text) return;
  let tip = document.getElementById("param-tooltip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "param-tooltip";
    tip.className = "param-tooltip";
    document.body.appendChild(tip);
  }
  tip.textContent = text;
  tip.classList.add("is-open");
  const r = el.getBoundingClientRect();
  const tw = tip.offsetWidth;
  const th = tip.offsetHeight;
  let left = Math.max(12, Math.min(r.left, window.innerWidth - tw - 12));
  let top = r.bottom + 8;
  if (top + th > window.innerHeight - 8) top = Math.max(8, r.top - th - 8);
  tip.style.left = left + "px";
  tip.style.top = top + "px";
}

function hideParamTip() {
  const tip = document.getElementById("param-tooltip");
  if (tip) tip.classList.remove("is-open");
}

function bindParamTips() {
  document.addEventListener("mouseover", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el) showParamTip(el);
  });
  document.addEventListener("mouseout", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el && !el.contains(e.relatedTarget)) hideParamTip();
  });
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el) showParamTip(el);
  });
  document.addEventListener("focusout", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el) hideParamTip();
  });
}

function viewKnowledge() {
  if (typeof KNOWLEDGE === "undefined") return `<div class="empty">知识库未加载</div>`;
  const weeks = ["第 0 周", "阶段一 · 第 1 周", "阶段一 · 第 2 周", "阶段二 · 第 3 周", "阶段二 · 第 4 周", "阶段二 · 第 5 周", "阶段三 · 第 6 周", "阶段三 · 第 7 周", "阶段四 · 第 8 周", "PySpark 专项", "进阶 · 第 9 周", "进阶 · 第 10 周", "进阶 · 第 11 周", "进阶 · 第 12 周", "平台"];
  const counts = {};
  for (const k of KNOWLEDGE) counts[k.coverage] = (counts[k.coverage] || 0) + 1;
  const groups = weeks
    .map((w) => {
      const list = KNOWLEDGE.filter((k) => k.week === w);
      if (!list.length) return "";
      const rows = list
        .map((k) => {
          const done = (k.jobs || []).some((jid) => state.runs.some((r) => r.jobId === jid && r.status === "success"));
          const jobNames = (k.jobs || [])
            .map((jid) => {
              const job = state.jobs.find((j) => j.id === jid);
              return job ? `<a class="learn-job" href="#/stage/${job.stage}">${esc(job.title)}</a>` : "";
            })
            .filter(Boolean)
            .join("");
          return `<div class="learn-row" data-kp="${esc(k.id)}" tabindex="0">
            <span class="learn-title">${esc(k.title)}</span>
            <span class="kp-cov cov-${covClass(k.coverage)}">${esc(k.coverage)}</span>
            ${done ? '<span class="chip chip-run">已跑通</span>' : ""}
            <span class="learn-jobs">${jobNames}</span>
          </div>`;
        })
        .join("");
      return `<section class="learn-week"><h3 class="learn-week-title">${esc(w)}</h3>${rows}</section>`;
    })
    .join("");
  return `<div class="page-head">
    <div class="kicker"><span>学习地图</span><span class="kicker-sep">/</span><span class="kicker-cn">知识点 × 平台能力</span></div>
    <h1 class="page-title">学习地图</h1>
    <p class="page-lead">12 周路径的全部知识点都在这里：每条标注了覆盖状态与对应作业。页面里带「概念」的地方悬停即可看到概念解释——学习时不用离开工作台。</p>
    <div class="proj-stats" style="margin-top:var(--sp-3)">
      <span>共 <b>${KNOWLEDGE.length}</b> 条</span>
      <span>平台演示 <b>${counts["平台演示"] || 0}</b></span>
      <span>部分覆盖 <b>${counts["部分覆盖"] || 0}</b></span>
      <span>仅文档 <b>${counts["仅文档"] || 0}</b></span>
    </div>
  </div>
  ${groups}`;
}

// ── 评测工作台 ─────────────────────────────────────────────────
async function fetchJsonOrNull(url) {
  try {
    const resp = await fetch(url);
    if (!resp.ok) return null;
    const j = await resp.json();
    return j && j.ok === false && j.error ? null : j;
  } catch {
    return null;
  }
}

async function loadEvalData() {
  const pid = state.currentProjectId;
  state.evalLoading = true;
  const assets = state.projectDetail?.assets || [];
  const latest = (node, name) =>
    assets
      .filter((a) => a.node === node && (name ? a.name === name : true))
      .sort((x, y) => (y.version || 0) - (x.version || 0))[0] || null;
  const out = { projectId: pid, metrics: null, compare: null, contamination: null, regression: null, cocoMap: null, sim: null };
  const readRel = async (a, rel) =>
    a ? fetchJsonOrNull(rel ? `/api/assets/${a.id}/file?rel=${encodeURIComponent(rel)}` : `/api/assets/${a.id}/file`) : null;
  // 按节点取最新版本：新口径是「每个作业只写自己的输出」（文件资产或独立子目录），旧版本是整目录资产
  const readLatest = async (node, cands) => {
    const names = new Map(cands);
    const a = assets.filter((x) => x.node === node && names.has(x.name)).sort((x, y) => (y.version || 0) - (x.version || 0))[0] || null;
    return a ? { v: await readRel(a, names.get(a.name)), a } : { v: null, a: null };
  };
  try {
    const drive = await readLatest("sim.drive", [["sim_drive.json", ""], ["sim", "sim_drive.json"]]);
    const arm = await readLatest("sim.arm", [["sim_arm.json", ""], ["sim", "sim_arm.json"]]);
    const bc = await readLatest("sim.bc_arm", [["sim_bc_arm.json", ""], ["sim", "sim_bc_arm.json"]]);
    out.sim = drive.v || arm.v || bc.v ? { drive: drive.v, arm: arm.v, bc: bc.v } : null;
  } catch {
    out.sim = null;
  }
  try {
    out.metrics = null; // 手算 mAP / 对照实验演示卡已删除：真实指标与 CI 见 COCO 真实 mAP 评测
    out.compare = null;
    out.contamination = (await readLatest("eval.contamination", [["contamination.json", ""], ["eval", "contamination.json"]])).v;
    out.regression = (await readLatest("eval.regression", [["gate", "regression.json"], ["eval", "regression.json"]])).v;
    const coco = await readLatest("eval.coco-map", [["coco", "coco_metrics.json"], ["eval", "coco_metrics.json"]]);
    out.cocoMap = coco.v;
    out.assetId = (coco.v && coco.a && coco.a.id) || null;
  } catch (e) {
    out.error = e.message;
  }
  if (pid !== state.currentProjectId) return; // 期间切了项目，丢弃
  out.sig = (state.projectDetail?.assets || [])
    .filter((a) => a.stage === "eval" || a.stage === "sim")
    .map((a) => a.id)
    .sort()
    .join(",");
  state.evalData = out;
  state.evalLoading = false;
  renderView();
}

function evalCard(title, kp, inner, emptyText) {
  return `<div class="eval-card">
    <div class="eval-card-head"><h2 class="eval-title">${esc(title)} ${kp ? kpChip(kp) : ""}</h2></div>
    ${inner || `<p class="io-empty">${esc(emptyText)}</p>`}
  </div>`;
}

function viewEval() {
  const d = state.evalData;
  const loading = state.evalLoading;
  const m = d && d.metrics;
  const c = d && d.compare;
  const ct = d && d.contamination;
  const rg = d && d.regression;

  const metricsHTML = m && m.summary
    ? `<div class="eval-stats"><div class="eval-stat"><b>${num(m.summary["mAP@0.5"])}</b><span>mAP@0.5</span></div><div class="eval-stat"><b>${num(m.summary["mAP@0.5:0.95"])}</b><span>mAP@0.5:0.95</span></div><div class="eval-stat"><b>${num(m.summary.meanIoU)}</b><span>mean IoU</span></div></div>
       <div class="table-wrap"><table class="table"><thead><tr><th>类别</th><th class="num">GT</th><th class="num">AP@0.5</th><th class="num">AP@0.5:0.95</th></tr></thead><tbody>${(m.classes || []).map((x) => `<tr><td>${esc(x.name)}</td><td class="num">${x.gt}</td><td class="num">${x.ap50}</td><td class="num">${x.ap5095}</td></tr>`).join("")}</tbody></table></div>`
    : "";

  let compareHTML = "";
  if (c && c.datasets && Array.isArray(c.ci95) && c.ci95.length >= 2) {
    const delta = num(c.delta, 0);
    const lo = num(c.ci95[0], 0);
    const hi = num(c.ci95[1], 0);
    const span = Math.max(Math.abs(lo), Math.abs(hi), 0.01) * 1.6;
    const px = (v) => Math.max(0, Math.min(100, 50 + (v / span) * 50));
    compareHTML = `<div class="eval-stats">
        <div class="eval-stat"><b>${num(c.datasets["A_含重复"] && c.datasets["A_含重复"]["mAP@0.5"])}</b><span>A 含重复</span></div>
        <div class="eval-stat"><b>${num(c.datasets["B_去重后"] && c.datasets["B_去重后"]["mAP@0.5"])}</b><span>B 去重后</span></div>
        <div class="eval-stat"><b>${delta > 0 ? "+" : ""}${delta}</b><span>差值 Δ</span></div>
      </div>
      <div class="ci-bar" aria-label="95% 置信区间"><span class="ci-zero" style="left:50%"></span><span class="ci-range" style="left:${px(lo)}%;width:${Math.max(2, px(hi) - px(lo))}%"></span><span class="ci-mid" style="left:${px(delta)}%"></span></div>
      <p class="eval-note">bootstrap 95% CI [${lo}, ${hi}] · <b>${esc(c.significance || "—")}</b> · 污染检查：重复 ${num(c.contamination && c.contamination.duplicateImages)} 张（${pct(c.contamination && c.contamination.duplicateRate)}）</p>`;
  }

  const cm = d && d.cocoMap;
  let cocoHTML = "";
  if (cm && Array.isArray(cm.results) && cm.results.length) {
    const fine = cm.results.find((r) => r.label === "fine_tuned");
    const base = cm.results.find((r) => r.label === "pretrained");
    const main = fine || base;
    cocoHTML = `<div class="eval-stats">
         <div class="eval-stat"><b>${main ? num(main.mAP50) : "—"}</b><span>mAP@0.5</span></div>
         <div class="eval-stat"><b>${main ? num(main.mAP50_95 ?? main["mAP50-95"]) : "—"}</b><span>mAP@0.5:0.95</span></div>
         <div class="eval-stat"><b>${cm.delta ? (num(cm.delta.mAP50, 0) > 0 ? "+" : "") + num(cm.delta.mAP50, 0) : "—"}</b><span>微调 ΔmAP@0.5</span></div>
       </div>
       <p class="eval-note">${fine ? "微调模型 vs 预训练基线" : "预训练基线（尚未微调）"} · GT：instances_test.json · 共 ${cm.images} 张 · 预测 ${cm.results.reduce((n, r) => n + (r.num_predictions || 0), 0)} 个框</p>`;
  }
  const sim = d && d.sim && (d.sim.drive || d.sim.arm || d.sim.bc) ? d.sim : null;
  const sr = (x, i) => {
    if (!x || !Array.isArray(x.iterations) || !x.iterations[i]) return "—";
    const it = x.iterations[i];
    const v = num(it.test_success_rate ?? it.success_rate, null);
    return v == null ? "—" : `${Math.round(v * 100)}%`;
  };
  const dist = (x, i) => (x && Array.isArray(x.iterations) && x.iterations[i] ? num(x.iterations[i].avg_distance) : "—");
  const simHTML = sim
    ? `<div class="eval-stats">
         <div class="eval-stat"><b>${sr(sim.drive, 0)}→${sr(sim.drive, 1)}</b><span>MetaDrive 成功率</span></div>
         <div class="eval-stat"><b>${num((sim.drive && sim.drive.bad_cases) || (sim.arm && sim.arm.bad_cases), 0)}</b><span>采集坏例</span></div>
         <div class="eval-stat"><b>${dist(sim.arm, 0)}→${dist(sim.arm, 1)}</b><span>机械臂距离</span></div>
         <div class="eval-stat"><b>${sr(sim.bc, 0)}→${sr(sim.bc, 1)}</b><span>BC 成功率</span></div>
       </div>
       <p class="eval-note">${sim.drive ? `MetaDrive 驾驶（SSS 场景）：弱增益规则 → 坏例驱动参数调整，成功率 Δ ${pct(sim.drive.delta_success)}（${esc(sim.drive.verdict || "—")}）；` : ""}${sim.arm ? `MuJoCo Reacher 机械臂：随机 → PD 控制，平均距离 Δ ${num(sim.arm.delta_distance)}（${esc(sim.arm.verdict || "—")}）。` : ""}${sim.bc ? `BC 独立测试集对比，专家天花板 ${pct(sim.bc.expert_ceiling)}（${esc(sim.bc.verdict || "—")}）。` : ""}坏例 JSONL 已入账，可回灌评测集。</p>`
    : "";

  const contamHTML = ct
    ? `<div class="eval-stats"><div class="eval-stat"><b>${pct(ct.contaminationRate)}</b><span>污染率</span></div><div class="eval-stat"><b>${num(ct.contaminatedEvals)}</b><span>命中条数</span></div><div class="eval-stat"><b>${esc(ct.verdict || "—")}</b><span>结论</span></div></div>
       ${(ct.pairs || []).length ? `<div class="io-list">${ct.pairs.slice(0, 5).map((p) => `<div class="io-item"><span class="io-path">${esc(p.eval)}…</span><span class="io-val">≈ ${esc((p.corpus || []).join(", "))}</span></div>`).join("")}</div>` : `<p class="io-empty">未发现训练/评测近重复。</p>`}`
    : "";

  const regHTML = rg && rg.current
    ? `<div class="eval-stats"><div class="eval-stat"><b>${num(rg.current["mAP@0.5"])}</b><span>当前</span></div><div class="eval-stat"><b>${rg.delta == null ? "—" : (num(rg.delta, 0) > 0 ? "+" : "") + num(rg.delta, 0)}</b><span>对比基线</span></div><div class="eval-stat"><b>${esc(rg.status || "—")}</b><span>门禁</span></div></div>
       <p class="eval-note">阈值 ${num(rg.threshold)}（掉点超过即失败）· ${rg.passed ? "通过" : "失败，禁止上线"}</p>`
    : "";

  return `<div class="page-head">
    <div class="kicker"><span>评测工作台</span><span class="kicker-sep">/</span><span class="kicker-cn">指标 · 对照 · 污染 · 门禁</span></div>
    <h1 class="page-title">评测工作台</h1>
    <p class="page-lead">数据改动到底让模型变好没有？这里是四个证据面：指标本身、对照实验与置信区间、评测集污染、回归门禁。数据来自当前项目的评测资产，按版本入账。</p>
    <div class="proj-stats" style="margin-top:var(--sp-3)"><span>当前项目 <b>${esc((state.projectDetail && state.projectDetail.project && state.projectDetail.project.name) || "—")}</b></span>${d ? `<span>评测资产 <b>${esc((state.projectDetail?.assets || []).filter((a) => a.stage === "eval" || a.stage === "sim").length)}</b> 项（按节点各取最新版）</span>` : ""}</div>
  </div>
  ${loading ? `<p class="io-empty">正在读取评测资产…</p>` : ""}
  <section class="section">
    <div class="section-head"><h2 class="section-title">评测指标</h2><span class="section-note">KITTI 真值 + 模拟预测 · 逐类 AP</span></div>
    ${evalCard("手算 mAP / IoU", "k6-map", metricsHTML, "还没有指标结果。运行「手算 mAP / IoU」作业后自动入账。")}
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">COCO 真实 mAP</h2><span class="section-note">pycocotools · 微调 vs 预训练</span></div>
    ${evalCard("检测指标（真实 GT）", "k6-coco-map", cocoHTML, "还没有 COCO 评测结果。运行「COCO 真实 mAP 评测」作业（需先完成 COCO 建集与微调）。")}
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">对照实验</h2><span class="section-note">含重复 vs 去重 · bootstrap 95% CI</span></div>
    ${evalCard("数据改动 → 指标变化", "k6-compare", compareHTML, "还没有对照实验结果。运行「对照实验 + 置信区间」作业。")}
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">污染扫描</h2><span class="section-note">训练语料 × 评测集 · MinHash</span></div>
    ${evalCard("评测集污染检查", "k4-contamination", contamHTML, "还没有污染扫描结果。运行「评测集污染扫描」作业。")}
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">回归门禁</h2><span class="section-note">固定评测集 × 基线 · 掉点阈值</span></div>
    ${evalCard("数据上线前的回归防护", "k6-regression", regHTML, "还没有回归结果。运行「回归门禁」作业；首次运行会建立基线。")}
  </section>
  <section class="section">
    <div class="section-head"><h2 class="section-title">仿真验证</h2><span class="section-note">MetaDrive 驾驶 × MuJoCo 机械臂 · 坏例采集 → 调整 → 重跑</span></div>
    ${evalCard("仿真闭环得分", "k7-sim", simHTML, "还没有仿真结果。运行「MetaDrive 驾驶仿真闭环」与「MuJoCo 机械臂仿真闭环」作业。")}
  </section>`;
}

function viewCode() {
  const entries = state.code.entries;
  if (!entries) return `<div class="page-head"><div class="kicker"><span>作业代码</span></div><h1 class="page-title">作业代码</h1><p class="page-lead">正在读取代码目录…</p></div>`;
  const q = String(state.code.search || "").toLowerCase();
  const match = (e) => !q || e.path.toLowerCase().includes(q) || (e.jobs || []).some((j) => (j.title || "").toLowerCase().includes(q));
  const tiers = [
    { id: 1, name: "可编辑 · 算法/数据工程代码", note: "按项目改算法、格式、模型、阈值" },
    { id: 2, name: "只读 · 胶水与集成代码", note: "查看用，不建议每张卡都改" },
    { id: 3, name: "只读 · 固定管道", note: "下载/编排/盘点等，一般不动" },
  ];
  const stageName = (id) => (STAGES.find((x) => x.id === id) || {}).name || id || "其他";
  const rows = (list) =>
    list
      .map(
        (e) => `<tr>
        <td class="mono">${esc(e.path)}</td>
        <td>${esc(e.lang)} · ${e.lines} 行</td>
        <td>${(e.jobs || []).slice(0, 3).map((j) => esc(j.title || j.id)).join("、")}${(e.jobs || []).length > 3 ? "…" : ""}</td>
        <td>${esc(stageName(e.stage))}</td>
        <td class="row-actions"><button class="btn btn-quiet btn-sm" data-code-path="${esc(e.path)}" type="button">查看</button>${e.editable ? `<button class="btn btn-quiet btn-sm" data-code-path="${esc(e.path)}" data-code-edit="1" type="button">编辑</button>` : ""}</td>
      </tr>`
      ).join("");
  const sections = renderCodeSections();
  return `<div class="page-head">
    <div class="kicker"><span>作业代码</span><span class="kicker-sep">/</span><span class="kicker-cn">卡片背后的 Python / YOLO / Spark / Flink / dbt</span></div>
    <h1 class="page-title">作业代码</h1>
    <p class="page-lead">这里列出作业卡背后的全部代码：第一档是可随项目改写的算法与数据工程代码（在线编辑，保存前做语法检查并自动备份）；第二档为胶水与集成代码（只读）；第三档为固定管道。点「查看」在抽屉里阅读，可编辑的条目点「编辑」。</p>
    <div class="code-toolbar">
      <input id="code-search" class="code-search" type="search" placeholder="搜索文件路径或卡片名…" value="${esc(state.code.search || "")}" aria-label="搜索代码">
      <span class="section-note">${entries.length} 个代码文件 · 可编辑 ${entries.filter((e) => e.editable).length} 个</span>
    </div>
  </div>
  <div id="code-sections">${sections}</div>`;
}

function renderCodeSections() {
  const entries = state.code.entries;
  if (!entries) return `<div class="empty">正在读取代码目录…</div>`;
  const q = String(state.code.search || "").toLowerCase();
  const match = (e) => !q || e.path.toLowerCase().includes(q) || (e.jobs || []).some((j) => (j.title || "").toLowerCase().includes(q));
  const stageName = (id) => (STAGES.find((x) => x.id === id) || {}).name || id || "其他";
  const rows = (list) =>
    list
      .map(
        (e) => `<tr>
        <td class="mono">${esc(e.path)}</td>
        <td>${esc(e.lang)} · ${e.lines} 行</td>
        <td>${(e.jobs || []).slice(0, 3).map((j) => esc(j.title || j.id)).join("、")}${(e.jobs || []).length > 3 ? "…" : ""}</td>
        <td>${esc(stageName(e.stage))}</td>
        <td class="row-actions"><button class="btn btn-quiet btn-sm" data-code-path="${esc(e.path)}" type="button">查看</button>${e.editable ? `<button class="btn btn-quiet btn-sm" data-code-path="${esc(e.path)}" data-code-edit="1" type="button">编辑</button>` : ""}</td>
      </tr>`
      ).join("");
  const tiers = [
    { id: 1, name: "可编辑 · 算法/数据工程代码", note: "按项目改算法、格式、模型、阈值" },
    { id: 2, name: "只读 · 胶水与集成代码", note: "查看用，不建议每张卡都改" },
    { id: 3, name: "只读 · 固定管道", note: "下载/编排/盘点等，一般不动" },
  ];
  const sections = tiers
    .map((t) => {
      const list = entries.filter((e) => e.tier === t.id && match(e));
      if (!list.length) return "";
      return `<section class="section">
        <div class="section-head"><h2 class="section-title">${esc(t.name)}</h2><span class="section-note">${esc(t.note)} · ${list.length} 个文件</span></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>代码文件</th><th>语言 / 行数</th><th>关联卡片</th><th>站</th><th></th></tr></thead><tbody>${rows(list)}</tbody></table></div>
      </section>`;
    })
    .join("");
  return sections || `<div class="empty"><b>没有匹配的代码</b>换个关键字试试。</div>`;
}

// ── 抽屉与日志 ───────────────────────────────────────────────────
function openDrawer(runId) {
  closeDrawer();
  closeAssetDrawer();
  closeCodeDrawer();
  const backdrop = document.createElement("div");
  backdrop.className = "drawer-backdrop";
  backdrop.id = "drawer-backdrop";
  backdrop.addEventListener("click", closeDrawer);
  document.getElementById("drawer-root").appendChild(backdrop);

  const el = document.createElement("aside");
  el.className = "drawer";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-modal", "true");
  el.setAttribute("aria-label", "作业日志");
  el.innerHTML = `
    <div class="drawer-head">
      <div class="drawer-title-wrap">
        <div class="drawer-title" id="drawer-title">作业日志</div>
        <div class="drawer-meta" id="drawer-meta"></div>
      </div>
      <button class="btn btn-quiet drawer-close" id="drawer-close" type="button" aria-label="关闭日志">${ICON.close}</button>
    </div>
    <div class="log" id="drawer-log" tabindex="0"><span class="log-empty">正在读取日志…</span></div>
    <div class="drawer-foot" id="drawer-foot"></div>`;
  document.getElementById("drawer-root").appendChild(el);
  requestAnimationFrame(() => {
    backdrop.classList.add("is-open");
    el.classList.add("is-open");
  });
  document.getElementById("drawer-close").addEventListener("click", closeDrawer);

  state.drawer.runId = runId;
  state.drawer.status = null;
  state.drawer.autoScroll = true;
  loadRunLog(runId);
}

let runLogReq = 0;
async function loadRunLog(runId) {
  const req = ++runLogReq;
  const logEl = document.getElementById("drawer-log");
  if (!logEl) return;
  try {
    const d = await getJSON(`/api/runs/${runId}`);
    // D1：期间又打开了别的运行（或关掉了抽屉）——丢弃本响应
    if (req !== runLogReq || state.drawer.runId !== runId || !document.getElementById("drawer-log")) return;
    const run = d.run;
    document.getElementById("drawer-title").textContent = run.jobTitle || run.jobId;
    const params = run.params && Object.keys(run.params).length
      ? `<span>参数 ${esc(Object.entries(run.params).map(([k, v]) => `${k}=${v}`).join(" · "))}</span>`
      : "";
    const effIn = effInputs(run.inputs);
    const runInputs = effIn.length ? `<span>输入 ${esc(effIn.map((i) => `${i.key}=${inputTagJS(i)}`).join(" · "))}</span>` : "";
    const runCode = `<span title="${esc((run.code && run.code.patch) || "")}">代码 ${esc(codeTagJS(run.code))}</span>`;
    document.getElementById("drawer-meta").innerHTML =
      `<span>${esc(run.runId)}</span><span>${esc(stageTitleOf(run.stage))}</span><span>${hhmmss(run.startedAt)} 开始</span>${params}${runInputs}${runCode}<span class="${run.status === "running" ? "chip chip-run" : run.status === "success" ? (run.gateFailed ? "chip chip-warn" : "chip") : "chip chip-err"}" data-run-status>${run.gateFailed ? "完成 · 门禁不通过" : statusText(run.status)}</span>`;
    logEl.innerHTML = "";
    if (d.logTail) appendLog(d.logTail);
    renderDrawerFoot(run);
    if (run.status === "running") streamLog(runId, Number(d.logTailFrom) || 0);
    else scrollToError();
  } catch (e) {
    if (req !== runLogReq || state.drawer.runId !== runId) return;
    const el = document.getElementById("drawer-log");
    if (el) el.innerHTML = `<span class="log-err">读取失败：${esc(e.message)}</span>`;
  }
}

function statusText(s) {
  return s === "running" ? "运行中" : s === "success" ? "成功" : s === "error" ? "失败" : s;
}

function appendLog(text) {
  const logEl = document.getElementById("drawer-log");
  if (!logEl || !text) return;
  const frag = document.createDocumentFragment();
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    if (!raw && i === lines.length - 1) continue;
    const span = document.createElement("span");
    span.className = "log-line" + (/(error|exception|traceback|失败|✗|Operation not permitted)/i.test(raw) ? " is-err" : "");
    span.textContent = raw + (i < lines.length - 1 ? "\n" : "");
    frag.appendChild(span);
  }
  logEl.appendChild(frag);
  while (logEl.childElementCount > 3000) logEl.firstElementChild.remove();
  if (state.drawer.autoScroll) logEl.scrollTop = logEl.scrollHeight;
}

function renderDrawerFoot(run) {
  const foot = document.getElementById("drawer-foot");
  if (!foot) return;
  if (run.status === "running") {
    foot.innerHTML = `<button class="btn btn-danger" data-kill-run="${esc(run.runId)}" type="button">${ICON.stop} 停止作业</button>
      <a class="btn" href="/api/runs/${esc(run.runId)}/log" download>下载日志</a>
      <button class="btn btn-quiet" data-close-drawer type="button">收起</button>`;
  } else {
    const verdict = run.conclusion && run.conclusion.verdict;
    const steps = run.status === "success" ? nextStepsFor(run.jobId, runOutcome(run, verdict), []) : [];
    const nextH = steps.length
      ? `<div class="drawer-next"><span class="flow-k">下一步</span>${steps.slice(0, 4).map((s) => `<button class="btn btn-sm" type="button" data-jump-job="${esc(s.id)}" title="${esc(s.why)}">${esc((jobById(s.id) || {}).title || s.id)} →</button>`).join("")}<a class="btn btn-quiet btn-sm" href="#/run/${esc(run.runId)}">看报告</a></div>`
      : run.status === "success" ? "" : `<div class="drawer-next"><span class="flow-k">运行失败</span><span class="next-why">看上面的日志修复后重跑；报告里有失败原因</span></div>`;
    foot.innerHTML = `${nextH}<a class="btn" href="/api/runs/${esc(run.runId)}/log" download>下载日志</a>
      <button class="btn btn-quiet" data-close-drawer type="button">关闭</button>`;
  }
  foot.querySelectorAll("[data-close-drawer]").forEach((b) => b.addEventListener("click", closeDrawer));
}

function streamLog(runId, from, attempt = 0) {
  if (state.drawer.es) state.drawer.es.close();
  if (state.drawer.reconnectTimer) clearTimeout(state.drawer.reconnectTimer);
  state.drawer.offset = Number(from) || 0;
  const es = new EventSource(`/api/runs/${runId}/stream?from=${state.drawer.offset}`);
  state.drawer.es = es;
  es.onopen = () => {
    attempt = 0;
  };
  es.onmessage = (ev) => {
    let data;
    try {
      data = JSON.parse(ev.data);
    } catch {
      return;
    }
    if (data.end) {
      es.close();
      state.drawer.es = null;
      const meta = document.getElementById("drawer-meta");
      const chip = meta && meta.querySelector("[data-run-status]");
      if (chip) {
        chip.textContent = statusText(data.status);
        chip.classList.toggle("chip-run", data.status === "running");
      }
      const run = state.runs.find((r) => r.runId === runId);
      if (run) run.status = data.status === "success" ? "success" : "error";
      // 结束后取最新运行信息（门禁判定、结论）再刷新底栏，给出「下一步」
      Promise.resolve(refreshAll(false))
        .then(() => fetch(`/api/runs/${encodeURIComponent(runId)}`).then((r) => r.json()))
        .then((d) => {
          if (state.drawer.runId === runId && d && d.run) {
            const brief = state.runs.find((r) => r.runId === runId);
            renderDrawerFoot(Object.assign({}, d.run, { conclusion: (brief && brief.conclusion) || d.run.conclusion }));
          }
        })
        .catch(() => {
          /* 底栏刷新失败不影响日志 */
        });
      toast(data.status === "success" ? "作业完成" : "作业失败，日志已标红", data.status === "success" ? "ok" : "err");
      scrollToError();
      return;
    }
    if (data.t) {
      if (typeof data.o === "number") state.drawer.offset = data.o + data.t.length;
      const logEl = document.getElementById("drawer-log");
      const nearBottom = logEl && logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 40;
      state.drawer.autoScroll = nearBottom;
      appendLog(data.t);
    }
  };
  // D3：瞬时断网 / 服务重启后自动重连续传，而不是永久停更
  es.onerror = () => {
    es.close();
    if (state.drawer.es === es) state.drawer.es = null;
    if (state.drawer.runId !== runId || attempt >= 20) return;
    const wait = Math.min(15000, 1000 * 2 ** Math.min(attempt, 4));
    state.drawer.reconnectTimer = setTimeout(() => {
      if (state.drawer.runId === runId && !state.drawer.es) streamLog(runId, state.drawer.offset, attempt + 1);
    }, wait);
  };
}

function scrollToError() {
  const logEl = document.getElementById("drawer-log");
  if (!logEl) return;
  const firstErr = logEl.querySelector(".log-line.is-err");
  if (firstErr) firstErr.scrollIntoView({ block: "center" });
}

function closeDrawer() {
  if (state.drawer.reconnectTimer) clearTimeout(state.drawer.reconnectTimer);
  state.drawer.reconnectTimer = null;
  disposeCodeEditor();
  if (state.drawer.es) {
    state.drawer.es.close();
    state.drawer.es = null;
  }
  // 只清理日志抽屉自己的元素（靠固定 id 精确定位，#drawer-log 所在的 <aside> 和 #drawer-backdrop），
  // 不要无条件清空整个 drawer-root——这会连带删掉其它正隐藏着、等待恢复的抽屉（例如「查看输出」点预览时被 hideOutputDrawer 隐藏但还没销毁的 DOM）
  const log = document.getElementById("drawer-log");
  const logEl = log ? log.closest(".drawer") : null;
  if (logEl) logEl.remove();
  const logBd = document.getElementById("drawer-backdrop");
  if (logBd) logBd.remove();
  state.drawer.runId = null;
}

// ── 对话框与提示 ─────────────────────────────────────────────────
function openDialog({ title, body, confirmText, danger }) {
  const root = document.getElementById("dialog-root");
  return new Promise((resolve) => {
    let done = false;
    const finish = (val) => {
      if (done) return;
      done = true;
      document.removeEventListener("keydown", onKey, true);
      root.innerHTML = "";
      resolve(val);
    };
    const onKey = (e) => {
      if (e.key === "Escape") finish(false);
    };
    document.addEventListener("keydown", onKey, true);
    root.innerHTML = `
      <div class="dialog-backdrop" id="dlg-backdrop">
        <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
          <div class="dialog-title" id="dlg-title">${esc(title)}</div>
          <div class="dialog-body">${body}</div>
          <div class="dialog-actions">
            <button class="btn btn-quiet" id="dlg-cancel" type="button">取消</button>
            <button class="btn ${danger ? "btn-danger" : "btn-primary"}" id="dlg-ok" type="button">${esc(confirmText || "继续")}</button>
          </div>
        </div>
      </div>`;
    document.getElementById("dlg-cancel").addEventListener("click", () => finish(false));
    document.getElementById("dlg-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "dlg-backdrop") finish(false);
    });
    document.getElementById("dlg-ok").addEventListener("click", () => finish(true));
    document.getElementById("dlg-ok").focus();
  });
}

function toast(text, kind) {
  const root = document.getElementById("toast-root");
  const el = document.createElement("div");
  el.className = "toast " + (kind || "");
  el.textContent = text;
  root.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

// ── 行为 ─────────────────────────────────────────────────────────
async function runJob(jobId, card) {
  const job = state.jobs.find((j) => j.id === jobId);
  if (!job) return;
  if (job.warn) {
    const ok = await openDialog({
      title: `运行「${job.title}」`,
      body: `<p>${esc(job.warn)}</p><p style="margin-top:var(--sp-3);color:var(--muted)">运行期间可以随时在日志抽屉里停止。</p>`,
      confirmText: "仍然运行",
    });
    if (!ok) return;
  }
  const params = {};
  const inputs = {};
  if (card) {
    card.querySelectorAll("[data-param]").forEach((inp) => {
      if (inp.type === "checkbox") {
        params[inp.dataset.param] = inp.checked ? "1" : "0";
        return;
      }
      const v = String(inp.value ?? "").trim();
      params[inp.dataset.param] = v === "" ? null : v;
    });
    card.querySelectorAll("[data-input-key]").forEach((sel) => {
      inputs[sel.dataset.inputKey] = sel.value || "latest";
    });
  }
  try {
    const d = await postJSON(`/api/jobs/${jobId}/run`, { projectId: state.currentProjectId, ...params, inputs });
    if (card) card.querySelectorAll("[data-dirty]").forEach((b) => delete b.dataset.dirty);
    toast(`已启动：${job.title}`, "ok");
    openDrawer(d.run.runId);
    refreshAll(false);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function killRun(runId) {
  try {
    const d = await postJSON(`/api/runs/${runId}/kill`, {});
    toast(d && d.marked ? "该运行已标记为中断（进程未跟踪）" : "已发送停止信号", "warn");
    await refreshAll(false);
  } catch (e) {
    toast(e.message, "err");
  }
}

let refreshReq = 0;
let lastRefreshErrorAt = 0;
async function refreshAll(manual) {
  const req = ++refreshReq;
  const pid = state.currentProjectId;
  try {
    const [health, jobs, runs, inventory, artifacts, codeList, inputOptions] = await Promise.all([
      getJSON("/api/health" + (manual ? "?fresh=1" : "")),
      getJSON("/api/jobs?project=" + encodeURIComponent(pid)),
      getJSON("/api/runs?limit=80&project=" + encodeURIComponent(pid)),
      getJSON("/api/inventory"),
      getJSON("/api/artifacts"),
      getJSON("/api/code/list").catch(() => ({ entries: [] })),
      getJSON("/api/input-options?project=" + encodeURIComponent(pid)).catch(() => ({ files: [], dirs: [] })),
    ]);
    if (req !== refreshReq) return; // 后发刷新已作废本响应
    state.health = health;
    state.jobs = jobs.jobs;
    state.runs = runs.runs;
    state.inventory = inventory.inventory;
    state.artifacts = artifacts.files;
    state.code.entries = codeList.entries || [];
    state.inputOptions = { files: inputOptions.files || [], dirs: inputOptions.dirs || [] };
    const byJob = {};
    for (const e of state.code.entries) for (const j of e.jobs || []) if (!byJob[j.id]) byJob[j.id] = e;
    state.code.byJob = byJob;
    renderProbes();
    renderRail(currentHash());
    loadAlerts();
    // 用户正在输入或有弹窗时只做静默更新，避免打断操作
    const active = document.activeElement;
    const typing = (active && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName) && document.getElementById("main").contains(active)) ||
      Boolean(document.querySelector("#main [data-dirty='1']")); // D2：改过但已失焦的表单也算编辑中
    const dialogOpen = document.querySelector("#dialog-root .dialog");
    if (!typing && !dialogOpen) renderView();
  } catch (e) {
    const now = Date.now();
    if (now - lastRefreshErrorAt > 30000) {
      lastRefreshErrorAt = now;
      toast("刷新失败：" + e.message, "err");
    }
  }
}

// 告警横幅：流水线失败 / 门禁未过（未读时显示，点「知道了」全部标记已读）
async function loadAlerts() {
  try {
    const d = await getJSON("/api/alerts");
    const bar = document.getElementById("alert-bar");
    if (!bar) return;
    const unread = (d.alerts || []).filter((a) => !a.read);
    if (!unread.length) {
      bar.hidden = true;
      return;
    }
    const a = unread[0];
    bar.className = `alert-bar is-${a.level === "err" ? "err" : "warn"}`;
    bar.innerHTML = `<b>${esc(a.title)}</b><span>${esc(a.detail || "")}</span>${unread.length > 1 ? `<span class="muted">另有 ${unread.length - 1} 条</span>` : ""}
      ${a.link ? `<a class="btn btn-quiet btn-sm" href="${esc(a.link)}">查看报告</a>` : ""}<button class="btn btn-quiet btn-sm" type="button" data-alert-read>知道了</button>`;
    bar.hidden = false;
    bar.querySelector("[data-alert-read]").onclick = async () => {
      await postJSON("/api/alerts/read", {});
      bar.hidden = true;
    };
  } catch {
    /* 告警读取失败不打扰 */
  }
}

async function loadDs() {
  try {
    const sess = await getJSON("/api/ds/session");
    state.ds.session = sess;
    const proj = await getJSON("/api/ds/projects?pageSize=100&pageNo=1");
    state.ds.projects = (proj.data && proj.data.totalList) || [];
    if (state.ds.selected) await loadDsProjectDetail(state.ds.selected);
    renderView();
  } catch (e) {
    state.ds.session = null;
    state.ds.projects = [];
    renderView();
  }
}

async function loadDsProjectDetail(code) {
  state.ds.selected = code;
  try {
    const [defs, insts] = await Promise.all([
      getJSON(`/api/ds/projects/${code}/process-definition?pageSize=50&pageNo=1`),
      getJSON(`/api/ds/projects/${code}/process-instances?pageSize=20&pageNo=1`),
    ]);
    state.ds.defs = (defs.data && defs.data.totalList) || [];
    state.ds.instances = (insts.data && insts.data.totalList) || [];
  } catch (e) {
    state.ds.defs = [];
    state.ds.instances = [];
    toast("读取项目详情失败：" + e.message, "err");
  }
  renderView();
}

async function createDsProject(name) {
  const r = await postForm("/api/ds/projects", { projectName: name, description: "自闭环数据全链路演示项目" });
  if (r && r.code === 0) {
    toast(`项目「${name}」已创建`, "ok");
    await loadDs();
  } else {
    toast("创建失败：" + (r?.msg || "未知错误"), "err");
  }
}

async function startDef(defCode, defName) {
  const code = state.ds.selected;
  if (!code) return;
  try {
    const d = await postJSON(`/api/ds/projects/${code}/executors/start-process-instance`, {
      processDefinitionCode: Number(defCode),
      scheduleTime: "",
      failureStrategy: "CONTINUE",
      warningType: "NONE",
      processInstancePriority: "MEDIUM",
      workerGroup: "default",
      environmentCode: -1,
      taskDependType: "TASK_POST",
      runMode: "RUN_MODE_SERIAL",
      startParams: "",
    });
    if (d.code === 0) {
      toast(`已启动「${defName}」`, "ok");
      setTimeout(() => loadDsProjectDetail(code), 1200);
    } else {
      toast(`启动失败：${d.msg || "调度器拒绝"}`, "err");
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

// ── 运行结论报告页 ───────────────────────────────────────────────
async function loadRunReport(runId) {
  state.runReport = { id: runId, loading: true, error: null, run: null, conclusion: null };
  if (currentHash() === `#/run/${runId}`) renderView();
  try {
    const body = await getJSON(`/api/runs/${runId}`);
    state.runReport = { id: runId, loading: false, error: null, run: body.run || null, conclusion: (body.run && body.run.conclusion) || null };
  } catch (e) {
    state.runReport = { id: runId, loading: false, error: e.message, run: null, conclusion: null };
  }
  if (currentHash() === `#/run/${runId}`) renderView();
}

function reportChartHTML(spec) {
  try {
    return `<figure class="chart-box">${window.SDCCharts ? window.SDCCharts.renderSVG(spec, "zh") : ""}</figure>`;
  } catch {
    return "";
  }
}

function viewRunReport(runId) {
  const st = state.runReport;
  const back = `<p class="crumb"><a href="#/observe">← 观测中心</a></p>`;
  if (!st || st.id !== runId || st.loading) {
    return `<div class="report">${back}<h1 class="page-title">运行结论</h1><p class="empty-hint">正在生成结论报告…</p></div>`;
  }
  if (st.error) {
    return `<div class="report">${back}<h1 class="page-title">运行结论</h1><div class="error-board"><p>${esc(st.error)}</p><button class="btn btn-quiet" data-report-retry="${esc(runId)}" type="button">重试</button></div></div>`;
  }
  const run = st.run;
  const c = st.conclusion;
  if (!run || !c) {
    return `<div class="report">${back}<h1 class="page-title">运行结论</h1><p class="empty-hint">该运行还没有结论。</p></div>`;
  }
  const inputs = effInputs(c.inputs).map((i) => `${esc(i.key)}=${esc(inputTagJS(i))}`).join(" · ");
  const kpis = (c.metrics || [])
    .map(
      (m) => `<div class="report-kpi${m.good === true ? " good" : m.good === false ? " bad" : ""}"><div class="v">${esc(m.display != null ? m.display : m.value)}${m.unit ? " " + esc(m.unit) : ""}</div><div class="l">${esc(labelZh(m.label))}</div></div>`
    )
    .join("");
  const charts = (c.charts || []).map(reportChartHTML).join("");
  const caveats = (c.caveats || [])
    .map((x) => `<li>${esc(labelZh(x))}${labelEn(x) ? `<br><span style="color:var(--muted)">${esc(labelEn(x))}</span>` : ""}</li>`)
    .join("");
  const keyPoints = (c.keyPoints || []).map((x) => {
    const en = (v) => labelEn(v) ? `<br><span class="en">${esc(labelEn(v))}</span>` : "";
    if (x && x.point) return `<li><b>${esc(labelZh(x.point))}</b>${en(x.point)}<div class="next-why">判断：${esc(labelZh(x.meaning))}${en(x.meaning)}</div><div class="next-why">下一步：${esc(labelZh(x.suggestion))}${en(x.suggestion)}</div></li>`;
    return `<li>${esc(labelZh(x))}${en(x)}</li>`;
  }).join("");
  const outcome = runOutcome(run, c.verdict);
  const steps = run.status === "success" ? nextStepsFor(c.jobId, outcome, c.nextActions) : [{ id: c.jobId, why: "运行失败：看日志修复后重跑本步", src: "重跑" }];
  const actions = steps
    .map((s) => `<button class="btn btn-quiet" type="button" data-jump-job="${esc(s.id)}" title="${esc(s.src)}">${esc((jobById(s.id) || {}).title || s.id)} →</button><span class="next-why">${esc(s.why)}</span>`)
    .join("");
  const usedUp = effInputs(c.inputs).filter((i) => i.runId);
  const prevSteps = usedUp.length
    ? usedUp.map((i) => `<li><b>${esc(i.key)}</b> ← ${flowChip(i.node)} ${esc(inputTagJS(i))} · <a href="#/run/${esc(i.runId)}">它的报告</a></li>`).join("")
    : (jobById(c.jobId) ? flowOf(jobById(c.jobId)).up.filter((u) => u.kind === "need").map((u) => `<li>${flowChip(u.id)}<span class="next-why">前置作业（本次没有版本化输入记录）</span></li>`).join("") : "");
  const llm = c.llm || { status: "disabled" };
  const aiBlock =
    llm.status === "ready" && llm.narration
      ? `<div class="report-ai"><div class="tag">AI 解读 · ${esc(llm.engine || "DeepSeek")} · 仅供参考</div><p>${esc(labelZh({ zh: llm.narration.zh.interpretation, en: llm.narration.en.interpretation }) || "")}</p><p class="en">${esc(llm.narration.en.interpretation)}</p>${llm.narration.zh.caveats && llm.narration.zh.caveats.length ? `<p class="en">注意：${esc(llm.narration.zh.caveats.join("；"))}</p>` : ""}</div>`
      : `<div class="report-ai"><div class="tag">AI 解读</div><p>${esc(llm.reason || "未生成 AI 解读（LLM 未配置或生成失败），以上为确定性事实结论。")}</p></div>`;
  return `<div class="report">
    <p class="crumb"><a href="#/observe">← 观测中心</a></p>
    <div class="kicker">运行结论报告 · ${esc(c.jobId)} · ${esc(c.runId)}</div>
    <h1 class="page-title">${esc(c.jobTitle || run.jobTitle || c.jobId)}</h1>
    <div class="report-head"><div class="meta">
      ${verdictBadge(c.verdict)}
      ${trustBadge(c.trust && c.trust.level)}
      <span>运行${esc(statusText(run.status))}</span>
      <span>${esc(c.stageTitle || stageTitleOf(c.stage))}</span>
      <span>运行于 ${esc(fmtDateTime(c.startedAt || run.startedAt))}</span>
      <span>结论生成于 ${esc(fmtDateTime(c.generatedAt))}</span>
      ${inputs ? `<span>输入：${inputs}</span>` : ""}
    </div>
    ${c.gate ? `<p class="report-gate">判定规则：${esc(labelZh(c.gate))}<span class="en">${esc(labelEn(c.gate))}</span></p>` : ""}
    </div>
    ${trustSectionHTML(c.trust && Object.assign({}, c.trust, { atRun: c.trustAtRun }))}
    <h2 class="section-title">结论 / Conclusion</h2>
    <p class="conclusion-headline">${esc(labelZh(c.headline))}<span class="en">${esc(labelEn(c.headline))}</span></p>
    ${kpis ? `<div class="report-kpis">${kpis}</div>` : ""}
    ${charts ? `<div class="report-charts">${charts}</div>` : ""}
    <h2 class="section-title">数据解读</h2>
    <div class="report-interpret">${esc(labelZh(c.interpretation))}<span class="en">${esc(labelEn(c.interpretation))}</span></div>
    ${keyPoints ? `<h2 class="section-title">关键事项</h2><ul class="flow-list">${keyPoints}</ul>` : ""}
    ${aiBlock}
    ${caveats ? `<h3 class="section-title">边界与注意事项</h3><ul class="caveat-list">${caveats}</ul>` : ""}
    <h3 class="section-title">上一步（本次实际用到的上游）</h3>${prevSteps ? `<ul class="flow-list">${prevSteps}</ul>` : `<p class="empty-hint">起点作业，没有上游。</p>`}
    <h3 class="section-title">下一步${run.status === "success" ? `（本次${outcome === "pass" ? "通过" : "不通过"}，据此推荐）` : ""}</h3>${actions ? `<div class="report-actions report-next">${actions}</div>` : `<p class="empty-hint">链路终点。</p>`}
    <h2 class="section-title">证据</h2>
    <div class="report-evidence">runId: ${esc(c.runId)}<br>${effInputs(c.inputs).map((i) => `${esc(i.key)}=${esc(inputTagJS(i))}${esc(upstreamTagJS(i))}${i.path ? `（${esc(i.path)}）` : ""}`).join("<br>")}<br>代码：${esc(codeTagJS(c.code || run.code))}${(c.code || run.code || {}).patch ? `（${esc((c.code || run.code).patch)}）` : ""}${c.resolvedCmd || run.resolvedCmd ? `<br>实际命令：${esc(c.resolvedCmd || run.resolvedCmd)}` : ""}</div>
    <div class="report-actions">
      <a class="btn" href="/api/runs/${esc(c.runId)}/report.html" target="_blank" rel="noopener">导出独立 HTML 报告</a>
      <button class="btn btn-quiet" type="button" data-open-run="${esc(c.runId)}">查看运行日志</button>
    </div>
  </div>`;
}

// ── 路由与渲染 ───────────────────────────────────────────────────
function currentHash() {
  return location.hash || "#/";
}

function renderView() {
  const h = currentHash();
  document.body.classList.toggle("rail-collapsed", h === "#/labs" && localStorage.getItem("sdc.railCollapsed") === "1"); // 管线栏折叠只在实战教程页生效，切到其它页面自动展开
  const main = document.getElementById("main");
  if (h === "#/stage/storage") {
    if (state.services === null) loadServices();
    if (state.iceberg.namespaces === null) loadIceberg();
  }
  if (h === "#/data" && state.projects === null) loadProjects();
  if (h === "#/eval") {
    if (state.projectDetail === null) loadProjectDetail(state.currentProjectId);
    const d = state.projectDetail;
    if (d && d.assets && !state.evalLoading) {
      const simAssets = d.assets.filter((a) => a.stage === "eval" || a.stage === "sim");
      const sig = simAssets.map((a) => a.id).sort().join(",");
      const stale = !state.evalData || state.evalData.projectId !== state.currentProjectId || state.evalData.sig !== sig;
      if (!simAssets.length) state.evalData = null;
      else if (stale) loadEvalData();
    }
  }
  const dbtMatch = h.match(/^#\/dbt\/([\w-]+)(?:\?instance=(\d+))?$/);
  if (dbtMatch) {
    const ds = state.dbtCases;
    if (!ds || ds.pid !== dbtMatch[1] || ds.instance !== (dbtMatch[2] || null)) loadDbtCases(dbtMatch[1], dbtMatch[2] || null);
  }
  const pipeMatch = h.match(/^#\/pipeline\/([\w-]+)\/(\d+)(?:\?vs=(\d+))?$/);
  if (pipeMatch) {
    const pv = Number(pipeMatch[2]);
    const pvs = pipeMatch[3] ? Number(pipeMatch[3]) : null;
    const ps = state.pipeReport;
    if (!ps || ps.pid !== pipeMatch[1] || ps.version !== pv || ps.vs !== pvs) loadPipeReport(pipeMatch[1], pv, pvs);
  }
  const runReportMatch = h.match(/^#\/run\/([\w-]+)$/);
  if (runReportMatch && (!state.runReport || state.runReport.id !== runReportMatch[1] || (!state.runReport.loading && !state.runReport.run && !state.runReport.error)) && !state.runReport?.loading) {
    loadRunReport(runReportMatch[1]);
  }
  const dataDetail = h.match(/^#\/data\/([\w-]+)$/);
  if (dataDetail && (!state.projectDetail || !state.projectDetail.project || state.projectDetail.project.id !== dataDetail[1]) && !state.projectDetail?.loading) {
    loadProjectDetail(dataDetail[1]);
  }
  if (dataDetail && state.orch.projectId !== dataDetail[1] && !state.orch.loading) loadOrchestration(dataDetail[1]);
  if (h.startsWith("#/stage/") && state.projectDetail === null) {
    loadProjectDetail(state.currentProjectId);
  }
  if (h === "#/code") {
    if (!state.code.entries) loadCodeEntries().finally(() => renderView());
    setMain(viewCode());
  } else if (h === "#/eval") {
    setMain(viewEval());
  } else if (h === "#/labs") {
    setMain(viewLabs());
  } else if (h === "#/knowledge") {
    setMain(viewKnowledge());
  } else if (dbtMatch) {
    setMain(viewDbtCases(dbtMatch[1], dbtMatch[2] || null));
  } else if (pipeMatch) {
    setMain(viewPipelineReport(pipeMatch[1], Number(pipeMatch[2]), pipeMatch[3] ? Number(pipeMatch[3]) : null));
  } else if (runReportMatch) {
    setMain(viewRunReport(runReportMatch[1]));
  } else if (dataDetail) {
    setMain(viewProjectDetail(dataDetail[1]));
  } else if (h === "#/data") {
    setMain(viewProjects());
  } else if (h.startsWith("#/stage/")) {
    setMain(viewStage(h.slice("#/stage/".length)));
    requestAnimationFrame(focusJobCard);
  } else if (h === "#/orchestration") {
    setMain(viewOrchestration());
  } else if (h === "#/observe") {
    setMain(viewObserve());
  } else if (h === "#/about") {
    setMain(viewAbout());
  } else {
    setMain(viewOverview());
  }
  // 内容没变、跳过了重画：DOM 上的事件还在，不能重复绑定
  if (!mainSkipped) bindViewEvents();
}

function bindViewEvents() {
  const main = document.getElementById("main");
  main.querySelectorAll("[data-params-toggle]").forEach((b) =>
    b.addEventListener("click", () => {
      const box = b.closest("[data-params]");
      if (!box) return;
      const open = box.classList.toggle("is-open");
      if (!state.paramsOpen) state.paramsOpen = {};
      state.paramsOpen[`${box.dataset.paramsJob}:${box.dataset.paramsKind || "params"}`] = open;
      b.setAttribute("aria-expanded", String(open));
      const n = box.dataset.flowCount || box.querySelectorAll("[data-param], [data-input-key]").length;
      b.textContent = open ? "收起" : `展开 ${n} 项`;
    })
  );
  main.querySelectorAll("[data-params]").forEach((box) => {
    const summary = box.querySelector("[data-params-summary]");
    const keys = (() => {
      try {
        return JSON.parse(box.dataset.keys || "[]");
      } catch {
        return [];
      }
    })();
    if (!summary || !keys.length) return;
    const read = (k) => {
      const p = box.querySelector(`[data-param="${k}"]`);
      if (p) return p.type === "checkbox" ? (p.checked ? "1" : "0") : p.value || "—";
      const i = box.querySelector(`[data-input-key="${k}"]`);
      if (i) return i.value === "none" ? "不使用" : i.value;
      return "";
    };
    const update = () => {
      summary.textContent = keys
        .map((k) => ({ k, v: read(k) }))
        .filter((x) => x.v)
        .map((x) => `${x.k}=${x.v}`)
        .join(" · ");
    };
    const dirty = () => {
      box.dataset.dirty = "1"; // D2：失焦后轮询也不整页重画，保住还没点「运行」的改动
      update();
    };
    box.querySelectorAll("[data-param]").forEach((inp) => inp.addEventListener("input", dirty));
    box.querySelectorAll("[data-input-key]").forEach((sel) => sel.addEventListener("change", dirty));
  });
  main.querySelectorAll("[data-track-filter]").forEach((b) =>
    b.addEventListener("click", () => {
      state.stageTrack = b.dataset.trackFilter;
      renderView();
    })
  );
  main.querySelectorAll("[data-report-jump]").forEach((b) =>
    b.addEventListener("click", () => {
      const stage = b.dataset.reportJump;
      if (stage) location.hash = `#/stage/${stage}`;
      else location.hash = "#/observe";
    })
  );
  main.querySelectorAll("[data-report-retry]").forEach((b) =>
    b.addEventListener("click", () => loadRunReport(b.dataset.reportRetry))
  );
  main.querySelectorAll("[data-code-job]").forEach((b) =>
    b.addEventListener("click", () => openCode(state.code.byJob[b.dataset.codeJob] ? state.code.byJob[b.dataset.codeJob].path : "", b.dataset.codeEdit ? "edit" : "view"))
  );
  main.querySelectorAll("[data-code-path]").forEach((b) =>
    b.addEventListener("click", () => openCode(b.dataset.codePath, b.dataset.codeEdit ? "edit" : "view"))
  );
  const codeSearch = document.getElementById("code-search");
  if (codeSearch && !codeSearch.dataset.bound) {
    codeSearch.dataset.bound = "1";
    let composing = false;
    let timer = null;
    const apply = () => {
      const box = document.getElementById("code-sections");
      if (!box) return;
      box.innerHTML = renderCodeSections();
      box.querySelectorAll("[data-code-path]").forEach((b) =>
        b.addEventListener("click", () => openCode(b.dataset.codePath, b.dataset.codeEdit ? "edit" : "view"))
      );
    };
    codeSearch.addEventListener("compositionstart", () => {
      composing = true;
    });
    codeSearch.addEventListener("compositionend", () => {
      composing = false;
      if (timer) clearTimeout(timer);
      state.code.search = codeSearch.value;
      apply();
    });
    codeSearch.addEventListener("input", () => {
      state.code.search = codeSearch.value;
      if (composing) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(apply, 200);
    });
  }
  main.querySelectorAll("[data-run-outputs]").forEach((b) => b.addEventListener("click", () => openRunOutputs(b.dataset.runOutputs, b.dataset.runOutputJob || "作业")));
  main.querySelectorAll("[data-conclusion-run]").forEach((b) =>
    b.addEventListener("click", () => openConclusionDialog(b.dataset.conclusionRun, b.dataset.conclusionJob))
  );
  main.querySelectorAll("[data-orch-wf]").forEach((sel) =>
    sel.addEventListener("change", () => {
      state.orch.workflow = sel.value;
      state.orch.instance = null;
      loadOrchestration(state.orch.projectId);
    })
  );
  main.querySelectorAll("[data-orch-inst]").forEach((sel) =>
    sel.addEventListener("change", () => {
      state.orch.instance = sel.value; // "" = 不叠加
      loadOrchestration(state.orch.projectId);
    })
  );
  main.querySelectorAll("[data-orch-run]").forEach((b) => b.addEventListener("click", () => runOrchestration(b.dataset.orchRun, b.dataset.orchName || "项目完整流水线")));
  bindPipeEvents(main);
  bindOrchScroller(main);
  bindDbtCases(main);
  main.querySelectorAll("[data-pr-jump]").forEach((a) =>
    a.addEventListener("click", () => {
      const el = document.getElementById(a.dataset.prJump);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    })
  );
  main.querySelectorAll("[data-orch-goto]").forEach((a) =>
    a.addEventListener("click", () => {
      state.orch.instance = a.dataset.orchGoto;
      loadOrchestration(state.orch.projectId);
    })
  );
  main.querySelectorAll("[data-run-job]").forEach((b) =>
    b.addEventListener("click", () => runJob(b.dataset.runJob, b.closest(".job")))
  );
  main.querySelectorAll("[data-open-run]").forEach((b) => b.addEventListener("click", () => openDrawer(b.dataset.openRun)));
  main.querySelectorAll("[data-kill-run]").forEach((b) => b.addEventListener("click", () => killRun(b.dataset.killRun)));
  main.querySelectorAll("[data-filter-run]").forEach((b) =>
    b.addEventListener("click", () => {
      state.runFilter = b.dataset.filterRun;
      renderView();
    })
  );
  main.querySelectorAll("[data-select-project]").forEach((b) =>
    b.addEventListener("click", () => loadDsProjectDetail(b.dataset.selectProject))
  );
  main.querySelectorAll("[data-start-def]").forEach((b) =>
    b.addEventListener("click", () => startDef(b.dataset.startDef, b.dataset.defName))
  );
  main.querySelectorAll("[data-ds-refresh]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (currentHash() === "#/observe") {
        await refreshAll(true);
        toast("已重新探测", "ok");
      } else {
        await loadDs();
        toast("已重新连接调度器", "ok");
      }
    })
  );
  main.querySelectorAll("[data-svc-action]").forEach((b) =>
    b.addEventListener("click", () => {
      const act = b.dataset.svcAction;
      if (act === "explore") {
        document.getElementById("explore").scrollIntoView({ behavior: "smooth", block: "start" });
        if (state.iceberg.namespaces === null) loadIceberg();
      } else if (act === "workbench") {
        document.getElementById("workbench").scrollIntoView({ behavior: "smooth", block: "start" });
        document.getElementById("wb-sql").focus();
      }
    })
  );
  main.querySelectorAll("[data-ns]").forEach((b) => b.addEventListener("click", () => loadTables(b.dataset.ns)));
  main.querySelectorAll("[data-query-table]").forEach((b) =>
    b.addEventListener("click", () => {
      const ns = state.iceberg.nsSel || "warehouse";
      state.query.sql = `SELECT * FROM iceberg.${ns}.${b.dataset.queryTable} LIMIT 20`;
      state.query.result = null;
      state.query.error = null;
      renderView();
      document.getElementById("workbench").scrollIntoView({ behavior: "smooth", block: "start" });
      document.getElementById("wb-sql").focus();
    })
  );
  main.querySelectorAll("[data-sample-sql]").forEach((b) =>
    b.addEventListener("click", () => {
      state.query.sql = b.dataset.sampleSql;
      state.query.result = null;
      state.query.error = null;
      renderView();
      document.getElementById("wb-sql").focus();
    })
  );
  main.querySelectorAll("[data-run-query]").forEach((b) =>
    b.addEventListener("click", () => {
      const el = document.getElementById("wb-sql");
      runQuery((el && el.value) || state.query.sql || "");
    })
  );
  const editor = document.getElementById("wb-sql");
  if (editor) {
    editor.addEventListener("input", () => {
      state.query.sql = editor.value;
    });
    editor.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        runQuery(editor.value);
      }
    });
  }
  main.querySelectorAll("[data-lab-step]").forEach((b) =>
    b.addEventListener("click", () => {
      const [labId, idx] = b.dataset.labStep.split(":");
      const key = `sdc.lab.${labId}.${idx}`;
      localStorage.setItem(key, localStorage.getItem(key) === "1" ? "0" : "1");
      renderView();
    })
  );
  main.querySelectorAll("[data-toggle-rail]").forEach((b) =>
    b.addEventListener("click", () => {
      const on = document.body.classList.toggle("rail-collapsed"); // body 上加/去掉 class，CSS 负责把管线栏推出去
      localStorage.setItem("sdc.railCollapsed", on ? "1" : "0");
      renderView();
    })
  );
  main.querySelectorAll("[data-toggle-tutnav]").forEach((b) =>
    b.addEventListener("click", () => {
      state.tutNavHidden = !state.tutNavHidden;
      localStorage.setItem("sdc.tutNavHidden", state.tutNavHidden ? "1" : "0");
      renderView();
    })
  );
  main.querySelectorAll("[data-lab-doc]").forEach((b) =>
    b.addEventListener("click", () => {
      state.labDoc = b.dataset.labDoc; // 记住当前文档，定时刷新重画时不会跳回第一篇
      localStorage.setItem("sdc.labDoc", state.labDoc);
      renderView();
    })
  );
  const projForm = main.querySelector("[data-create-proj]");
  if (projForm) {
    projForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const name = (projForm.querySelector("input[name=name]").value || "").trim();
      const desc = (projForm.querySelector("input[name=desc]").value || "").trim();
      if (!name) return;
      createProject(name, desc).catch((err) => toast(err.message, "err"));
    });
  }
  main.querySelectorAll("[data-data-filter]").forEach((b) =>
    b.addEventListener("click", () => {
      state.dataFilter = b.dataset.dataFilter;
      renderView();
    })
  );
  main.querySelectorAll("[data-asset]").forEach((b) => b.addEventListener("click", () => openAsset(b.dataset.asset, "preview")));
  main.querySelectorAll("[data-asset-sql]").forEach((b) => b.addEventListener("click", () => openAsset(b.dataset.assetSql, "sql")));
  main.querySelectorAll("[data-project-edit]").forEach((b) =>
    b.addEventListener("click", () => editProject(b.dataset.projectEdit))
  );
  const form = main.querySelector("[data-create-project]");
  if (form) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = form.querySelector("input[name=projectName]");
      const name = (input.value || "").trim();
      if (!name) return;
      createDsProject(name).catch((err) => toast(err.message, "err"));
    });
  }
}

// ── 初始化 ───────────────────────────────────────────────────────
function onHashChange() {
  document.querySelectorAll("#main [data-dirty]").forEach((b) => delete b.dataset.dirty);
  renderRail(currentHash());
  renderView();
}

function init() {
  getJSON("/api/config")
    .then((cfg) => {
      state.config = cfg;
    })
    .catch(() => {});

  window.addEventListener("hashchange", onHashChange);
  document.getElementById("btn-refresh").addEventListener("click", () => refreshAll(true));
  const projSelect = document.getElementById("proj-select");
  if (projSelect) {
    projSelect.addEventListener("change", () => {
      state.currentProjectId = projSelect.value;
      localStorage.setItem("sdc.project", projSelect.value);
      state.projectDetail = null;
      state.evalData = null;
      state.evalLoading = false;
      state.asset = { id: null, asset: null, project: null, preview: null, previewError: null, loading: false, q: { sql: "", loading: false, error: null, result: null } };
      const p = (state.projects || []).find((x) => x.id === projSelect.value);
      toast(`已切换到项目「${(p && p.name) || projSelect.value}」`, "ok");
      if (location.hash.startsWith("#/data/")) {
        location.hash = "#/data/" + state.currentProjectId;
      }
      refreshAll(false);
    });
  }
  const skip = document.getElementById("skip-link");
  if (skip) {
    skip.addEventListener("click", (e) => {
      e.preventDefault();
      const main = document.getElementById("main");
      if (main) main.focus();
    });
  }
  bindKpEvents();
  bindParamTips();
  loadProjects();
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.drawer.runId) closeDrawer();
  });

  refreshAll(false);
  loadDs();
  setInterval(() => {
    if (document.hidden) return;
    refreshAll(false);
    if (currentHash() === "#/observe" || currentHash() === "#/orchestration") loadDs();
  }, 15000);
  setInterval(() => {
    if (document.hidden) return;
    const m = currentHash().match(/^#\/data\/([\w-]+)$/);
    if (m && state.orch.projectId === m[1] && !state.orch.loading) loadOrchestration(m[1], { soft: true });
  }, 10000);
}

document.addEventListener("DOMContentLoaded", init);
// 调试钩子（仅开发用）
window.__sdc = state;
