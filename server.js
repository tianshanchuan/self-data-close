#!/usr/bin/env node
/**
 * self-data-close 控制台服务
 * 零依赖：静态页面 + 探针 + 作业运行器 + DolphinScheduler 代理 + 数据盘点
 * 用法：node server.js    （默认 http://127.0.0.1:8400）
 */
"use strict";

const http = require("node:http");
const fs = require("node:fs");
const fsp = fs.promises;
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");

// ── 统一配置：项目根目录 .env（KEY=VALUE，# 注释；不覆盖已存在的环境变量）。模板见 .env.example ──
(function loadDotEnv() {
  const f = process.env.SDC_ENV_FILE || path.join(__dirname, ".env");
  let txt = "";
  try {
    txt = fs.readFileSync(f, "utf8");
  } catch {
    return;
  }
  for (const line of txt.split(/\r?\n/)) {
    if (/^\s*#/.test(line)) continue;
    const m = line.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/);
    if (!m) continue;
    let v = m[2];
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
    if (process.env[m[1]] === undefined) process.env[m[1]] = v;
  }
})();

const PORT = Number(process.env.DASHBOARD_PORT || 8400);
const HOST = process.env.DASHBOARD_HOST || "127.0.0.1";
const ROOT = __dirname;
// dataclose 环境包：.env 的 DATACLOSE_DIR → 同级/上两级目录里名为 dataclose 的目录（不再写死某台机器的绝对路径）
const WORK = (() => {
  if (process.env.DATACLOSE_DIR) return path.resolve(process.env.DATACLOSE_DIR);
  for (const c of [path.join(__dirname, "..", "dataclose"), path.join(__dirname, "..", "..", "dataclose")]) {
    if (fs.existsSync(path.join(c, "start.sh"))) return path.resolve(c);
  }
  console.error("[self-data-close] 找不到 dataclose 环境包：请在 .env 里设置 DATACLOSE_DIR");
  return path.resolve(__dirname, "..", "dataclose");
})();
const DATA = path.join(ROOT, "data");
const RUNTMP = path.join(DATA, "tmp");
fs.mkdirSync(RUNTMP, { recursive: true });
const RUNS_DIR = path.join(DATA, "runs");
const ARTIFACTS = path.join(DATA, "artifacts");
const INPUTS = path.join(DATA, "inputs");
const PROJECTS_DIR = path.join(DATA, "projects");
const PROJECTS_FILE = path.join(DATA, "projects.json");
// 「同步主线到 DolphinScheduler」可选的流水线，与 jobs.js 里 orchestrate.ds-sync 的 pipeline 选项、scripts/ds_sync.py 保持一致
const SYNC_PIPELINES = ["mainline", "recipe", "smoke", "surround", "grok", "arith", "novel"];
const VENV_PY = path.join(WORK, ".venv", "bin", "python");
const STATE_FILE = path.join(DATA, "state.json");
const DS_API = process.env.DS_API || "http://127.0.0.1:12345";
const DS_UI = process.env.DS_UI || "http://localhost:25333/dolphinscheduler/ui/";
const DS_USER = process.env.DS_USER || "admin";
const DS_PASS = process.env.DS_PASS || "";  // 不设默认口令：未配置时请写 .env
const TRINO_URL = process.env.TRINO_URL || "http://127.0.0.1:8090";
const REST_URL = process.env.ICEBERG_REST_URL || "http://127.0.0.1:8181";
const JUPYTER_URL = process.env.JUPYTER_URL || "http://127.0.0.1:8890";

const JOBS = require("./jobs.js");
const CONCLUSIONS = require("./conclusions.js");
const LLM = require("./llm.js");
const CHARTS = require("./web/charts.js");
const STARTED_AT = new Date().toISOString();

// ── 代码版本（运行绑定代码版本）────────────────────────────────────
// 每次运行记录 commit / 未提交改动（并落 patch）/ 脚本指纹 / jobs.js 指纹 / 服务启动时的 commit，
// 让任意一次结论都能复原到当时的代码。
function gitOut(args) {
  try {
    const r = spawnSync("git", ["-C", ROOT, ...args], { encoding: "utf8", timeout: 5000, maxBuffer: 16 * 1024 * 1024 });
    return r.status === 0 ? String(r.stdout || "").replace(/\s+$/, "") : null;
  } catch {
    return null;
  }
}
function sha1File(p) {
  try {
    return crypto.createHash("sha1").update(fs.readFileSync(p)).digest("hex").slice(0, 12);
  } catch {
    return null;
  }
}
const SERVER_CODE = { commit: gitOut(["rev-parse", "--short=12", "HEAD"]), at: STARTED_AT };
const CONCLUSION_DIR = path.join(DATA, "conclusions");
fs.mkdirSync(CONCLUSION_DIR, { recursive: true });

// ── 工具 ────────────────────────────────────────────────────────────
// 启动回填：为历史运行补确定性结论（不触发 LLM，避免费用与并发）
async function backfillConclusions() {
  let added = 0;
  for (const run of state.runs) {
    if (run.status !== "success" && run.status !== "error") continue;
    if (run.conclusion) continue;
    if (!run.artifactsDir || !fs.existsSync(run.artifactsDir)) continue;
    try {
      ensureConclusion(run, { llm: false });
      added += 1;
    } catch {
      /* 单个失败不阻塞 */
    }
  }
  if (added) saveState();
  return added;
}

function ensureDataDirs() {
  for (const d of [DATA, RUNS_DIR, ARTIFACTS, INPUTS, PROJECTS_DIR]) fs.mkdirSync(d, { recursive: true });
}

function sendJson(res, code, body) {
  const buf = Buffer.from(JSON.stringify(body));
  res.writeHead(code, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": buf.length,
    "Cache-Control": "no-store",
  });
  res.end(buf);
}

function sendError(res, code, message, extra) {
  sendJson(res, code, Object.assign({ ok: false, error: message }, extra || {}));
}

function readBody(req, limit = 2 * 1024 * 1024) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) {
        reject(new Error("请求体过大"));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

function escPath(p, ctx) {
  return String(p)
    .replace(/\$\{PROJ\}/g, ROOT)
    .replace(/\$\{DATACLOSE\}/g, WORK)
    .replace(/\$\{INPUTS\}/g, (ctx && ctx.inputs) || INPUTS)
    .replace(/\$\{ARTIFACTS\}/g, (ctx && ctx.artifacts) || ARTIFACTS);
}

// 与 bash 一致地展开 ${VAR} / ${VAR:-默认}：支持嵌套默认值，空串按 `:-` 语义视为未设置。
// 仅用于「日志里显示的命令 = 实际生效的命令」；执行仍交给 bash，env 完全相同。
function expandShellVars(str, env) {
  let out = "";
  let i = 0;
  while (i < str.length) {
    if (str[i] === "$" && str[i + 1] === "{") {
      const r = parseShellVarAt(str, i, env);
      if (r) {
        out += r.text;
        i = r.end;
        continue;
      }
    }
    out += str[i];
    i += 1;
  }
  return out;
}
function parseShellVarAt(s, start, env) {
  const m = /^\$\{([A-Za-z_][A-Za-z0-9_]*)/.exec(s.slice(start));
  if (!m) return null;
  let i = start + m[0].length;
  const val = env[m[1]];
  const has = val !== undefined && val !== null && String(val) !== "";
  if (s[i] === "}") {
    // 未声明的变量原样保留（交给 bash / env.sh），已声明的空值展开为空
    return { text: has ? String(val) : val === undefined ? m[0] + "}" : "", end: i + 1 };
  }
  if (s.startsWith(":-", i)) {
    i += 2;
    let depth = 0;
    let j = i;
    for (; j < s.length; j++) {
      if (s[j] === "$" && s[j + 1] === "{") {
        depth += 1;
        j += 1;
        continue;
      }
      if (s[j] === "}") {
        if (depth === 0) break;
        depth -= 1;
      }
    }
    if (j >= s.length) return null;
    return { text: has ? String(val) : expandShellVars(s.slice(i, j), env), end: j + 1 };
  }
  return null;
}

function expandCmd(cmd, ctx) {
  return escPath(cmd, ctx);
}

const JOB_LIST = JOBS.map((j) => ({ ...j, needs: j.needs || [], produces: j.produces || [], assets: j.assets || [] }));
const JOB_MAP = new Map(JOB_LIST.map((j) => [j.id, j]));

// ── 作业目录规约（启动时校验，不合规直接拒绝启动）──────────────────────
// 1) 命令里引用的每个 ${IN_X} 都必须在 inputs 声明；声明了的输入也必须在命令里用到；
// 2) 同一角色（role）最多一个必选输入；同角色的可选输入在运行时互斥，生效者取代必选输入；
// 3) 不同作业的 produces 不能相同或互为前缀（每个作业只写自己的输出目录，避免快照互相夹带）。
function normProduce(p) {
  return String(p).replace(/\/+$/, "");
}
// 整数参数：默认值和上下界都是整数（如轮数、批大小、种子）；否则按小数处理（学习率、比例、阈值）
function paramIsInt(d) {
  if (!d || d.type) return false;
  if (d.int != null) return Boolean(d.int);
  return [d.default, d.min, d.max].every((x) => x == null || Number.isInteger(Number(x)));
}

// 命令里的系统占位符（服务端替换），不算参数
const CMD_SYSTEM_VARS = new Set(["PROJ", "DATACLOSE", "INPUTS", "ARTIFACTS"]);

function validateJobCatalog(list) {
  const errors = [];
  const ids = new Set(list.map((j) => j.id));
  for (const j of list) {
    const refs = new Set((String(j.cmd || "").match(/\$\{IN_[A-Z0-9_]+/g) || []).map((x) => x.slice(2)));
    const declared = new Map((j.inputs || []).map((i) => [`IN_${String(i.key).toUpperCase()}`, i]));
    for (const r of refs) {
      if (!declared.has(r)) errors.push(`${j.id}：命令引用了 \${${r}}，但 inputs 没有声明 ${r.slice(3).toLowerCase()}`);
    }
    for (const k of declared.keys()) {
      if (!refs.has(k)) errors.push(`${j.id}：声明了输入 ${k.slice(3).toLowerCase()}，但命令没有使用 \${${k}}`);
    }
    const byRole = {};
    for (const i of j.inputs || []) {
      if (!i.role) continue;
      (byRole[i.role] = byRole[i.role] || []).push(i);
    }
    for (const [role, arr] of Object.entries(byRole)) {
      const req = arr.filter((i) => !i.optional);
      if (req.length > 1) errors.push(`${j.id}：角色 ${role} 有 ${req.length} 个必选输入（${req.map((i) => i.key).join("、")}），同角色最多一个必选`);
    }
    // 参数规约：命令用到的变量都要声明成参数（否则界面改不了、还会被同名环境变量悄悄覆盖）；声明的参数都要被命令使用
    const cmdVars = new Set(
      [...String(j.cmd || "").matchAll(/\$\{([A-Z_][A-Z0-9_]*)(?::-[^}]*)?\}/g)].map((m) => m[1]).filter((v) => !CMD_SYSTEM_VARS.has(v) && !v.startsWith("IN_"))
    );
    const params = j.params || [];
    const pkeys = new Set(params.map((p) => String(p.key).toUpperCase()));
    for (const v of cmdVars) if (!pkeys.has(v)) errors.push(`${j.id}：命令用了 \${${v}}，但 params 没有声明 ${v.toLowerCase()}`);
    for (const p of params) {
      const K = String(p.key).toUpperCase();
      if (!cmdVars.has(K)) errors.push(`${j.id}：声明了参数 ${p.key}，但命令没有使用 \${${K}}（填了也不生效）`);
      if (p.type === "choice") {
        if (!(p.options || []).length) errors.push(`${j.id}：参数 ${p.key} 是选择题但没有 options`);
        else if (!p.options.includes(p.default)) errors.push(`${j.id}：参数 ${p.key} 的默认值 ${p.default} 不在 options 里`);
      } else if (!p.type) {
        if (p.min == null || p.max == null) errors.push(`${j.id}：数字参数 ${p.key} 缺少 min / max`);
        else if (p.default != null && (p.default < p.min || p.default > p.max)) errors.push(`${j.id}：参数 ${p.key} 的默认值 ${p.default} 不在 [${p.min}, ${p.max}] 内`);
      }
    }
    // 链路导航：next 指向的作业必须存在
    for (const n of j.next || []) {
      if (!ids.has(n.id)) errors.push(`${j.id}：next 指向不存在的作业 ${n.id}`);
      if (n.when && !["pass", "fail"].includes(n.when)) errors.push(`${j.id}：next ${n.id} 的 when 只能是 pass / fail`);
    }
    for (const n of j.needs || []) if (!ids.has(n)) errors.push(`${j.id}：needs 指向不存在的作业 ${n}`);
    for (const i of j.inputs || []) if (!ids.has(i.node)) errors.push(`${j.id}：输入 ${i.key} 指向不存在的节点 ${i.node}`);
  }
  const owners = [];
  for (const j of list) for (const p of j.produces || []) owners.push({ job: j.id, p: normProduce(p) });
  for (let a = 0; a < owners.length; a++) {
    for (let b = a + 1; b < owners.length; b++) {
      const x = owners[a];
      const y = owners[b];
      if (x.job === y.job) continue;
      if (x.p === y.p || x.p.startsWith(y.p + "/") || y.p.startsWith(x.p + "/")) {
        errors.push(`输出重叠：${x.job} 的 ${x.p} 与 ${y.job} 的 ${y.p}（每个作业只能写自己的输出目录）`);
      }
    }
  }
  return errors;
}
{
  const catalogErrors = validateJobCatalog(JOB_LIST);
  if (catalogErrors.length) {
    console.error(`[self-data-close] jobs.js 不符合作业规约（${catalogErrors.length} 处），拒绝启动：\n  - ` + catalogErrors.join("\n  - "));
    process.exit(1);
  }
}

// ── 运行状态：SQLite 为主存储（node:sqlite，Node ≥ 22.13 / 23.4 内置），不可用时回退 data/state.json ──
// SQLite 模式下只写改动过的行；另每分钟写一份 state.json 快照，供回退启动与离线脚本兜底。
const DB_FILE = path.join(DATA, "state.db");
let DB = null;
let STORE = { mode: "json", note: "" };
if (process.env.SDC_STORE !== "json") {
  try {
    const { DatabaseSync } = require("node:sqlite");
    DB = new DatabaseSync(DB_FILE);
    DB.exec(`PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, seq INTEGER NOT NULL, project_id TEXT, job_id TEXT, stage TEXT, status TEXT, started_at TEXT, ended_at TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runs_seq ON runs(seq);
CREATE INDEX IF NOT EXISTS runs_job ON runs(project_id, job_id, status);`);
    STORE = { mode: "sqlite", note: DB_FILE };
  } catch (e) {
    DB = null;
    STORE = { mode: "json", note: `node:sqlite 不可用（${String(e.message).slice(0, 100)}），已回退 state.json；升级到 Node 22.13+ 后自动切换` };
  }
}
let state = { runs: [] };
const SAVED_DOC = new Map(); // runId -> 已写入的 JSON
function readJsonState() {
  try {
    if (fs.existsSync(STATE_FILE)) {
      const s = JSON.parse(fs.readFileSync(STATE_FILE, "utf8"));
      if (Array.isArray(s.runs)) return s.runs;
    }
  } catch {
    /* 文件损坏按空处理 */
  }
  return [];
}
if (DB) {
  const rows = DB.prepare("SELECT doc FROM runs ORDER BY seq").all();
  if (rows.length) {
    state.runs = rows.map((r) => JSON.parse(r.doc));
    rows.forEach((r, k) => SAVED_DOC.set(state.runs[k].runId, r.doc));
  } else {
    state.runs = readJsonState();
    if (state.runs.length) STORE.migrated = state.runs.length;
  }
} else {
  state.runs = readJsonState();
}
function writeRunsToDb() {
  if (!DB) return 0;
  const up = DB.prepare(`INSERT INTO runs (run_id, seq, project_id, job_id, stage, status, started_at, ended_at, doc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(run_id) DO UPDATE SET seq = excluded.seq, project_id = excluded.project_id, job_id = excluded.job_id, stage = excluded.stage,
  status = excluded.status, started_at = excluded.started_at, ended_at = excluded.ended_at, doc = excluded.doc`);
  let n = 0;
  DB.exec("BEGIN");
  try {
    state.runs.forEach((r, i) => {
      const doc = JSON.stringify(r);
      if (SAVED_DOC.get(r.runId) === doc) return;
      up.run(r.runId, i, r.projectId || "default", r.jobId || "", r.stage || "", r.status || "", r.startedAt || null, r.endedAt || null, doc);
      SAVED_DOC.set(r.runId, doc);
      n += 1;
    });
    DB.exec("COMMIT");
  } catch (e) {
    try {
      DB.exec("ROLLBACK");
    } catch {
      /* 忽略 */
    }
    throw e;
  }
  return n;
}
let snapDirty = false;
function writeJsonSnapshot() {
  const tmp = STATE_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify({ runs: state.runs }, null, 2));
  fs.renameSync(tmp, STATE_FILE);
  snapDirty = false;
}
function persistNow() {
  if (DB) {
    if (writeRunsToDb()) snapDirty = true;
  } else {
    writeJsonSnapshot();
  }
}
if (DB && STORE.migrated) {
  writeRunsToDb();
  console.log(`[self-data-close] 运行记录已从 state.json 迁移到 SQLite：${STORE.migrated} 条（${DB_FILE}）`);
}
if (DB) {
  setInterval(() => {
    if (!snapDirty) return;
    try {
      writeJsonSnapshot();
    } catch {
      /* 快照失败不影响主存储 */
    }
  }, 60000).unref();
}
// 启动时的僵尸运行：进程已随上次服务退出，标记为中断，避免卡片永远显示"正在运行"
(() => {
  let changed = 0;
  for (const r of state.runs) {
    if (r.status === "running") {
      r.status = "error";
      r.exitCode = null;
      r.endedAt = new Date().toISOString();
      r.note = "服务重启或进程丢失，标记为中断";
      changed += 1;
    }
  }
  if (changed) {
    persistNow();
    console.log(`[self-data-close] 已把 ${changed} 个僵尸运行标记为中断`);
  }
})();
let saveTimer = null;
function saveState() {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    saveTimer = null;
    try {
      persistNow();
    } catch (e) {
      console.error(`[self-data-close] 状态写入失败：${e.message}`);
    }
  }, 120);
}
function flushStateSync() {
  try {
    if (saveTimer) {
      clearTimeout(saveTimer);
      saveTimer = null;
    }
    if (DB) writeRunsToDb();
    writeJsonSnapshot();
  } catch {
    /* 关闭时尽力而为 */
  }
}

// ── 数据台账：项目 / 资产 / 版本 ───────────────────────────────────
const STAGE_NAMES = {
  collect: "采集与摄取",
  storage: "存储与湖仓",
  quality: "挖掘筛选",
  clean: "清洗与标注",
  dataset: "训练集构建",
  train: "训练",
  eval: "评测",
  sim: "仿真",
  loop: "监控回流",
};
const STAGE_ORDER = ["collect", "storage", "quality", "clean", "dataset", "train", "eval", "sim", "loop"];

let projectState = { projects: [] };

function loadProjects() {
  try {
    if (fs.existsSync(PROJECTS_FILE)) {
      const data = JSON.parse(fs.readFileSync(PROJECTS_FILE, "utf8"));
      if (Array.isArray(data.projects) && data.projects.length) projectState.projects = data.projects;
    }
  } catch {
    /* 忽略 */
  }
  if (!projectState.projects.length) {
    projectState.projects = [
      {
        id: "default",
        name: "默认项目",
        description: "学习环境的历史数据与默认工作区",
        createdAt: STARTED_AT,
        legacy: true,
      },
    ];
  }
  // 自愈：扫 data/projects/*/assets.json，把登记表里缺失的项目补回来（防止注册表被写坏后项目"消失"）
  try {
    if (fs.existsSync(PROJECTS_DIR)) {
      for (const d of fs.readdirSync(PROJECTS_DIR, { withFileTypes: true })) {
        if (!d.isDirectory()) continue;
        const id = d.name;
        if (projectState.projects.some((p) => p.id === id)) continue;
        const assetsFile = path.join(PROJECTS_DIR, id, "assets.json");
        if (!fs.existsSync(assetsFile)) continue;
        let name = id;
        try {
          const j = JSON.parse(fs.readFileSync(assetsFile, "utf8"));
          const a = (j.assets || [])[0];
          if (a && a.projectId === id) name = id;
        } catch {
          /* 忽略 */
        }
        projectState.projects.push({
          id,
          name,
          description: "从数据目录自动恢复",
          createdAt: new Date().toISOString(),
        });
      }
    }
  } catch {
    /* 忽略 */
  }
  saveProjects();
}

function saveProjects() {
  // 原子写：先写临时文件再 rename，避免并发/中断产生半截 JSON
  try {
    const tmp = PROJECTS_FILE + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify({ projects: projectState.projects }, null, 2));
    fs.renameSync(tmp, PROJECTS_FILE);
  } catch {
    /* 忽略写失败 */
  }
}

function getProject(id) {
  return projectState.projects.find((p) => p.id === id) || null;
}

function projectDir(id) {
  return path.join(PROJECTS_DIR, id);
}
function projectArtifacts(id) {
  const p = getProject(id);
  if (p && p.legacy) return ARTIFACTS;
  return path.join(projectDir(id), "artifacts");
}
function projectInputs(id) {
  const p = getProject(id);
  if (p && p.legacy) return INPUTS;
  return path.join(projectDir(id), "inputs");
}
function projectAssetsRoot(id) {
  return path.join(projectDir(id), "assets");
}
function projectAssetsFile(id) {
  return path.join(projectDir(id), "assets.json");
}

function readAssets(projectId) {
  try {
    const d = JSON.parse(fs.readFileSync(projectAssetsFile(projectId), "utf8"));
    return Array.isArray(d.assets) ? d.assets : [];
  } catch {
    return [];
  }
}

function writeAssets(projectId, assets) {
  try {
    fs.mkdirSync(projectDir(projectId), { recursive: true });
    const file = projectAssetsFile(projectId);
    const tmp = file + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify({ assets }, null, 2));
    fs.renameSync(tmp, file);
  } catch (e) {
    console.error(`[self-data-close] 资产台账写入失败（${projectId}）：${e.message}`);
  }
}

function nextVersion(projectId, stage, node) {
  // 版本号按节点全局递增（不按站点）：评测拆站后，旧资产在 sim、新资产在 eval，版本号不能重来
  const versions = readAssets(projectId)
    .filter((a) => a.node === node)
    .map((a) => a.version || 0);
  return (versions.length ? versions.reduce((m, v) => Math.max(m, v), 0) : 0) + 1;
}

const IMAGE_RE = /\.(jpe?g|png|webp|gif|bmp)$/i;

function readTail(absPath, bytes) {
  try {
    const st = fs.statSync(absPath);
    if (!st.size) return Buffer.alloc(0);
    const n = Math.min(bytes, st.size);
    const start = Math.max(0, st.size - n);
    const fd = fs.openSync(absPath, "r");
    try {
      const buf = Buffer.alloc(n);
      fs.readSync(fd, buf, 0, n, start);
      return buf;
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return Buffer.alloc(0);
  }
}

function readHead(absPath, bytes) {
  try {
    const st = fs.statSync(absPath);
    const n = Math.min(bytes, st.size);
    const fd = fs.openSync(absPath, "r");
    try {
      const buf = Buffer.alloc(n);
      fs.readSync(fd, buf, 0, n, 0);
      return buf;
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return Buffer.alloc(0);
  }
}

function scanFilesDetailed(p) {
  const out = [];
  let skipped = 0;
  let st;
  try {
    st = fs.statSync(p); // 跟随符号链接
  } catch {
    return { files: out, skipped };
  }
  if (st.isFile()) {
    out.push(p);
    return { files: out, skipped };
  }
  const visited = new Set();
  const walk = (d, depth) => {
    if (depth > 64) {
      skipped += 1;
      return;
    }
    let real;
    try {
      real = fs.realpathSync(d);
    } catch {
      skipped += 1;
      return;
    }
    if (visited.has(real)) return; // 防符号链接环
    visited.add(real);
    let entries;
    try {
      entries = fs.readdirSync(d, { withFileTypes: true });
    } catch {
      skipped += 1;
      return;
    }
    for (const e of entries) {
      const x = path.join(d, e.name);
      let stx;
      try {
        stx = fs.statSync(x); // 跟随链接：快照必须拿到真实文件
      } catch {
        skipped += 1;
        continue;
      }
      if (stx.isDirectory()) walk(x, depth + 1);
      else if (stx.isFile()) out.push(x);
      else skipped += 1;
    }
  };
  walk(p, 0);
  return { files: out, skipped };
}

function scanFiles(p) {
  return scanFilesDetailed(p).files;
}

function assetKind(files, name) {
  const exts = files.map((f) => path.extname(f).toLowerCase());
  const has = (re) => exts.some((e) => re.test(e));
  if (has(/^\.(jpe?g|png|webp|gif|bmp)$/)) return "images";
  if (has(/^\.mp4$/)) return "video";
  if (has(/^\.parquet$/)) return "dataset";
  if (has(/^\.jsonl$/)) return "jsonl";
  if (has(/^\.json$/)) return "json";
  if (has(/^\.csv$/)) return "csv";
  if (has(/^\.(md|txt|log|ya?ml)$/)) return "text";
  return "other";
}

function assetSql(kind, absPath, files) {
  const quote = (v) => String(v).replace(/'/g, "''");
  if (kind === "dataset") {
    const pq = files.find((f) => f.endsWith(".parquet"));
    if (pq) return { engine: "duckdb", sql: `SELECT * FROM read_parquet('${quote(pq)}') LIMIT 100` };
  }
  if (kind === "jsonl" || kind === "json") {
    return { engine: "duckdb", sql: `SELECT * FROM read_json_auto('${quote(absPath)}') LIMIT 100` };
  }
  if (kind === "csv") {
    return { engine: "duckdb", sql: `SELECT * FROM read_csv_auto('${quote(absPath)}') LIMIT 100` };
  }
  if (kind === "text") {
    return { engine: "duckdb", sql: `SELECT * FROM read_text('${quote(absPath)}') LIMIT 100` };
  }
  if (kind === "images") {
    let baseDir = path.dirname(absPath);
    try {
      if (fs.statSync(absPath).isDirectory()) baseDir = absPath;
    } catch {
      /* 忽略 */
    }
    const mf = path.join(baseDir, "manifest.parquet");
    if (fs.existsSync(mf)) {
      return { engine: "duckdb", sql: `SELECT * FROM read_parquet('${quote(mf)}') LIMIT 100` };
    }
    return {
      engine: "spark",
      sql: `SELECT path, length(content) AS bytes FROM read_files('${quote(baseDir)}', format => 'binaryFile') LIMIT 100`,
      note: "Spark 片段：复制到 Jupyter 或本地 Spark 执行",
    };
  }
  return { engine: "none", sql: "", note: "该类型暂不支持在线 SQL" };
}

// 资产版本保留：最近 N 个 + 被引用的版本
const KEEP_VERSIONS = Number(process.env.SDC_KEEP_VERSIONS || 3);
// 某节点被引用过的版本：任一运行（含正在运行的）把它当作输入；冠军发布的源权重也算
function referencedVersions(projectId, node) {
  const keep = new Set();
  for (const r of state.runs) {
    if ((r.projectId || "default") !== projectId) continue;
    for (const i of r.inputs || []) {
      if (i && i.node === node && i.version != null && i.source !== "unused") keep.add(Number(i.version));
    }
  }
  // 编排流水线里的运行产出的版本也永不清理：流水线总报告要按各节点自己的快照复核结论
  // （之前只保护「被当作输入」的版本，dbt 这类不被下游引用的节点，快照会被后续运行清掉，旧实例的报告就判成不可作结论）
  const KEEP_INST = Number(process.env.SDC_KEEP_INSTANCES || 20);
  const pinned = new Set(String(process.env.SDC_PIN_INSTANCES || "").split(",").map((x) => x.trim()).filter(Boolean));
  const insts = [...new Set(state.runs.filter((r) => r.orch && r.orch.instance && (r.projectId || "default") === projectId).map((r) => String(r.orch.instance)))]
    .sort((a, b) => Number(b) - Number(a));
  const keepInst = new Set(insts.slice(0, KEEP_INST).concat([...pinned]));
  const orchRuns = new Set(state.runs.filter((r) => r.orch && keepInst.has(String(r.orch.instance)) && (r.projectId || "default") === projectId).map((r) => r.runId));
  if (orchRuns.size) {
    for (const a of readAssets(projectId)) if (a.node === node && orchRuns.has(a.runId)) keep.add(Number(a.version));
  }
  return keep;
}
// 运行引用的输入资产在磁盘上是否还在（可信度检查用：「可信」必须仍可复现）
function missingInputFiles(r) {
  return effectiveInputs(r.inputs).filter((i) => i.path && !fs.existsSync(path.isAbsolute(i.path) ? i.path : path.join(ROOT, i.path)));
}

// 运行成功后把产物快照成带版本的资产
async function snapshotAssets(live, run, job) {
  if (!job) return;
  const project = getProject(run.projectId) || getProject("default");
  if (!project) return;
  const ctx = { artifacts: run.artifactsDir, inputs: run.inputsDir };
  const nodeRoot = path.join(projectAssetsRoot(project.id), job.stage, job.id);
  const staged = []; // 先拷贝到暂存目录，提交时再同步取版本号并合并写入台账

  const copyProduce = async (resolved, tag) => {
    const scanned = scanFilesDetailed(resolved);
    const files = scanned.files;
    if (!files.length) {
      appendLog(live, `\n[web] 产物 ${escPath(tag, ctx)} 没有可入账的文件（跳过）\n`);
      return null;
    }
    const isDir = fs.statSync(resolved).isDirectory();
    const tmp = path.join(RUNTMP, `stage-${run.runId}-${staged.length}-${Date.now()}`);
    try {
      if (isDir) {
        await fsp.cp(resolved, tmp, { recursive: true, dereference: true });
      } else {
        await fsp.copyFile(resolved, tmp);
      }
    } catch (e) {
      appendLog(live, `\n[web] 产物 ${tag} 快照失败：${e.message}（该资产未入账）\n`);
      return null;
    }
    const rels = isDir ? files.map((f) => path.relative(resolved, f)) : [""];
    return { name: path.basename(resolved), tmp, isDir, rels, skipped: scanned.skipped };
  };

  for (const prod of job.produces) {
    const resolved = path.resolve(escPath(prod, ctx));
    if (!fs.existsSync(resolved)) continue;
    const st = await copyProduce(resolved, prod);
    if (st) staged.push(st);
  }
  // B1：没有文件产物但声明了表资产（如 storage.seed 的 demo 表）时也要入账，不能直接返回
  if (!staged.length && !(job.assets || []).length) return;

  // ── 提交（同步段）：取版本号、重命名暂存目录、合并写台账，避免并发提交互相覆盖 ──
  let version = nextVersion(project.id, job.stage, job.id);
  // 跳过磁盘上已存在但没有台账记录的历史版本目录（旧提交残留），避免 rename ENOTEMPTY
  while (staged.some((st) => fs.existsSync(path.join(nodeRoot, `v${version}`, st.name)))) {
    version += 1;
  }
  let assets = readAssets(project.id);
  let added = 0;
  for (const st of staged) {
    const finalDest = path.join(nodeRoot, `v${version}`, st.name);
    try {
      fs.mkdirSync(path.dirname(finalDest), { recursive: true });
      fs.renameSync(st.tmp, finalDest);
    } catch (e) {
      appendLog(live, `\n[web] 资产 ${st.name} 提交失败：${e.message}\n`);
      continue;
    }
    const destFiles = st.isDir ? st.rels.map((rel) => path.join(finalDest, rel)) : [finalDest];
    const kind = assetKind(destFiles, st.name);
    const q = assetSql(kind, finalDest, destFiles);
    const idBase = `${project.id}-${job.stage}-${job.id}-v${version}-${st.name}`.replace(/[^\w.-]+/g, "-");
    let bytes = 0;
    for (const f of destFiles) {
      try {
        bytes += fs.statSync(f).size;
      } catch {
        /* 忽略 */
      }
    }
    const skipNote = st.skipped ? ` · 跳过 ${st.skipped} 个不可读/环链接文件` : "";
    const effIn = effectiveInputs(run.inputs);
    const inputNote = effIn.length ? ` · 输入：${effIn.map((i) => `${i.key}=${inputTag(i)}`).join(" · ")}` : "";
    assets.push({
      id: idBase,
      projectId: project.id,
      stage: job.stage,
      node: job.id,
      nodeTitle: job.title,
      name: st.name,
      kind: kind === "table" ? "table" : kind,
      version,
      createdAt: new Date().toISOString(),
      runId: run.runId,
      path: path.relative(ROOT, finalDest),
      files: destFiles.length,
      bytes,
      engine: q.engine,
      sql: q.sql,
      note: (st.isDir ? `目录资产 · ${destFiles.length} 个文件` : "") + skipNote + inputNote + (run.code && run.code.available ? ` · 代码=${String(run.code.commit).slice(0, 7)}${run.code.dirty ? "*" : ""}` : ""),
    });
    added += 1;
  }

  for (const spec of job.assets || []) {
    // spec.kind：table（Iceberg/Trino 直查，默认）| ledger（账本表格预览）| model（adapter 清单 + loss 曲线）
    const specKind = spec.kind || "table";
    // 非 table 的逻辑资产也指向本次版本的真实产物目录，并带上文件数/大小/预览 SQL；
    // 否则台账里会出现 files=0、bytes=0、engine=null 的空行。
    let assetPath = path.relative(ROOT, nodeRoot);
    let files = [];
    let bytes = 0;
    let q = { engine: spec.engine || (specKind === "table" ? "trino" : null), sql: spec.sql || null };
    if (specKind !== "table") {
      const vroot = path.join(nodeRoot, `v${version}`);
      assetPath = path.relative(ROOT, vroot);
      files = fs.existsSync(vroot) ? scanFiles(vroot) : [];
      for (const f of files) {
        try { bytes += fs.statSync(f).size; } catch { /* 忽略 */ }
      }
      if (files.length) q = assetSql(assetKind(files, spec.name), vroot, files);
    }
    assets.push({
      id: `${project.id}-${job.stage}-${job.id}-v${version}-${spec.name}`.replace(/[^\w.-]+/g, "-"),
      projectId: project.id,
      stage: job.stage,
      node: job.id,
      nodeTitle: job.title,
      name: spec.name,
      kind: specKind,
      version,
      createdAt: new Date().toISOString(),
      runId: run.runId,
      // table 资产指向 Iceberg 表；文件类资产指向本次版本的产物目录，预览时在里面找 parquet / 曲线
      path: assetPath,
      files: files.length,
      bytes,
      engine: q.engine,
      sql: q.sql,
      note: spec.note || (specKind === "table" ? "Trino 直查" : ""),
    });
    added += 1;
  }

  if (added) {
    writeAssets(project.id, assets);
    appendLog(live, `\n[web] 已入账 ${added} 项数据资产（v${version}）\n`);
    // 版本保留：每个 node 保留最近 KEEP_VERSIONS 个版本目录，且「被任何运行当作输入引用过」的版本永不删除
    // （之前只留最近 3 个、不看引用，第二轮训练时把第一轮被评测引用的权重 v10 删掉了，结论无法复现）
    try {
      if (job.keepAll) throw new Error("keepAll"); // 流水线总报告等：每个版本对应一次流水线运行，永不清理
      const keep = referencedVersions(project.id, job.id);
      const vers = fs
        .readdirSync(nodeRoot, { withFileTypes: true })
        .filter((d) => d.isDirectory() && /^v\d+$/.test(d.name))
        .map((d) => d.name)
        .sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
      const removed = [];
      for (const oldV of vers.slice(0, Math.max(0, vers.length - KEEP_VERSIONS))) {
        if (keep.has(Number(oldV.slice(1)))) continue;
        // 编排实例产出的旧版本（已超出保留的实例数）先打包归档再删，报告仍可从归档复核
        const prod = readAssets(project.id).find((a) => a.node === job.id && a.version === Number(oldV.slice(1)));
        const orun = prod && runById(prod.runId);
        if (orun && orun.orch && orun.orch.instance) {
          try {
            const arc = path.join(projectDir(project.id), "archive", job.id);
            fs.mkdirSync(arc, { recursive: true });
            require("child_process").execFileSync("tar", ["-czf", path.join(arc, `${oldV}-instance-${orun.orch.instance}.tar.gz`), "-C", nodeRoot, oldV], { timeout: 120000 });
          } catch (e) {
            appendLog(live, `[web] 版本 ${oldV} 归档失败（${e.message}），保留不删\n`);
            continue;
          }
        }
        fs.rmSync(path.join(nodeRoot, oldV), { recursive: true, force: true });
        removed.push(oldV);
      }
      if (removed.length) {
        appendLog(live, `[web] 版本保留：清理未被引用的旧版本 ${removed.join("、")}（被引用的版本 ${[...keep].sort((a, b) => a - b).map((v) => "v" + v).join("、") || "无"} 已保护）\n`);
      }
    } catch {
      /* 保留策略失败不影响主流程 */
    }
  }
}

// 历史遗留数据导入默认项目（只做一次）
function backfillLegacy() {
  const projectId = "default";
  if (fs.existsSync(projectAssetsFile(projectId))) return;
  const map = {
    frames: ["collect", "collect.extract-frames", "视频抽帧"],
    dataset: ["dataset", "dataset.build", "构建训练集"],
    "prelabels.jsonl": ["clean", "clean.yolo", "YOLO 预标注"],
    "monitor-report.json": ["loop", "回流监控报告"],
    "monitor-history": ["loop", "回流监控报告"],
    "inventory.json": ["collect", "collect.inventory", "数据源盘点"],
    "demo.mp4": ["collect", "collect.synth-video", "合成测试视频"],
    "corpus.jsonl": ["quality", "quality.inputs", "演示语料"],
    "questions.jsonl": ["quality", "quality.inputs", "问题集"],
  };
  const assets = [];
  const addFrom = (dir, source) => {
    if (!fs.existsSync(dir)) return;
    for (const name of fs.readdirSync(dir)) {
      const spec = map[name];
      if (!spec) continue;
      const src = path.join(dir, name);
      const [stage, node, nodeTitle] = spec;
      const dest = path.join(projectAssetsRoot(projectId), stage, node, "v1", name);
      try {
        if (fs.statSync(src).isDirectory()) {
          fs.cpSync(src, dest, { recursive: true });
        } else {
          fs.mkdirSync(path.dirname(dest), { recursive: true });
          fs.copyFileSync(src, dest);
        }
      } catch {
        continue;
      }
      const files = scanFiles(dest);
      if (!files.length) continue;
      const kind = assetKind(files, name);
      const q = assetSql(kind, dest, files);
      let bytes = 0;
      for (const f of files) {
        try {
          bytes += fs.statSync(f).size;
        } catch {
          /* 忽略 */
        }
      }
      assets.push({
        id: `${projectId}-${stage}-${node}-v1-${name}`.replace(/[^\w.-]+/g, "-"),
        projectId,
        stage,
        node,
        nodeTitle,
        name,
        kind,
        version: 1,
        createdAt: new Date().toISOString(),
        runId: null,
        path: path.relative(ROOT, dest),
        files: files.length,
        bytes,
        engine: q.engine,
        sql: q.sql,
        note: `历史导入 · 来自 ${source}`,
      });
    }
  };
  addFrom(ARTIFACTS, "data/artifacts");
  addFrom(INPUTS, "data/inputs");
  if (assets.length) writeAssets(projectId, assets);
}

function projectSummary(p) {
  const assets = readAssets(p.id);
  const stages = new Set(assets.map((a) => a.stage));
  const runs = state.runs.filter((r) => (r.projectId || "default") === p.id);
  const versions = assets.length ? Math.max(...assets.map((a) => a.version || 0)) : 0;
  return { ...p, assets: assets.length, stageCount: stages.size, versions, runs: runs.length };
}

function projectDetail(p) {
  const assets = readAssets(p.id).slice();
  assets.sort((a, b) => {
    const sa = STAGE_ORDER.indexOf(a.stage);
    const sb = STAGE_ORDER.indexOf(b.stage);
    if (sa !== sb) return sa - sb;
    if (a.node !== b.node) return a.node.localeCompare(b.node);
    return (b.version || 0) - (a.version || 0);
  });
  const runs = state.runs
    .filter((r) => (r.projectId || "default") === p.id)
    .slice()
    .reverse();
  const stages = STAGE_ORDER.map((stage) => {
    const stageJobs = JOB_LIST.filter((j) => j.stage === stage);
    const stageAssets = assets.filter((a) => a.stage === stage);
    const latest = stageAssets.length ? Math.max(...stageAssets.map((a) => a.version || 0)) : 0;
    const last = runs.find((r) => r.stage === stage) || null;
    return {
      stage,
      name: STAGE_NAMES[stage],
      jobs: stageJobs.length,
      nodes: new Set(stageAssets.map((a) => a.node)).size,
      assets: stageAssets.length,
      latestVersion: latest,
      lastRun: last,
      ok: stageAssets.length > 0 || (last && last.status === "success"),
    };
  });
  return { project: p, stages, assets, runs: runs.slice(0, 30) };
}

function findAsset(assetId) {
  for (const p of projectState.projects) {
    const a = readAssets(p.id).find((x) => x.id === assetId);
    if (a) return { asset: a, project: p };
  }
  return null;
}

function runDuckQuery(fileOrSql) {
  return new Promise((resolve) => {
    const args = [path.join(ROOT, "scripts", "db_query.py")];
    if (fileOrSql.file) args.push("--file", fileOrSql.file, "--limit", String(fileOrSql.limit || 50));
    else args.push("--sql", String(fileOrSql.sql || ""));
    let out = "";
    let err = "";
    let child;
    try {
      child = spawn(VENV_PY, args, { timeout: 60000 });
    } catch (e) {
      resolve({ ok: false, error: e.message });
      return;
    }
    child.stdout.on("data", (d) => (out += d));
    child.stderr.on("data", (d) => (err += d));
    child.on("close", () => {
      const line = out.trim().split("\n").pop() || "";
      try {
        resolve(JSON.parse(line));
      } catch {
        resolve({ ok: false, error: err || "查询脚本没有返回结果" });
      }
    });
    child.on("error", (e) => resolve({ ok: false, error: e.message }));
  });
}

function effectiveAssetQuery(asset) {
  if (asset.engine === "trino" || asset.engine === "duckdb") return { engine: asset.engine, sql: asset.sql };
  if (asset.kind === "images" || asset.kind === "dataset") {
    let dirs = [];
    try {
      const abs = path.join(ROOT, asset.path);
      dirs = [fs.statSync(abs).isDirectory() ? abs : path.dirname(abs), path.dirname(abs)];
    } catch {
      /* 忽略 */
    }
    for (const d of dirs) {
      const mf = path.join(d, "manifest.parquet");
      if (fs.existsSync(mf)) {
        const q = String(mf).replace(/'/g, "''");
        return { engine: "duckdb", sql: `SELECT * FROM read_parquet('${q}') LIMIT 100`, note: "自动定位 manifest.parquet：目录资产也能在线 SQL" };
      }
    }
  }
  return { engine: asset.engine || "none", sql: asset.sql || "" };
}

async function assetPreview(asset) {
  const eq = effectiveAssetQuery(asset);
  const base = { kind: asset.kind, engine: eq.engine, sql: eq.sql, path: asset.path, note: eq.note || asset.note || "" };
  if (asset.kind === "table") {
    try {
      const r = await trinoStatement(asset.sql);
      return { ok: true, ...base, columns: r.columns, rows: r.rows, elapsedMs: r.elapsedMs };
    } catch (e) {
      return { ok: false, ...base, error: e.message };
    }
  }
  const abs = path.join(ROOT, asset.path);
  if (!fs.existsSync(abs)) return { ok: false, ...base, error: "文件不存在（可能已被清理）" };
  const files = scanFiles(abs);
  const isDir = fs.statSync(abs).isDirectory();
  const fileList = (limit) =>
    files.slice(0, limit).map((f) => {
      const rel = isDir ? path.relative(abs, f) : "";
      return {
        name: isDir ? rel : path.basename(f),
        bytes: fs.statSync(f).size,
        url: `/api/assets/${asset.id}/file${rel ? "?rel=" + encodeURIComponent(rel) : ""}`,
      };
    });

  try {
    if (asset.kind === "images") {
      return { ok: true, ...base, files: fileList(60), total: files.length };
    }
    if (asset.kind === "video") {
      return { ok: true, ...base, url: `/api/assets/${asset.id}/file`, size: fs.statSync(abs).size };
    }
    if (asset.kind === "text") {
      const text = readHead(abs, 16000).toString("utf8");
      return { ok: true, ...base, text };
    }
    if (asset.kind === "dataset" || asset.kind === "ledger") {
      const pq = files.find((f) => (asset.kind === "ledger" ? /ledger\.parquet$/.test(f) : f.endsWith(".parquet")))
        || files.find((f) => f.endsWith(".parquet"));
      const card = files.find((f) => /\.(md|txt)$/.test(f));
      const duck = pq ? await runDuckQuery({ file: pq, limit: 50 }) : { ok: true, columns: [], rows: [] };
      return {
        ok: true,
        ...base,
        files: fileList(30),
        card: card ? readHead(card, 4000).toString("utf8") : "",
        columns: duck.columns || [],
        rows: duck.rows || [],
        error: duck.ok ? "" : duck.error,
      };
    }
    if (String(asset.kind || "").startsWith("novel-")) {
      const findFile = (name) => files.find((f) => path.basename(f) === name) || null;
      const readJson = (f) => {
        try { return JSON.parse(fs.readFileSync(f, "utf8")); } catch { return null; }
      };
      const readJsonl = (f, limit = 40) => {
        try {
          return fs.readFileSync(f, "utf8").split("\\n").filter((x) => x.trim()).slice(0, limit).map((x) => JSON.parse(x));
        } catch { return []; }
      };
      const table = async (f, title) => {
        if (!f) return null;
        const q = await runDuckQuery({ file: f, limit: 50 });
        return { title, file: path.basename(f), columns: q.columns || [], rows: q.rows || [], error: q.ok ? "" : q.error || "" };
      };
      const documents = [];
      const tables = [];
      const samples = [];
      const addJson = (name, meta) => { const f = findFile(name); if (f) documents.push({ title: name, value: readJson(f), ...(meta || {}) }); };
      const addText = (name, limit = 12000, meta) => { const f = findFile(name); if (f) documents.push({ title: name, text: readHead(f, limit).toString("utf8"), ...(meta || {}) }); };
      if (asset.kind === "novel-baseline") {
        addJson("baseline.json", {
          role: "结果汇总（基座自评）", source: "n0 脚本写入",
          detail: "每本书的困惑度、探针答对率、CMMLU 答对率都在这里。注意：基座的逐题回答没有单独存文件，只有判分后的汇总数字。"
        });
        addText("probes.jsonl", 8000, {
          role: "探针题目（考卷）", source: "探针模型 API 按 P9 提示词从章节生成",
          detail: "每行一道事实问答题，含 question / answer / source_quote。这是拿来考基座的题目，不是基座写的答案。"
        });
        addText("cmmlu_subset.jsonl", 8000, {
          role: "通用题库（考卷）", source: "公开 CMMLU 数据集，脚本从镜像下载后抽样",
          detail: "每行一道四选一常识题，与小说无关。只用来查训练有没有把通用能力练废。"
        });
        addJson("summary.json", {
          role: "运行记录", source: "n0 脚本写入",
          detail: "本次运行的参数、输入输出 sha256、耗时和 warnings。"
        });
        addText("review.md", 12000, {
          role: "人读摘要", source: "n0 脚本写入",
          detail: "关键数字表和 warnings 的 Markdown 版本。"
        });
      } else if (asset.kind === "novel-replay") {
        addText("replay.txt", 6000, {
          role: "CPT 用的通用语料", source: "n_replay.py 写出",
          detail: "每行一段，段内没有换行。n6 按行读，取最后 5% 行做 val_replay.bin，其余按 8:2 与小说窗口混。"
        });
        addJson("report.json", {
          role: "语料统计", source: "n_replay.py 写出",
          detail: "维基/SkyPile 各自字数与实际占比、去重与截断统计、按 A 组窗口数算出的所需 replay token。"
        });
        addJson("summary.json"); addText("review.md");
      } else if (asset.kind === "novel-ingest") {
        tables.push(await table(findFile("chapters.parquet"), "清洗后的章节 chapters.parquet"));
        addJson("summary.json"); addText("removed.jsonl", 8000); addText("review.md");
      } else if (asset.kind === "novel-manifest") {
        addJson("split_manifest.json"); addJson("summary.json"); addText("review.md");
      } else if (asset.kind === "novel-table") {
        const pq = files.find((f) => f.endsWith(".parquet"));
        tables.push(await table(pq, path.basename(pq || "table.parquet")));
        addJson("summary.json"); addText("review.md");
      } else if (asset.kind === "novel-ledger") {
        for (const name of ["ledger.parquet", "events.parquet", "entities.parquet"]) tables.push(await table(findFile(name), name));
        addJson("audit_result.json"); addJson("summary.json"); addText("audit_sample.jsonl", 12000); addText("review.md");
      } else if (asset.kind === "novel-cpt") {
        addJson("manifest.json"); addJson("summary.json"); addText("review.md");
      } else if (asset.kind === "novel-sft") {
        for (const name of ["train.jsonl", "dev.jsonl", "test_trap.jsonl", "test_natural.jsonl", "ood_trap.jsonl"]) {
          const f = findFile(name);
          if (f) samples.push({ title: name, rows: readJsonl(f, 30), total: fs.readFileSync(f, "utf8").split("\\n").filter((x) => x.trim()).length });
        }
        addJson("cell_counts.json"); addJson("summary.json"); addText("review.md"); addText("trap_audit.jsonl", 12000);
      } else if (asset.kind === "novel-gate" || asset.kind === "novel-report") {
        for (const name of ["gate_report.json", "report.json", "summary.json"]) addJson(name);
        for (const name of ["gate_report.md", "report.md", "review.md"]) addText(name);
        const csv = files.find((f) => /cells(_ood)?\\.csv$/.test(path.basename(f)));
        tables.push(await table(csv, csv ? path.basename(csv) : "cells.csv"));
      }
      return { ok: true, ...base, files: fileList(80), documents: documents.filter(Boolean), tables: tables.filter(Boolean), samples };
    }
    if (asset.kind === "model") {
      // 模型资产的预览：训练曲线（train_curve.jsonl 的最近若干点）+ adapter / best 的文件清单
      const curves = files.filter((f) => /train_curve\.jsonl$/.test(f)).slice(0, 5);
      const curve = [];
      let curveFrom = "";
      for (const f of curves) {
        try {
          const rows = fs.readFileSync(f, "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
          const pts = rows
            .filter((r) => Number.isFinite(r.train_loss))
            .map((r) => ({ step: r.step, loss: r.train_loss, val: Number.isFinite(r.val_novel_loss) ? r.val_novel_loss : null }));
          if (pts.length > curve.length) {
            curve.length = 0;
            curve.push(...pts.slice(-200));
            curveFrom = path.relative(abs, f);
          }
        } catch {
          /* 曲线坏了不影响文件清单 */
        }
      }
      const keep = files.filter((f) => /(adapter_config\.json|adapter_model|config\.json|train_curve\.jsonl)$/.test(path.basename(f)));
      return { ok: true, ...base, files: keep.slice(0, 40).map((f) => ({
        name: path.relative(abs, f), bytes: fs.statSync(f).size,
        url: `/api/assets/${asset.id}/file?rel=${encodeURIComponent(path.relative(abs, f))}`,
      })), curve, curveFrom, total: files.length };
    }
    if (["jsonl", "json", "csv", "parquet"].includes(asset.kind)) {
      const target = isDir ? files.find((f) => /\.(parquet|jsonl|json|csv)$/i.test(f)) : abs;
      if (!target) return { ok: true, ...base, files: fileList(40), error: "该目录内没有可预览的表格文件" };
      const duck = await runDuckQuery({ file: target, limit: 50 });
      return { ok: duck.ok, ...base, columns: duck.columns || [], rows: duck.rows || [], error: duck.error || "" };
    }
    return { ok: true, ...base, files: fileList(40) };
  } catch (e) {
    return { ok: false, ...base, error: e.message };
  }
}

// ── 运行中的作业与日志环形缓冲 ─────────────────────────────────────
const liveRuns = new Map(); // runId -> {child, buffers, subs, fileStream, status, exitCode}

function makeRun(job, projectId, artifactsDir, inputsDir, params, inputs) {
  const runId = crypto.randomUUID().slice(0, 8) + "-" + Date.now().toString(36);
  const run = {
    runId,
    jobId: job.id,
    jobTitle: job.title,
    stage: job.stage,
    projectId,
    artifactsDir,
    inputsDir,
    params: params || {},
    inputs: inputs || [],
    status: "running",
    startedAt: new Date().toISOString(),
    endedAt: null,
    exitCode: null,
    logFile: path.join(RUNS_DIR, `${runId}.log`),
  };
  state.runs.push(run);
  saveState();
  return run;
}

// ── 运行结论（确定性事实层 + 可选 LLM 解读）────────────────────────
function conclusionFileOf(runId) {
  return path.join(CONCLUSION_DIR, `${runId}.json`);
}

function storeConclusion(run, conclusion) {
  try {
    fs.mkdirSync(CONCLUSION_DIR, { recursive: true });
    fs.writeFileSync(conclusionFileOf(run.runId), JSON.stringify(conclusion, null, 1));
  } catch (e) {
    console.error(`[conclusions] 写入失败：${e.message}`);
  }
}

function loadStoredConclusion(runId) {
  try {
    return JSON.parse(fs.readFileSync(conclusionFileOf(runId), "utf8"));
  } catch {
    return null;
  }
}

function conclusionBrief(run) {
  const c = run && run.conclusion;
  if (!c) return null;
  return {
    verdict: c.verdict,
    headline: c.headline,
    generatedAt: c.generatedAt,
    trust: c.trust ? c.trust.level : null,
    grade: c.trust && c.trust.grade ? c.trust.grade.level : null,
    gradeAtRun: run.trustAtRun ? run.trustAtRun.grade : null,
    llm: c.llm ? { status: c.llm.status, engine: c.llm.engine || "" } : { status: "pending" },
  };
}

async function buildAndStoreConclusion(run) {
  const job = JOB_MAP.get(run.jobId);
  const conclusion = CONCLUSIONS.buildConclusion(run, job);
  // 记录式设计的显式标注：门禁不通过时 loop.rounds / lakehouse.loop 照常执行（记录本轮、写入 marts），
  // 但这两类节点的结论必须带上「本轮数据未通过门禁」提示，防止被当成质量合格的数据结论引用
  if (run.jobId === "loop.rounds" || run.jobId === "lakehouse.loop") {
    const gi = (run.inputs || []).find((i) => (i.role === "gate" || i.node === "eval.regression") && i.runId);
    const g = gi && runById(gi.runId);
    if (g && (g.gateFailed || (g.conclusion && g.conclusion.verdict === "fail"))) {
      conclusion.caveats = (conclusion.caveats || []).concat([CONCLUSIONS.L(
        "本轮发布门禁不通过：该节点只是按记录式设计把本轮结果写入台账/湖仓，数据本身未达到发布标准，不能作为合格数据结论引用。",
        "The release gate failed this round: this node only records the round / writes marts by design; the data did not meet the release bar and must not be cited as a passing conclusion."
      )]);
    }
  }
  withTrust(run, conclusion); // 先算可信度，LLM 解读要拿到它
  run.conclusion = conclusion;
  storeConclusion(run, conclusion);
  saveState();
  if (conclusion.verdict !== "insufficient" && conclusion.verdict !== "done" && LLM.isConfigured()) {
    // LLM 解读异步补齐；失败只降级，不影响事实结论
    LLM.generateNarration(conclusion)
      .then((res) => {
        conclusion.llm = res;
        run.conclusion = conclusion;
        storeConclusion(run, conclusion);
        saveState();
      })
      .catch((e) => {
        conclusion.llm = { status: "failed", reason: e.message };
        storeConclusion(run, conclusion);
      });
  } else {
    conclusion.llm = { status: "disabled", reason: "未配置 LLM（DEEPSEEK_API_KEY）" };
    storeConclusion(run, conclusion);
  }
  return conclusion;
}

// 旧口径的通用结论（无专属规则却判了 pass）：读取时按新规则重建
function isStaleGeneric(run, c) {
  if (!c || c.rebuildSkipped) return false;
  // 结论规则升级后，旧版本规则生成的结论自动重建（否则改了规则，旧报告仍显示旧口径）
  const ver = CONCLUSIONS.ENGINE && CONCLUSIONS.ENGINE.version;
  if (ver && c.engine && c.engine.version && c.engine.version !== ver) return true;
  return !CONCLUSIONS.COVERED.includes(run.jobId) && c.verdict !== "done" && run.status === "success";
}

// ── 结论重建只读「这次运行自己的版本快照」，不读会被后续运行覆盖的实时产物目录 ──
// 用快照搭一个只读视图目录（符号链接），结构与 produces 在 artifactsDir 下的相对路径一致，结论规则无需改动。
const SNAPVIEW_DIR = path.join(RUNTMP, "snapview");
function snapshotView(run) {
  const job = JOB_MAP.get(run.jobId);
  if (!job || !run.artifactsDir) return null;
  const mine = readAssets(run.projectId || "default").filter((a) => a.runId === run.runId && a.kind !== "table" && a.path);
  if (!mine.length) return null;
  const view = path.join(SNAPVIEW_DIR, run.runId);
  try {
    fs.rmSync(view, { recursive: true, force: true });
    let linked = 0;
    for (const prod of job.produces || []) {
      const live = path.resolve(escPath(prod, { artifacts: run.artifactsDir, inputs: run.inputsDir || INPUTS }));
      const rel = path.relative(run.artifactsDir, live);
      if (!rel || rel.startsWith("..")) continue; // 只处理写在 artifacts 下的产物
      const a = mine.find((x) => x.name === path.basename(live));
      if (!a) continue;
      const src = path.join(ROOT, a.path);
      if (!fs.existsSync(src)) continue;
      const dst = path.join(view, rel);
      fs.mkdirSync(path.dirname(dst), { recursive: true });
      fs.symlinkSync(src, dst);
      linked += 1;
    }
    return linked ? view : null;
  } catch {
    return null;
  }
}
function rebuildFromSnapshot(run, job) {
  const view = snapshotView(run);
  if (!view) return null;
  try {
    const c = CONCLUSIONS.buildConclusion({ ...run, artifactsDir: view }, job);
    c.source = { kind: "snapshot", note: "按本次运行入账的版本快照生成" };
    return c;
  } finally {
    try {
      fs.rmSync(view, { recursive: true, force: true });
    } catch {
      /* 忽略 */
    }
  }
}

function ensureConclusion(run, opts = {}) {
  const allowLlm = opts.llm !== false;
  const liveNow = liveRuns.get(run.runId);
  if (liveNow && !liveNow.concluded) {
    // 进程已退出但入账/结论还没写完：返回占位，不落盘，避免竞态生成错误结论
    return { verdict: "pending", pending: true, headline: { zh: "结论生成中…", en: "Concluding…" }, runId: run.runId };
  }
  if (run.conclusion && !isStaleGeneric(run, run.conclusion)) return withTrust(run, run.conclusion);
  let stored = loadStoredConclusion(run.runId);
  if (isStaleGeneric(run, stored)) stored = null;
  if (stored) {
    withTrust(run, stored);
    run.conclusion = stored;
    if (allowLlm && !stored.llm && stored.verdict !== "insufficient" && stored.verdict !== "done" && LLM.isConfigured()) {
      LLM.generateNarration(stored)
        .then((res) => {
          stored.llm = res;
          storeConclusion(run, stored);
          saveState();
        })
        .catch((e) => {
          stored.llm = { status: "failed", reason: e.message };
          storeConclusion(run, stored);
        });
    }
    return stored;
  }
  const job = JOB_MAP.get(run.jobId);
  const prev = run.conclusion || loadStoredConclusion(run.runId);
  let c = null;
  if (!liveNow && run.status === "success") c = rebuildFromSnapshot(run, job);
  if (!c && prev && !liveNow) {
    // 没有本次运行的快照（早于版本快照，或已被清理）：保留原结论，不拿实时目录里别人的产物重建
    prev.rebuildSkipped = "无本次运行的版本快照，保留原结论（不按实时产物目录重建）";
    withTrust(run, prev);
    run.conclusion = prev;
    return prev;
  }
  if (!c) c = CONCLUSIONS.buildConclusion(run, job);
  withTrust(run, c);
  run.conclusion = c;
  storeConclusion(run, c);
  if (allowLlm && c.verdict !== "insufficient" && c.verdict !== "done" && LLM.isConfigured()) {
    LLM.generateNarration(c)
      .then((res) => {
        c.llm = res;
        storeConclusion(run, c);
        saveState();
      })
      .catch((e) => {
        c.llm = { status: "failed", reason: e.message };
        storeConclusion(run, c);
      });
  } else {
    c.llm = { status: "disabled", reason: "未配置 LLM（DEEPSEEK_API_KEY）" };
  }
  return c;
}

const REPORT_CSS = `
:root{--paper:#f3ede0;--surface:#fbf7ee;--ink:#221b12;--ink-soft:#3a2f22;--muted:#6d5f4d;--line:#d8cfbc;--line-strong:#bfb29a;--signal:#b23a1c;--ok:#2e6b43;--warn:#8a5b00;--err:#a92a1c;--chart-1:#4a6b8a;--chart-2:#8a6a3b;--chart-3:#5c7a52;--chart-4:#8f4f3e;--chart-5:#6b5b8a;--font-sans:"PingFang SC","Hiragino Sans GB","Noto Sans SC","Microsoft YaHei",sans-serif;--font-mono:"SF Mono","JetBrains Mono","Source Code Pro",Menlo,Consolas,monospace}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.8 var(--font-sans)}
.wrap{max-width:860px;margin:0 auto;padding:40px 24px 64px}
.kicker{font:12px/1.4 var(--font-mono);letter-spacing:.04em;color:var(--muted);text-transform:uppercase}
h1{font-size:28px;line-height:1.3;margin:8px 0 4px}
h2{font-size:20px;margin:36px 0 10px;border-bottom:1px solid var(--line);padding-bottom:6px}
h3{font-size:15px;margin:22px 0 8px}
.meta{display:flex;flex-wrap:wrap;gap:8px 16px;margin:10px 0 0;color:var(--muted);font-size:13px}
.badge{display:inline-flex;align-items:center;gap:6px;padding:2px 10px;border:1px solid var(--line);border-radius:4px;font-size:13px;background:var(--surface)}
.badge.pass{border-color:var(--ok);color:var(--ok)}
.badge.warn{border-color:var(--warn);color:var(--warn)}
.badge.fail{border-color:var(--err);color:var(--err)}
.badge.insufficient{border-color:var(--muted);color:var(--muted)}
.badge.done{border-color:var(--line-strong);color:var(--muted)}
.badge.trust-trusted{border-color:var(--ok);color:var(--ok)}.badge.trust-partial{border-color:var(--warn);color:var(--warn)}
.badge.trust-untrusted{border-color:var(--signal);color:var(--signal)}.badge.trust-none{border-color:var(--line-strong);color:var(--muted)}
.trust{border:1px solid var(--line);border-left:4px solid var(--line-strong);padding:10px 14px;margin:16px 0;background:var(--surface)}
.trust-trusted{border-left-color:var(--ok)}.trust-partial{border-left-color:var(--warn)}.trust-untrusted{border-left-color:var(--signal)}
.trust-head{font-weight:600;margin-bottom:6px}.trust ul{margin:0;padding-left:18px;font-size:13px;line-height:1.7}
.trust .ck-ok b{color:var(--ok)}.trust .ck-warn b{color:var(--warn)}.trust .ck-fail b{color:var(--signal)}.trust .ck-na b{color:var(--muted)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin:18px 0 0}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:4px;padding:10px 12px}
.kpi .v{font:600 20px/1.2 var(--font-mono);font-variant-numeric:tabular-nums}
.kpi .l{font-size:12px;color:var(--muted);margin-top:2px}
.chart{margin:14px 0;background:var(--surface);border:1px solid var(--line);border-radius:4px;padding:10px 12px}
.interpret{background:var(--surface);border-left:3px solid var(--signal);padding:12px 16px;margin:16px 0;white-space:pre-wrap}
.caveats,.actions{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0;padding:0;list-style:none}
.caveats li{border:1px dashed var(--line-strong);border-radius:4px;padding:4px 10px;font-size:13px;color:var(--ink-soft)}
.actions a{display:inline-block;border:1px solid var(--line-strong);border-radius:4px;padding:4px 10px;font-size:13px;color:var(--ink);text-decoration:none;background:var(--surface)}
.evidence{font:12px/1.7 var(--font-mono);color:var(--muted);word-break:break-all}
.ai{background:repeating-linear-gradient(0deg,#f6f0e3,#f6f0e3 1px,#fbf7ee 1px,#fbf7ee 15px);border:1px dashed var(--line-strong);border-radius:4px;padding:12px 16px;margin:12px 0}
.ai .tag{font:11px/1 var(--font-mono);color:var(--warn);text-transform:uppercase;letter-spacing:.06em}
.en{color:var(--ink-soft);font-size:14px;border-top:1px solid var(--line);padding-top:14px;margin-top:18px}
hr{border:none;border-top:1px solid var(--line);margin:30px 0}
footer{margin-top:40px;color:var(--muted);font-size:12px}
`;

function renderChartBlock(spec, conclusion) {
  const svg = CHARTS.renderSVG(spec, "zh");
  return `<figure class="chart">${svg}</figure>`;
}

function renderConclusionHtml(run, conclusion) {
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const verdictText = { pass: "通过 PASS", warn: "关注 WARN", fail: "不达标 FAIL", insufficient: "数据不足 INSUFFICIENT", done: "仅执行 DONE" }[conclusion.verdict] || conclusion.verdict;
  const tr = conclusion.trust;
  const ST = { ok: "✓", warn: "!", fail: "✗", na: "—" };
  const trustBlock = tr
    ? `<div class="trust trust-${esc(tr.level)}"><div class="trust-head">可信度：${esc(tr.label)}</div>
       <ul>${(tr.checks || []).map((k) => `<li class="ck-${esc(k.status)}"><b>${ST[k.status] || "?"} ${esc(k.label)}</b> ${esc(k.detail)}</li>`).join("")}</ul></div>`
    : "";
  const inputs = effectiveInputs(conclusion.inputs).map((i) => `${esc(i.key)}=${esc(inputTag(i))}`).join(" · ");
  const fmtT = (t) => (t ? new Date(t).toLocaleString("zh-CN", { hour12: false }) : "—");
  const kpis = (conclusion.metrics || []).map((m) => `<div class="kpi"><div class="v">${esc(m.display != null ? m.display : m.value)}</div><div class="l">${esc(m.label && (m.label.zh || m.label))}</div></div>`).join("");
  const charts = (conclusion.charts || []).map((c) => renderChartBlock(c, conclusion)).join("");
  const caveats = (conclusion.caveats || []).map((c) => `<li>${esc(c.zh)}</li>`).join("");
  const actions = (conclusion.nextActions || []).map((a) => `<a href="http://127.0.0.1:8400/#/run/${esc(conclusion.runId)}">${esc(a.label && (a.label.zh || a.label))}</a>`).join("");
  const llm = conclusion.llm || { status: "disabled" };
  // 非「可信」报告：全页水印 + 顶部警示条，防止被当成业务结论转发
  const untrustedMark = tr && tr.level !== "trusted"
    ? `<div aria-hidden="true" style="position:fixed;inset:0;display:flex;align-items:center;justify-content:center;font-size:64px;font-weight:700;color:rgba(192,57,43,.09);transform:rotate(-24deg);pointer-events:none;z-index:9">${esc(tr.label)} · 非可信结论</div>`
    : "";
  const untrustedBanner = tr && tr.level !== "trusted"
    ? `<div style="background:#fde8e8;border:2px solid #c0392b;color:#7b1d1d;padding:10px 14px;margin:0 0 14px;font-weight:600;border-radius:6px">⚠ 本报告可信度为「${esc(tr.label)}」：没有满足可靠生产链路的全部条件，只能用于排查与学习，不能作为业务结论引用。未满足项见下方「可信度」列表。</div>`
    : "";
  const aiBlock = llm.status === "ready" && llm.narration
    ? `<div class="ai"><div class="tag">AI 解读 · DeepSeek · ${esc(llm.narration ? "" : "")}仅供参考</div><p>${esc(llm.narration.zh.interpretation)}</p><p class="en">${esc(llm.narration.en.interpretation)}</p></div>`
    : `<div class="ai"><div class="tag">AI 解读</div><p>${esc(llm.reason || "未生成 AI 解读（LLM 未配置或生成失败），以上为确定性事实结论。")}</p></div>`;
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(conclusion.jobTitle)} · 运行结论 · ${esc(conclusion.runId)}</title>
<style>${REPORT_CSS}</style></head>
<body>${untrustedMark}<div class="wrap">${untrustedBanner}
  <div class="kicker">self-data-close · 运行结论报告 · ${esc(conclusion.runId)}</div>
  <h1>${esc(conclusion.jobTitle)}</h1>
  <div class="meta">
    <span class="badge ${esc(conclusion.verdict)}">${esc(verdictText)}</span>
    ${tr ? `<span class="badge trust-${esc(tr.level)}">${esc(tr.label)}</span>` : ""}
    <span>${esc(conclusion.stageTitle || conclusion.stage)}</span>
    <span>运行于 ${esc(fmtT(conclusion.startedAt))}</span>
    <span>结论生成于 ${esc(fmtT(conclusion.generatedAt))}</span>
    ${inputs ? `<span>输入：${inputs}</span>` : ""}
  </div>
  ${conclusion.gate ? `<p class="en" style="border:none;margin:6px 0 0;padding:0">判定规则：${esc(conclusion.gate.zh || "")}</p>` : ""}
  <div style="display:none">
  </div>
  ${trustBlock}
  <h2>结论 / Conclusion</h2>
  <p style="font-size:18px;line-height:1.6;margin:8px 0 4px">${esc(conclusion.headline && conclusion.headline.zh)}</p>
  <p class="en">${esc(conclusion.headline && conclusion.headline.en)}</p>
  ${kpis ? `<div class="kpis">${kpis}</div>` : ""}
  ${charts}
  <h2>数据解读</h2>
  <div class="interpret">${esc(conclusion.interpretation && conclusion.interpretation.zh)}</div>
  <div class="interpret" style="border-left-color:var(--line-strong)">${esc(conclusion.interpretation && conclusion.interpretation.en)}</div>
  ${aiBlock}
  ${caveats ? `<h3>边界与注意事项</h3><ul class="caveats">${caveats}</ul>` : ""}
  ${actions ? `<h3>下一步</h3><div class="actions">${actions}</div>` : ""}
  <h2>证据</h2>
  <div class="evidence">
    runId: ${esc(conclusion.runId)}<br>
    ${effectiveInputs(conclusion.inputs).map((i) => esc(i.key) + "=" + esc(inputTag(i)) + (i.upstream && i.upstream.length ? "（上游：" + esc(i.upstream.map((u) => u.key + "=" + inputTag(u)).join(" · ")) + "）" : "") + "（" + esc(i.path || "") + "）").join("<br>")}
    <br>代码：${esc(codeTag(conclusion.code))}${conclusion.code && conclusion.code.patch ? "（" + esc(conclusion.code.patch) + "）" : ""}
    ${conclusion.resolvedCmd ? "<br>命令：" + esc(conclusion.resolvedCmd) : ""}
  </div>
  <footer>由 self-data-close 自动生成 · 事实结论来自产物文件，可复现；AI 解读仅供参考。</footer>
</div></body></html>`;
}

function startJob(job, extraEnv, params, inputs, preNotes, defaulted) {
  const project = getProject((extraEnv && extraEnv.projectId) || "default") || getProject("default");
  const run = makeRun(job, project.id, projectArtifacts(project.id), projectInputs(project.id), params, inputs);
  run.paramsDefaulted = defaulted || [];
  bumpTrustGen();
  fs.mkdirSync(run.artifactsDir, { recursive: true });
  fs.mkdirSync(run.inputsDir, { recursive: true });
  const cwd = job.cwd === "dataclose" ? WORK : ROOT;
  const runtimeEnv = Object.fromEntries(Object.entries(extraEnv || {}).map(([k, v]) => [k, typeof v === "string" ? v
    .replace(/\$\{PROJ\}/g, ROOT)
    .replace(/\$\{DATACLOSE\}/g, WORK)
    .replace(/\$\{INPUTS\}/g, run.inputsDir)
    .replace(/\$\{ARTIFACTS\}/g, run.artifactsDir) : v]));
  const cmd = expandCmd(job.cmd, { artifacts: run.artifactsDir, inputs: run.inputsDir });
  // 参数在 source env.sh 之后再导出一次：shell 环境或 env.sh 里同名的通用变量（LIMIT / SEED / BATCH…）不能覆盖卡片参数。
  // 值已在入口校验（数字或受限字符集），可安全放进单引号。
  const paramExports = (job.params || [])
    .map((d) => d.key.toUpperCase())
    .filter((K) => runtimeEnv && runtimeEnv[K] != null)
    .map((K) => `export ${K}='${String(runtimeEnv[K]).replace(/'/g, "")}';`)
    .join(" ");
  const script = `source "${path.join(WORK, "env.sh")}" >/dev/null 2>&1 || true; ${paramExports} cd "${cwd}"; ${cmd}`;

  const logStream = fs.createWriteStream(run.logFile, { flags: "a" });
  const live = {
    run,
    logStream,
    chunks: [],
    total: 0,
    dropped: 0,
    subs: new Set(),
    killTimer: null,
  };

  const env = {
    ...process.env,
    ...(job.env || {}),
    ...(runtimeEnv || {}),
    PYTHONUNBUFFERED: "1",
    PATH: `/opt/homebrew/bin:/usr/local/bin:${process.env.PATH || ""}`,
    DATACLOSE_DIR: WORK,
  };
  // 运行绑定代码版本 + 血缘文件（脚本经 SDC_LINEAGE 读取多级上游，避免读实时目录）
  run.code = codeVersion(job, run, cwd, cmd);
  env.SDC_RUN_ID = run.runId;
  try {
    const lineageFile = path.join(RUNS_DIR, `${run.runId}.lineage.json`);
    fs.writeFileSync(
      lineageFile,
      JSON.stringify({ runId: run.runId, jobId: job.id, projectId: run.projectId, root: ROOT, inputs: lineageInputs(inputs, 6) }, null, 2)
    );
    env.SDC_LINEAGE = lineageFile;
    run.lineageFile = path.relative(ROOT, lineageFile);
  } catch {
    /* 血缘文件写失败不阻断运行；依赖它的脚本会自行报错 */
  }

  let child;
  try {
    child = spawn("bash", ["-c", script], {
      cwd,
      env,
      detached: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } catch (e) {
    finishRun(live, "error", -1, `spawn 失败：${e.message}`);
    return run;
  }

  live.child = child;
  const KEEP = 400 * 1024;

  const onData = (buf) => {
    const text = buf.toString("utf8");
    live.total += text.length;
    live.chunks.push({ start: live.total - text.length, text });
    while (live.chunks.length > 0 && live.total - live.chunks[0].start > KEEP) {
      live.dropped = live.chunks[0].start + live.chunks[0].text.length;
      live.chunks.shift();
    }
    logStream.write(text);
    for (const sub of live.subs) {
      try {
        sub(text);
      } catch {
        /* 订阅者断开 */
      }
    }
  };
  child.stdout.on("data", onData);
  child.stderr.on("data", onData);

  const timeoutMs = (job.timeout || 1800) * 1000;
  live.killTimer = setTimeout(() => {
    appendLog(live, `\n[web] 超过 ${job.timeout}s 时限，发送停止信号（8 秒后强制结束）\n`);
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      /* 已退出 */
    }
    live.killTimer2 = setTimeout(() => {
      try {
        process.kill(-child.pid, "SIGKILL");
      } catch {
        /* 已退出 */
      }
    }, 8000);
  }, timeoutMs);

  child.on("close", (code, signal) => {
    clearTimeout(live.killTimer);
    if (live.killTimer2) clearTimeout(live.killTimer2);
    // 门禁作业：约定的退出码表示「判定不通过」——运行本身成功，结果照常入账，判定交给结论层
    const gateFail = job.gateExitCode != null && code === job.gateExitCode;
    if (gateFail) live.run.gateFailed = true;
    const status = code === 0 || gateFail ? "success" : "error";
    const note = signal ? `signal ${signal}` : gateFail ? `门禁判定：不通过（退出码 ${code}，运行本身成功，结果已入账）` : "";
    finishRun(live, status, code, note).catch((e) =>
      appendLog(live, `\n[web] 收尾失败：${e.message}\n`)
    );
  });
  child.on("error", (e) => {
    clearTimeout(live.killTimer);
    if (live.killTimer2) clearTimeout(live.killTimer2);
    finishRun(live, "error", -1, e.message).catch((err) =>
      appendLog(live, `\n[web] 收尾失败：${err.message}\n`)
    );
  });

  liveRuns.set(run.runId, live);
  const resolvedCmd = expandShellVars(cmd, env);
  run.resolvedCmd = resolvedCmd; // 证据：实际生效的命令（参数与输入已代入）
  saveState();
  const paramLine = Object.keys(params || {}).length
    ? `[web] 参数：${Object.entries(params).map(([k, v]) => `${k}=${v}${(defaulted || []).includes(k) ? "（默认）" : ""}`).join(" · ")}\n`
    : "";
  const inputLine = (inputs || []).length
    ? `[web] 输入：${inputs
        .map((i) => `${i.key}=${inputTag(i)}`)
        .join(" · ")}\n`
    : "";
  run.preconditions = preNotes || [];
  const preLine = (preNotes || []).map((n) => `[web] 前置：${n}\n`).join("");
  appendLog(live, `[web] ${job.title}（${job.id}）启动于 ${cwd}\n[web] 代码：${codeTag(run.code)}\n${preLine}${paramLine}${inputLine}[web] 命令：${resolvedCmd}\n\n`);
  return run;
}

function appendLog(live, text) {
  live.total += text.length;
  live.chunks.push({ start: live.total - text.length, text });
  live.logStream.write(text);
  for (const sub of live.subs) {
    try {
      sub(text);
    } catch {
      /* 忽略 */
    }
  }
}

async function finishRun(live, status, code, note) {
  if (live.finished) return;
  live.finished = true;
  bumpTrustGen();
  const tail = note ? `\n[web] ${note}\n` : "";
  appendLog(live, `${tail}[web] 退出码 ${code} · 状态 ${status === "success" ? "成功" : "失败"} · 结束于 ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}\n`);
  live.run.status = status === "success" ? "success" : "error";
  live.run.exitCode = code;
  live.run.endedAt = new Date().toISOString();
  if (live.run.status === "success" && live.run.projectId) {
    try {
      await snapshotAssets(live, live.run, JOB_MAP.get(live.run.jobId));
    } catch (e) {
      appendLog(live, `\n[web] 数据入账失败：${e.message}\n`);
    }
  }
  // D4：湖仓类作业结束后先刷新湖内盘点，再算可信度
  if (/^(lakehouse\.|storage\.|quality\.dbt$|quality\.dbt-case$)/.test(live.run.jobId)) {
    try {
      await refreshLakeInventory();
    } catch {
      /* 盘点失败只影响可信度提示 */
    }
  }
  try {
    await buildAndStoreConclusion(live.run);
  } catch (e) {
    appendLog(live, `\n[web] 结论生成失败：${e.message}\n`);
  }
  // 新增用例试跑：编译 / 执行出错（不是「断言失败」）就删掉草稿，不留下坏用例
  if (live.run.dryRunCase) {
    const rep = dbtReportOf(live.run);
    const c = rep && (rep.cases || [])[0];
    const keep = c && (c.status === "pass" || c.status === "fail" || c.status === "warn");
    live.run.dryRunCase.kept = Boolean(keep);
    if (!keep) {
      try {
        fs.unlinkSync(path.join(ROOT, live.run.dryRunCase.file));
      } catch {
        /* 已不存在 */
      }
      appendLog(live, `[web] 试跑没有成功执行（${c ? c.status + "：" + (c.message || "") : "没有结果"}）：已删除草稿 ${live.run.dryRunCase.file}\n`);
    } else appendLog(live, `[web] 试跑完成（${c.status}${c.failures ? "，" + c.failures + " 行违规" : ""}）：用例已保存到 ${live.run.dryRunCase.file}（未提交 git）\n`);
    DBT_CAT_CACHE.sig = "";
  }
  live.concluded = true;
  saveState();
  // 站点上分开跑完的 Grokking 没有调度器实例，报告节点不会被调用。扫描是闭环最后一步，这里补一份总报告。
  if (live.run.status === "success" && live.run.jobId === "grok.sweep" && !(live.run.orch && live.run.orch.instance)) {
    const pid = live.run.projectId || "default";
    launchPipelineReport(pid, "chain", "Grokking 扫描结束后自动汇总总报告").catch((e) => console.error(`[pipeline] Grokking 总报告失败：${e.message}`));
  }
  // 算术涌现的闭环最后一步是曲线。同理，站点上分开跑完时自动出一份总报告。
  if (live.run.status === "success" && live.run.jobId === "arith.curve" && !(live.run.orch && live.run.orch.instance)) {
    const pid = live.run.projectId || "default";
    launchPipelineReport(pid, "chain-arith", "算术涌现曲线结束后自动汇总总报告").catch((e) => console.error(`[pipeline] 算术涌现总报告失败：${e.message}`));
  }
  // 小说长程状态追踪的闭环最后一步是对比报告。同理，站点上分开跑完时自动出一份总报告。
  if (live.run.status === "success" && live.run.jobId === "novel.compare" && !(live.run.orch && live.run.orch.instance)) {
    const pid = live.run.projectId || "default";
    launchPipelineReport(pid, "chain-novel", "小说 B0~B3 对比结束后自动汇总总报告").catch((e) => console.error(`[pipeline] 小说总报告失败：${e.message}`));
  }
  for (const sub of live.subs) {
    try {
      sub(null, { end: true, status: live.run.status });
    } catch {
      /* 忽略 */
    }
  }
  live.subs.clear();
  live.logStream.end();
  setTimeout(() => liveRuns.delete(live.run.runId), 1000);
}

// ── DolphinScheduler 会话与代理 ──────────────────────────────────────
let dsSession = { cookie: null, loggedAt: 0 };

async function dsLogin() {
  const body = new URLSearchParams({ userName: DS_USER, userPassword: DS_PASS }).toString();
  const resp = await fetch(DS_API + "/dolphinscheduler/login", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body,
    signal: AbortSignal.timeout(8000),
  });
  const text = await resp.text();
  let sid = null;
  try {
    const data = JSON.parse(text);
    sid = data && data.data && data.data.sessionId;
  } catch {
    /* 解析失败走 cookie */
  }
  if (!sid) {
    const setCookie = resp.headers.get("set-cookie") || "";
    const m = setCookie.match(/sessionId=([^;]+)/);
    if (m) sid = m[1];
  }
  if (!sid) throw new Error("DolphinScheduler 登录失败，未取得会话");
  dsSession = { cookie: `sessionId=${sid}`, loggedAt: Date.now() };
  return dsSession;
}

function looksUnauthorized(status, body) {
  if (status === 401) return true;
  if (typeof body === "string" && /"code":\s*1004[34]/.test(body)) return true;
  return false;
}

async function dsFetch(pathname, opts = {}) {
  if (!dsSession.cookie) await dsLogin();
  const doFetch = () =>
    fetch(DS_API + "/dolphinscheduler" + pathname, {
      method: opts.method || "GET",
      headers: Object.assign({ Accept: "application/json", Cookie: dsSession.cookie }, opts.headers || {}),
      body: opts.body,
      signal: AbortSignal.timeout(opts.timeout || 15000),
      redirect: "manual",
    });
  let resp = await doFetch();
  let text = await resp.text();
  if (looksUnauthorized(resp.status, text)) {
    await dsLogin();
    resp = await doFetch();
    text = await resp.text();
  }
  return { resp, text };
}

async function dsProxy(req, res, subpath) {
  const url = new URL(req.url, "http://localhost");
  const qs = url.search || "";
  const target = "/" + subpath + qs;
  try {
    let body;
    if (["POST", "PUT", "DELETE", "PATCH"].includes(req.method)) body = await readBody(req);
    const headers = {};
    if (req.headers["content-type"]) headers["Content-Type"] = req.headers["content-type"];
    const { resp, text } = await dsFetch(target, { method: req.method, body, headers });
    const buf = Buffer.from(text);
    res.writeHead(resp.status, {
      "Content-Type": resp.headers.get("content-type") || "application/json; charset=utf-8",
      "Content-Length": buf.length,
      "Cache-Control": "no-store",
    });
    res.end(buf);
  } catch (e) {
    sendError(res, 502, `DolphinScheduler 请求失败：${e.message}`);
  }
}

// ── 探针 ────────────────────────────────────────────────────────────
async function probeFetch(url, ms = 3000) {
  const t0 = Date.now();
  const resp = await fetch(url, { signal: AbortSignal.timeout(ms), redirect: "follow" });
  return { status: resp.status, ms: Date.now() - t0 };
}

async function collectHealth() {
  const services = [];
  const add = async (id, name, fn) => {
    try {
      const r = await fn();
      services.push({ id, name, ok: r.ok, ms: r.ms, note: r.note || "" });
    } catch (e) {
      services.push({ id, name, ok: false, ms: null, note: e.message.includes("timed out") ? "超时" : "未启动或不可达" });
    }
  };

  await Promise.all([
    add("ds-api", "调度 API", async () => {
      const { resp, text } = await dsFetch("/projects?pageSize=1&pageNo=1", { timeout: 5000 });
      let ok = resp.status === 200;
      try {
        ok = ok && JSON.parse(text).code === 0;
      } catch {
        ok = false;
      }
      return { ok, ms: null };
    }),
    add("ds-ui", "调度控制台", async () => {
      const r = await probeFetch(DS_UI);
      return { ok: r.status < 500, ms: r.ms };
    }),
    add("minio", "MinIO 对象存储", async () => {
      const r = await probeFetch("http://127.0.0.1:9001/");
      return { ok: r.status < 500, ms: r.ms };
    }),
    add("iceberg-rest", "Iceberg REST", async () => {
      const r = await probeFetch("http://127.0.0.1:8181/v1/config");
      return { ok: r.status < 500, ms: r.ms };
    }),
    add("spark", "Spark UI", async () => {
      const r = await probeFetch("http://127.0.0.1:8080/");
      return { ok: r.status < 500, ms: r.ms };
    }),
    add("jupyter", "Jupyter", async () => {
      const r = await probeFetch(JUPYTER_URL + "/lab");
      return { ok: r.status < 500, ms: r.ms };
    }),
    add("trino", "Trino SQL", async () => {
      const r = await probeFetch(TRINO_URL + "/v1/status");
      return { ok: r.status < 500, ms: r.ms };
    }),
  ]);

  services.sort((a, b) => a.id.localeCompare(b.id));
  const up = services.filter((s) => s.ok).length;
  return {
    checkedAt: new Date().toISOString(),
    services,
    summary: { up, total: services.length },
  };
}

let healthCache = { at: 0, value: null };
async function health(force) {
  if (!force && healthCache.value && Date.now() - healthCache.at < 8000) return healthCache.value;
  const value = await collectHealth();
  healthCache = { at: Date.now(), value };
  return value;
}

function inputOptions(projectId) {
  const root = projectInputs(projectId || "default");
  const files = [], dirs = [];
  const walk = (dir, rel) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (e.name.startsWith(".")) continue;
      const abs = path.join(dir, e.name);
      const r = rel ? path.join(rel, e.name) : e.name;
      if (e.isDirectory()) {
        dirs.push({ value: "${INPUTS}/" + r.split(path.sep).join("/"), label: r.split(path.sep).join("/") });
        walk(abs, r);
      } else if (e.isFile()) {
        let bytes = 0;
        try { bytes = fs.statSync(abs).size; } catch { /* 忽略 */ }
        const label = r.split(path.sep).join("/");
        files.push({ value: "${INPUTS}/" + label, label, bytes, ext: path.extname(e.name).toLowerCase(), group: path.dirname(label) === "." ? "inputs" : path.dirname(label) });
      }
    }
  };
  walk(root, "");
  files.sort((a, b) => a.label.localeCompare(b.label));
  dirs.sort((a, b) => a.label.localeCompare(b.label));
  return { files: files.slice(0, 2000), dirs: dirs.slice(0, 500) };
}

function walkFiles(root, filter) {
  let files = 0;
  let bytes = 0;
  const stack = [root];
  while (stack.length) {
    const dir = stack.pop();
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const e of entries) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) stack.push(p);
      else if (e.isFile()) {
        if (!filter || filter(p)) {
          files += 1;
          try {
            bytes += fs.statSync(p).size;
          } catch {
            /* 忽略 */
          }
        }
      }
    }
  }
  return { files, bytes };
}

function sizeOf(p) {
  try {
    const st = fs.statSync(p);
    return st.isDirectory() ? walkFiles(p) : { files: 1, bytes: st.size };
  } catch {
    return { files: 0, bytes: 0 };
  }
}

let invCache = { at: 0, value: null };
function inventory() {
  if (invCache.value && Date.now() - invCache.at < 20000) return invCache.value;
  const dsRoot = path.join(WORK, "datasets", "data");
  const datasets = [];
  const cameras = {};
  try {
    for (const name of fs.readdirSync(dsRoot).sort()) {
      const p = path.join(dsRoot, name);
      if (!fs.statSync(p).isDirectory()) continue;
      const isCam = name.toLowerCase().startsWith("cam_");
      const s = walkFiles(p, isCam ? (f) => /\.(jpe?g|png)$/i.test(f) : undefined);
      datasets.push({ name, files: s.files, bytes: s.bytes });
      if (isCam) cameras[name] = s.files;
    }
  } catch {
    /* 数据集目录不存在 */
  }
  const label2 = path.join(dsRoot, "training", "label_2");
  const labelCount = (() => {
    try {
      return fs.readdirSync(label2).filter((f) => f.endsWith(".txt")).length;
    } catch {
      return 0;
    }
  })();
  const nuscJson = (() => {
    try {
      return walkFiles(path.join(dsRoot, "v1.0-mini"), (f) => f.endsWith(".json")).files;
    } catch {
      return 0;
    }
  })();

  const artifacts = [];
  try {
    for (const name of fs.readdirSync(ARTIFACTS).sort()) {
      const p = path.join(ARTIFACTS, name);
      const s = sizeOf(p);
      artifacts.push({ name, files: s.files, bytes: s.bytes, mtime: fs.statSync(p).mtime.toISOString() });
    }
  } catch {
    /* 无产物 */
  }
  const inputs = [];
  try {
    for (const name of fs.readdirSync(INPUTS).sort()) {
      const p = path.join(INPUTS, name);
      const s = sizeOf(p);
      inputs.push({ name, files: s.files, bytes: s.bytes });
    }
  } catch {
    /* 无输入 */
  }

  const value = {
    datasets,
    cameras,
    labelCount,
    nuscJson,
    artifacts,
    inputs,
    datasetDirExists: fs.existsSync(path.join(dataclose(), "datasets", "data")),
  };
  invCache = { at: Date.now(), value };
  return value;
}

function dataclose() {
  return WORK;
}

// ── 湖仓服务入口、元数据与 SQL 查询 ────────────────────────────────
const SERVICE_CATALOG = [
  {
    id: "minio",
    probe: "minio",
    name: "MinIO 对象存储",
    role: "管理",
    desc: "桶与对象的存储层，S3 兼容。Spark 写入、Trino 读取的 warehouse 桶都在这里，也能直接上传下载原始数据。",
    entries: [
      { kind: "open", label: "打开管理台", href: "http://localhost:9001" },
      { kind: "open", label: "S3 端点", href: "http://localhost:9000" },
    ],
    note: `账号 ${process.env.MINIO_ROOT_USER || "admin"}（密码见 .env 的 MINIO_ROOT_PASSWORD），控制台 9001，S3 接口 9000`,
  },
  {
    id: "iceberg-rest",
    probe: "iceberg-rest",
    name: "Iceberg REST 目录",
    role: "元数据",
    desc: "表目录服务：命名空间、表、快照与版本都通过 REST 接口管理，Spark 与 Trino 共用同一份元数据。",
    entries: [
      { kind: "action", action: "explore", label: "浏览命名空间" },
      { kind: "open", label: "REST 配置", href: "http://localhost:8181/v1/config" },
    ],
    note: "端口 8181；本页「元数据浏览」直接读它",
  },
  {
    id: "spark",
    probe: "spark",
    name: "Spark 计算",
    role: "计算",
    desc: "批处理与交互开发：Spark UI 看 Jobs/Stages/Executors，Jupyter 里用 PySpark 读写 Iceberg 表，Thrift 服务给 SQL 客户端。",
    entries: [
      { kind: "open", label: "Spark UI", href: "http://localhost:8080" },
      { kind: "open", label: "打开 Jupyter", href: "http://localhost:8890/lab" },
    ],
    note: "Spark UI 8080 · Jupyter 8890（已免登录）· Thrift 10000（beeline -u jdbc:hive2://localhost:10000）",
  },
  {
    id: "trino",
    probe: "trino",
    name: "Trino SQL 查询",
    role: "查询",
    desc: "联邦查询引擎，通过 Iceberg REST 目录查表。控制台内置 SQL 工作台，跑完就能看结果与耗时。",
    entries: [
      { kind: "action", action: "workbench", label: "SQL 工作台" },
      { kind: "open", label: "Trino UI", href: "http://localhost:8090/ui/" },
    ],
    note: "端口 8090；工作台在下方，直接写 SQL",
  },
];

function servicesWithStatus() {
  const byId = new Map(((healthCache.value && healthCache.value.services) || []).map((x) => [x.id, x]));
  return SERVICE_CATALOG.map((s) => {
    const p = byId.get(s.probe);
    return { ...s, status: p ? (p.ok ? "up" : "down") : "unknown", ms: p ? p.ms : null };
  });
}

async function icebergGet(pathname) {
  const resp = await fetch(REST_URL + pathname, {
    headers: { Accept: "application/json" },
    signal: AbortSignal.timeout(8000),
  });
  const text = await resp.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch {
    /* 非 JSON */
  }
  if (!resp.ok) {
    const msg = (data && ((data.error && data.error.message) || data.message)) || `Iceberg REST ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

async function trinoStatement(sql) {
  const user = process.env.TRINO_USER || "admin";
  const t0 = Date.now();
  const first = await fetch(TRINO_URL + "/v1/statement", {
    method: "POST",
    headers: { "X-Trino-User": user, "X-Trino-Source": "self-data-close", "Content-Type": "text/plain" },
    body: sql,
    signal: AbortSignal.timeout(60000),
  });
  const firstText = await first.text();
  let data = JSON.parse(firstText);
  if (!first.ok) throw new Error((data.error && data.error.message) || data.message || `Trino ${first.status}`);
  let columns = [];
  const rows = [];
  if (data.columns) columns = data.columns;
  if (data.data) for (const r of data.data) rows.push(r);
  if (data.error) throw new Error(data.error.message);
  let guard = 0;
  const ROW_CAP = 10000;
  while (data.nextUri && guard++ < 120 && rows.length < ROW_CAP) {
    const resp = await fetch(data.nextUri, {
      headers: { "X-Trino-User": user },
      signal: AbortSignal.timeout(60000),
    });
    const text = await resp.text();
    data = JSON.parse(text);
    if (data.columns && !columns.length) columns = data.columns;
    if (data.data) for (const r of data.data) rows.push(r);
    if (data.error) throw new Error(data.error.message);
  }
  return { columns, rows: rows.slice(0, ROW_CAP), elapsedMs: Date.now() - t0, truncated: rows.length >= ROW_CAP };
}

// ── 路由 ────────────────────────────────────────────────────────────
const WEB = path.join(ROOT, "web");
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".txt": "text/plain; charset=utf-8",
  ".csv": "text/csv; charset=utf-8",
  ".jsonl": "application/x-ndjson; charset=utf-8",
  ".parquet": "application/octet-stream",
  ".mp4": "video/mp4",
  ".webp": "image/webp",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
};

function resolveInside(rootDir, rel) {
  // 路径段判定（path.relative）而非字符串前缀；realpath 跟随符号链接，防止出界
  const root = fs.realpathSync(rootDir);
  const candidate = path.resolve(root, String(rel || "").replace(/^[/\\]+/, ""));
  let abs;
  try {
    abs = fs.realpathSync(candidate);
  } catch {
    abs = candidate; // 不存在时保留原路径，交给后面 404
  }
  const relToRoot = path.relative(root, abs);
  if (relToRoot.startsWith("..") || path.isAbsolute(relToRoot)) return null;
  return abs;
}

function serveAssetFile(req, res, asset, relParam) {
  let abs;
  try {
    abs = resolveInside(path.join(ROOT, asset.path), relParam);
  } catch {
    return sendError(res, 403, "路径越界");
  }
  if (!abs) return sendError(res, 403, "路径越界");
  fs.stat(abs, (err, st) => {
    if (err || !st.isFile()) return sendError(res, 404, "文件不存在");
    const type = TYPES[path.extname(abs).toLowerCase()] || "application/octet-stream";
    const sendRange = (range) => {
      let start = 0;
      let end = st.size - 1;
      let m = null;
      if (range) {
        m = /^bytes=(\d*)-(\d*)$/.exec(String(range).trim());
        if (m) {
          if (m[1] === "" && m[2]) {
            start = Math.max(0, st.size - Number(m[2]));
            end = st.size - 1;
          } else {
            start = Number(m[1] || 0);
            end = m[2] ? Number(m[2]) : st.size - 1;
          }
        }
      }
      const isPartial = Boolean(m);
      if (!Number.isFinite(start) || !Number.isFinite(end)) {
        start = 0;
        end = st.size - 1;
      }
      end = Math.min(end, st.size - 1);
      if (isPartial && (start >= st.size || start > end)) {
        res.writeHead(416, { "Content-Range": `bytes */${st.size}`, "Accept-Ranges": "bytes" });
        return res.end();
      }
      const headers = {
        "Content-Type": type,
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Content-Length": end - start + 1,
      };
      if (isPartial) headers["Content-Range"] = `bytes ${start}-${end}/${st.size}`;
      res.writeHead(isPartial ? 206 : 200, headers);
      const rs = fs.createReadStream(abs, { start, end });
      rs.on("error", () => {
        try {
          res.destroy();
        } catch {
          /* 忽略 */
        }
      });
      rs.pipe(res);
    };
    try {
      sendRange(req.headers.range);
    } catch (e) {
      if (!res.headersSent) sendError(res, 500, e.message);
      else res.destroy();
    }
  });
}

// ── 作业代码目录（卡片背后的可查看/可编辑代码）─────────────────────
const CODE_BACKUP = path.join(DATA, "code-backups");
const CODE_EXT = /\.(py|sh|ya?ml|sql|md|txt|json|toml|cfg|conf|gradle|java|scala|js|css|html)$/i;
// 第一档（业务算法代码，可在线编辑）与第二档（胶水代码，只读）
const T1_JOBS = new Set([
  "data.fineweb", "collect.extract-frames", "collect.normalize", "collect.pointcloud",
  "quality.phash", "quality.nuscenes-phash", "quality.minhash", "quality.semantic",
  "spark.binary", "clean.yolo",
  "dataset.build", "dataset.coco", "dataset.sampling", "dataset.hfpack", "spark.tokenize",
  "train.yolo-ft", "train.eval-qwen", "train.eval-dry",
  "eval.coco-map", "eval.contamination", "eval.regression",
  "sim.drive", "sim.arm", "sim.bc_arm", "stream.spark", "stream.flink",
  "quality.dbt",
]);
const T2_JOBS = new Set([
  "clean.kappa", "dataset.inspect", "clean.cvat", "eval.harness",
  "sim.check", "stream.produce", "stream.consume",
]);
const EXTRA_CODE = [
  { path: "dbt/models/sources.yml", label: "dbt 数据质量断言", lang: "yaml", jobs: ["quality.dbt"] },
  { path: "streaming/docker-compose.yml", label: "Kafka 流式栈编排", lang: "yaml", jobs: ["stream.up", "stream.down"] },
  { path: "streaming/flink/docker-compose.yml", label: "Flink 集群编排", lang: "yaml", jobs: ["stream.flink"] },
  { path: "streaming/flink/jobs/jobs.sql", label: "Flink SQL 作业程序", lang: "sql", jobs: ["stream.flink"] },
];

function codeAbs(rel) {
  const base = rel.startsWith("projects/") ? WORK : ROOT;
  return path.resolve(base, rel);
}
function codeHash(rel) {
  return crypto.createHash("sha1").update(rel).digest("hex").slice(0, 8);
}
function backupNameOf(rel) {
  return `${new Date().toISOString().replace(/[:.]/g, "-")}-${codeHash(rel)}-${path.basename(rel)}`;
}
function listBackups(rel) {
  if (!fs.existsSync(CODE_BACKUP)) return [];
  const suffix = `-${codeHash(rel)}-${path.basename(rel)}`;
  return fs
    .readdirSync(CODE_BACKUP)
    .filter((f) => f.endsWith(suffix))
    .sort()
    .reverse();
}

function codeLang(rel) {
  const ext = path.extname(rel).toLowerCase();
  return (
    { ".py": "python", ".sh": "shell", ".yml": "yaml", ".yaml": "yaml", ".sql": "sql",
      ".md": "markdown", ".json": "json", ".js": "javascript", ".java": "java",
      ".scala": "scala", ".gradle": "gradle", ".toml": "toml", ".css": "css", ".html": "html" }[ext] || "text"
  );
}
// #6：网页改代码只在开发模式开放（.env 里 SDC_DEV_MODE=1）。默认只读：生产脚本应走 git 提交，
// 否则「代码可追溯」只能记录成未提交改动，结论降为部分可信
const DEV_MODE = process.env.SDC_DEV_MODE === "1";
function codeEditable(rel, jobIds) {
  if (!DEV_MODE) return false;
  if (rel.startsWith("projects/")) return false;           // 教学脚本只读
  if (!/^(scripts|dbt|streaming)\//.test(rel)) return false; // 只开放这三类目录
  if (!CODE_EXT.test(rel)) return false;                    // 仅文本类文件
  if (/docker-compose/i.test(path.basename(rel))) return false; // 编排文件只读
  if (rel === "server.js" || rel === "jobs.js") return false;
  return jobIds.some((id) => T1_JOBS.has(id));
}
const codeMetaCache = new Map();
function buildCodeCatalog() {
  const map = new Map();
  const add = (rel, jobId, jobTitle, stage) => {
    if (!rel) return;
    const e = map.get(rel) || { path: rel, label: path.basename(rel), lang: codeLang(rel), jobs: [], stage: stage || "", lines: 0, mtime: "" };
    if (jobId && !e.jobs.some((j) => j.id === jobId)) e.jobs.push({ id: jobId, title: jobTitle, stage: stage || "" });
    map.set(rel, e);
  };
  for (const j of JOBS) {
    const m = String(j.cmd).match(/(?:"|')?([^"'\s]*(?:scripts?|projects|datasets|labs)\/[^"'\s]+\.(?:py|sh))(?:"|')?/);
    if (!m) continue;
    let rel = m[1].replace("${PROJ}/", "").replace("${DATACLOSE}/", "");
    if (rel.startsWith("datasets/")) continue; // 下载脚本属于固定管道
    add(rel, j.id, j.title, j.stage);
  }
  for (const e of EXTRA_CODE) for (const jid of e.jobs) add(e.path, jid, "", "storage");
  const out = [];
  for (const e of map.values()) {
    const abs = codeAbs(e.path);
    try {
      const st = fs.statSync(abs);
      if (!st.isFile()) continue;
      const cached = codeMetaCache.get(e.path);
      if (!cached || cached.mtimeMs !== st.mtimeMs || cached.size !== st.size) {
        const lines = fs.readFileSync(abs, "utf8").split("\n").length;
        codeMetaCache.set(e.path, { mtimeMs: st.mtimeMs, size: st.size, lines });
      }
      e.lines = codeMetaCache.get(e.path).lines;
      e.mtime = st.mtime.toISOString();
    } catch {
      continue;
    }
    e.editable = codeEditable(e.path, e.jobs.map((j) => j.id));
    e.readonly = !e.editable;
    e.tier = e.editable ? 1 : (e.path.startsWith("projects/") || e.jobs.some((j) => T2_JOBS.has(j.id)) ? 2 : 3);
    out.push(e);
  }
  out.sort((a, b) => (a.stage || "z").localeCompare(b.stage || "z") || a.path.localeCompare(b.path));
  return out;
}
function checkCode(rel, content) {
  // 保存前的基本语法检查：Python 用 venv py_compile；shell 用 bash -n；YAML 用 venv yaml
  const abs = codeAbs(rel);
  const low = rel.toLowerCase();
  const tmp = path.join(RUNTMP, `.check-${crypto.randomUUID().slice(0, 8)}${path.extname(low)}`);
  const run = (cmd, args) => {
    const r = spawnSync(cmd, args, { timeout: 20000 });
    if (r.error) return `检查器不可用：${r.error.code || r.error.message}`;
    if (r.status !== 0) return String(r.stderr || r.stdout || "").split("\n").slice(-8).join("\n");
    return "";
  };
  try {
    fs.writeFileSync(tmp, content);
    if (low.endsWith(".py")) {
      if (!fs.existsSync(VENV_PY)) return { ok: false, error: `Python 解释器不存在：${VENV_PY}` };
      // 输出 .pyc 到 tmp 旁并删除，避免 data/tmp/__pycache__ 残留
      const cfile = tmp + ".pyc";
      const err = run(VENV_PY, ["-c", "import py_compile,sys; py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)", tmp, cfile]);
      try {
        fs.unlinkSync(cfile);
      } catch {
        /* 忽略 */
      }
      if (err) return { ok: false, error: err };
    } else if (low.endsWith(".sh")) {
      const err = run("bash", ["-n", tmp]);
      if (err) return { ok: false, error: err };
    } else if (/\.(ya?ml)$/.test(low)) {
      const err = run(VENV_PY, ["-c", "import yaml,sys; yaml.safe_load(open(sys.argv[1]))", tmp]);
      if (err) return { ok: false, error: err };
    } else if (low.endsWith(".json")) {
      try {
        JSON.parse(content);
      } catch (e) {
        return { ok: false, error: "JSON 解析失败：" + e.message };
      }
    } else if (low.endsWith(".js")) {
      const err = run(process.execPath, ["--check", tmp]);
      if (err) return { ok: false, error: err };
    } else if (low.endsWith(".toml")) {
      const err = run(VENV_PY, ["-c", "import tomllib,sys; tomllib.load(open(sys.argv[1],'rb'))", tmp]);
      if (err) return { ok: false, error: err };
    } else if (low.endsWith(".sql")) {
      // SQL 没有通用静态校验：做最小结构检查（引号/括号配平 + 至少一条语句），真实校验交给作业运行
      const quotes = (content.match(/'/g) || []).length % 2;
      const parens = (content.match(/\(/g) || []).length - (content.match(/\)/g) || []).length;
      if (quotes) return { ok: false, error: "SQL 单引号不配平（疑似未闭合字符串）" };
      if (parens !== 0) return { ok: false, error: `SQL 括号不配平（差 ${parens}）` };
      if (!/\b(SELECT|INSERT|CREATE)\b/i.test(content)) return { ok: false, error: "SQL 里没有 SELECT/INSERT/CREATE 语句" };
    }
    return { ok: true };
  } finally {
    try {
      fs.unlinkSync(tmp);
    } catch {
      /* 忽略 */
    }
  }
}

function serveStatic(res, filePath) {
  fs.readFile(filePath, (err, buf) => {
    if (err) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("404");
      return;
    }
    // index.html：给 app.js / charts.js / styles.css 打上内容版本号，前端改动后浏览器一定拿到新文件
    if (path.basename(filePath) === "index.html") {
      const ver = (f) => {
        try {
          return crypto.createHash("sha1").update(fs.readFileSync(path.join(path.dirname(filePath), f))).digest("hex").slice(0, 10);
        } catch {
          return String(Date.now());
        }
      };
      buf = Buffer.from(String(buf).replace(/(src|href)="\/(app\.js|charts\.js|styles\.css|labs\.js|knowledge\.js)"/g, (m, a, f) => `${a}="/${f}?v=${ver(f)}"`));
    }
    res.writeHead(200, {
      "Content-Type": TYPES[path.extname(filePath).toLowerCase()] || "application/octet-stream",
      "Content-Length": buf.length,
      "Cache-Control": "no-store",
    });
    res.end(buf);
  });
}

function jobSummary(job, projectId) {
  const pid = projectId || "default";
  const runs = state.runs.filter((r) => r.jobId === job.id && (r.projectId || "default") === pid);
  const last = runs[runs.length - 1] || null;
  const running = runs.some((r) => r.status === "running");
  const inputs = (job.inputs || []).map((inp) => {
    const versions = readAssets(pid)
      .filter((a) => a.node === inp.node)
      .map((a) => a.version || 1)
      .filter((v, i, arr) => arr.indexOf(v) === i)
      .sort((a, b) => b - a);
    return {
      key: inp.key,
      label: inp.label || inp.key,
      node: inp.node,
      optional: Boolean(inp.optional),
      defaultLatest: Boolean(inp.defaultLatest),
      role: inp.role || null,
      supersedes:
        inp.supersedes ||
        (inp.optional && inp.role ? ((job.inputs || []).find((x) => !x.optional && x.role === inp.role) || {}).key || null : null),
      versions: versions.slice(0, 8),
      latest: versions.length ? versions[0] : null,
    };
  });
  const brief = last
    ? {
        runId: last.runId,
        jobId: last.jobId,
        status: last.status,
        startedAt: last.startedAt,
        endedAt: last.endedAt,
        exitCode: last.exitCode,
        note: last.note || "",
        gateFailed: Boolean(last.gateFailed),
        params: last.params || {},
        inputs: effectiveInputs(last.inputs).map((i) => ({ key: i.key, version: i.version, source: i.source, via: i.via || null })),
        code: last.code && last.code.available ? { commit: last.code.commit, dirty: last.code.dirty, serverStale: last.code.serverStale } : null,
        conclusion: conclusionBrief(last),
      }
    : null;
  return { ...job, lastRun: brief, running, inputOptions: inputs };
}

// 运行前置条件（服务端强制，返回 null 或拒绝原因）
// - requiresPass: [inputKey]：该输入的产出运行，其结论必须是 pass（门禁真正能挡住发布）
// - lakehouseQuality: true：使用湖仓导出数据时，该数据对应的入湖之后必须有一次通过的 dbt 门禁
// ── 前置条件（B1 needs 强制 · B3/B4 湖仓门禁 · D4 湖内实体探测 · 跨项目版本冲突）──────────
const GLOBAL_NEEDS = new Set(["storage.up", "stream.up", "quality.dbt"]); // 湖仓/流式栈全局共享，不分项目
const OPS_NEEDS = new Set(["storage.up", "stream.up"]); // 运维动作可能用 start.sh 在平台外完成：只提示不拦截
const LAKE_EXCLUSIVE = /^(lakehouse\.|storage\.|quality\.dbt$|quality\.dbt-case$)/;
// A1：湖仓类作业（入湖 / dbt / 导出 / 闭环入湖 / 栈启停）共用同一个湖仓，彼此全局互斥——
// 之前只判「同一个作业 id」，入湖与 dbt、导出可以并发，调度器重入或手动连点时会读到写了一半的表。
// TOCTOU 补丁：isBusy 检查与 startJob 之间隔着 await checkPreconditions（含 Trino 探测），
// 两个并发请求可能同时通过检查后并行启动——LAKE_PENDING 在 await 前先占坑，await 期间其他湖仓请求直接 409。
const LAKE_PENDING = new Set();
function isBusy(job, projectId) {
  if (LAKE_EXCLUSIVE.test(job.id)) {
    return LAKE_PENDING.size > 0 || state.runs.some((r) => r.status === "running" && LAKE_EXCLUSIVE.test(r.jobId));
  }
  return state.runs.some((r) => r.jobId === job.id && r.status === "running" && (r.projectId || "default") === projectId);
}
function busyHolder(job) {
  return state.runs.find((r) => r.status === "running" && LAKE_EXCLUSIVE.test(job.id) && LAKE_EXCLUSIVE.test(r.jobId)) || null;
}
// 运行索引：避免到处 state.runs.find 线性查找（运行只追加，长度或数组变化即重建）
let RUN_INDEX = null;
let RUN_INDEX_SRC = null;
let RUN_INDEX_N = -1;
function runById(id) {
  if (!RUN_INDEX || RUN_INDEX_SRC !== state.runs || RUN_INDEX_N !== state.runs.length) {
    RUN_INDEX = new Map(state.runs.map((r) => [r.runId, r]));
    RUN_INDEX_SRC = state.runs;
    RUN_INDEX_N = state.runs.length;
  }
  return id ? RUN_INDEX.get(id) : undefined;
}
// 一次运行实际生效的数据集（可选输入生效者优先，与 _lake.dataset_identity 口径一致）
function dsOf(run) {
  const ins = effectiveInputs(run && run.inputs);
  return ins.find((x) => x.role === "dataset" && x.optional) || ins.find((x) => x.role === "dataset") || null;
}
const sqlLit = (v) => "'" + String(v).replace(/'/g, "''") + "'";
// 实时探测：该数据集版本是否仍在湖里（true / false / null=湖仓不可达）
async function lakeHas(node, version) {
  try {
    const r = await trinoStatement(`SELECT count(*) FROM iceberg.raw.dataset_images WHERE dataset_node = ${sqlLit(node)} AND dataset_version = ${Number(version)}`);
    return Number((r.rows[0] || [0])[0]) > 0;
  } catch (e) {
    if (/does not exist/i.test(String(e.message))) return false;
    return null;
  }
}
// 湖仓实体盘点（可信度检查用，后台每分钟刷新；湖仓作业结束后立即刷新）
let LAKE_INV = { at: 0, ok: false, versions: new Set(), marts: null, error: "尚未探测" };
async function refreshLakeInventory() {
  try {
    let versions = new Set();
    try {
      const r = await trinoStatement("SELECT dataset_node, dataset_version, count(*) FROM iceberg.raw.dataset_images GROUP BY 1, 2");
      versions = new Set(r.rows.map((x) => `${x[0]}:${x[1]}`));
    } catch (e) {
      if (!/does not exist/i.test(String(e.message))) throw e;
    }
    let marts = 0;
    try {
      const m = await trinoStatement("SELECT count(*) FROM iceberg.marts.eval_runs");
      marts = Number((m.rows[0] || [0])[0]);
    } catch (e) {
      if (!/does not exist/i.test(String(e.message))) throw e;
    }
    LAKE_INV = { at: Date.now(), ok: true, versions, marts, error: "" };
  } catch (e) {
    LAKE_INV = { at: Date.now(), ok: false, versions: new Set(), marts: null, error: String(e.message || e).slice(0, 120) };
  }
  bumpTrustGen();
  return LAKE_INV;
}
// dbt 运行的作用域：读该次运行快照里的 dbt_gate.json（旧运行没有 → 视为整个湖仓）
const DBT_SCOPE_CACHE = new Map();
function dbtScopeOf(r) {
  if (DBT_SCOPE_CACHE.has(r.runId)) return DBT_SCOPE_CACHE.get(r.runId);
  let sc = null;
  try {
    const a = readAssets(r.projectId || "default").find((x) => x.runId === r.runId && x.name === "dbt_gate.json");
    const f = a ? path.join(ROOT, a.path) : "";
    if (f && fs.existsSync(f)) sc = JSON.parse(fs.readFileSync(f, "utf8")).scope || null;
    if (sc && typeof sc === "string") sc = { mode: "all" };
  } catch {
    sc = null;
  }
  if (r.status !== "running") DBT_SCOPE_CACHE.set(r.runId, sc);
  return sc;
}
// 湖仓质量门禁：该数据集版本的最近一次入湖之后，全局最近一次 dbt（不论成败）必须通过
function lakeGate(projectId, ds) {
  const tag = ds ? `${ds.node} v${ds.version}` : "该数据集";
  const ingest = state.runs
    .filter((x) => (x.projectId || "default") === projectId && x.jobId === "lakehouse.ingest" && x.status === "success")
    .filter((x) => {
      if (!ds) return true;
      const d = dsOf(x);
      return d && d.node === ds.node && d.version === ds.version;
    })
    .sort((a, b) => String(b.endedAt).localeCompare(String(a.endedAt)))[0];
  if (!ingest) return { error: `前置条件未满足：${tag} 没有成功入湖记录（先运行「数据集入湖」）` };
  if (state.runs.some((x) => x.jobId === "quality.dbt" && x.status === "running")) {
    return { error: "前置条件未满足：dbt 质量门禁正在运行，等它结束再启动" };
  }
  // B3：dbt 检查的是整个湖仓（全部版本），湖仓不分项目——不再按项目过滤 dbt 运行
  // #4：只认「作用域覆盖该版本」的 dbt（scope=all，或 scope=version 且就是这个版本）；其它版本的门禁结果不连坐
  const covers = (x) => {
    const sc = dbtScopeOf(x);
    if (!sc || sc.mode !== "version") return true;
    return !ds || (sc.node === ds.node && Number(sc.version) === Number(ds.version));
  };
  const dbt = state.runs
    .filter((x) => x.jobId === "quality.dbt" && x.status !== "running" && String(x.startedAt) > String(ingest.endedAt) && covers(x))
    .sort((a, b) => String(b.startedAt).localeCompare(String(a.startedAt)))[0];
  if (!dbt) return { error: `前置条件未满足：入湖 ${ingest.runId}（${tag}）之后还没有跑过 dbt 质量门禁，先运行「数据质量门禁（dbt tests）」` };
  const dv = dbt.status === "success" && dbt.conclusion && dbt.conclusion.verdict;
  if (dv !== "pass") {
    return { error: `前置条件未满足：入湖 ${ingest.runId} 之后最近一次 dbt（${dbt.runId}）判定为「${dv || dbt.status}」——修复数据后重跑 dbt，通过才能继续` };
  }
  return { ingest, dbt, note: `湖仓质量门禁：dbt 运行 ${dbt.runId} 通过（入湖 ${ingest.runId} 之后）` };
}
async function checkPreconditions(job, list, projectId) {
  const notes = [];
  // B1：needs 依赖强制执行（以输入形式绑定了版本的依赖视为已满足）
  if (process.env.SDC_SKIP_NEEDS !== "1") {
    const usedNodes = new Set(effectiveInputs(list).map((x) => x.node));
    const missing = [];
    for (const n of job.needs || []) {
      if (usedNodes.has(n)) continue;
      const ok = state.runs.some((x) => x.jobId === n && x.status === "success" && (GLOBAL_NEEDS.has(n) || (x.projectId || "default") === projectId));
      if (ok) continue;
      if (OPS_NEEDS.has(n)) notes.push(`依赖「${(JOB_MAP.get(n) || {}).title || n}」在平台内没有成功记录（若已在平台外启动可忽略）`);
      else missing.push(n);
    }
    if (missing.length) {
      return { error: `前置条件未满足：依赖作业 ${missing.map((n) => `「${(JOB_MAP.get(n) || {}).title || n}」`).join("、")} 在本项目还没有成功运行过，先运行它们（确需跳过可用 SDC_SKIP_NEEDS=1 启动服务）` };
    }
  }
  for (const key of job.requiresProduction || []) {
    const i = (list || []).find((x) => x.key === key && x.source !== "unused");
    const r = i && i.runId ? runById(i.runId) : null;
    if (!r) continue; // 缺输入由 requiresPass 报
    let c = null;
    try {
      c = ensureConclusion(r, { llm: false });
    } catch {
      c = r.conclusion;
    }
    const g = c && c.trust && c.trust.grade;
    // 门禁之外，门禁所依据的评测也必须是生产级（双重确认，不只靠等级沿链传递）
    const evalIn = r && effectiveInputs(r.inputs).find((x) => x.role === "eval" && x.runId);
    const ge = evalIn ? gradeOfRun(runById(evalIn.runId)) : null;
    if (g && g.level === "production" && evalIn && (!ge || ge.level !== "production")) {
      return { error: `前置条件未满足：门禁依据的评测（运行 ${evalIn.runId}）是「${ge ? ge.label : "未认证"}」结论——${job.title}要求评测与门禁都是生产级` };
    }
    if (!g || g.level !== "production") {
      return { error: `前置条件未满足：${key}=v${i.version} 是「${g ? g.label : "未认证"}」结论（${g ? g.reasons.join("；") : "没有可信度结果"}）——${job.title}只接受编排流水线产出的生产级结论` };
    }
  }
  for (const key of job.requiresPass || []) {
    const i = (list || []).find((x) => x.key === key && x.source !== "unused");
    if (!i || !i.runId) return { error: `前置条件：需要选择 ${key} 的一个版本` };
    const r = runById(i.runId);
    const v = r && r.conclusion && r.conclusion.verdict;
    if (v !== "pass") {
      return { error: `前置条件未满足：${key}=v${i.version}（运行 ${i.runId}）判定为「${v || "未知"}」，不是通过——拒绝执行 ${job.title}` };
    }
  }
  // 湖仓对象前缀与分区按「节点/版本」命名、不含项目：禁止两个项目写同一个 (节点, 版本)
  if (job.id === "lakehouse.ingest") {
    const ds = dsOf({ inputs: list });
    if (ds) {
      const other = state.runs.find((x) => {
        if (x.jobId !== "lakehouse.ingest" || x.status !== "success" || (x.projectId || "default") === projectId) return false;
        const d = dsOf(x);
        return d && d.node === ds.node && d.version === ds.version;
      });
      if (other) {
        return { error: `湖仓按「节点/版本」存放、不区分项目：项目 ${other.projectId} 已把 ${ds.node} v${ds.version} 入湖（运行 ${other.runId}），本项目再入湖会覆盖它。请在原项目操作，或先产出新版本` };
      }
    }
  }
  // B4：湖仓导出本身就要求「入湖之后 dbt 通过」，并实时确认该版本仍在湖里（D4）
  if (job.id === "lakehouse.read") {
    const ds = dsOf({ inputs: list });
    const g = lakeGate(projectId, ds);
    if (g.error) return { error: g.error };
    if (ds) {
      const has = await lakeHas(ds.node, ds.version);
      if (has === null) return { error: "前置条件未满足：湖仓不可达（Trino 无响应），先启动湖仓栈" };
      if (has === false) return { error: `前置条件未满足：湖仓里已找不到 ${ds.node} v${ds.version}（湖仓可能被重置过），请重新入湖并跑 dbt` };
    }
    notes.push(g.note);
  }
  // 凡是消费湖仓导出的作业都检查质量门禁
  const lh = (list || []).find((x) => x.node === "lakehouse.read" && x.source !== "unused" && x.path);
  if (!lh && job.lakehouseQuality) {
    notes.push("训练/评测数据未经湖仓质量门禁（未使用湖仓导出输入）");
  }
  if (lh) {
    const readRun = runById(lh.runId);
    const g = lakeGate(projectId, readRun ? dsOf(readRun) : null);
    if (g.error) return { error: g.error.replace("前置条件未满足：", `前置条件未满足（湖仓导出 v${lh.version}）：`) };
    notes.push(g.note);
  }
  return { notes };
}

// ── 可信度检查：一份结论是否由「可靠链路加工」得到 ─────────────────────────
// 六项逐项给出依据：① 输入版本绑定 ② 代码可追溯 ③ 数据质量门禁 ④ 训练/测试泄漏 ⑤ 方法与数据真实性 ⑥ 结论规则
// level：trusted 可信 / partial 部分可信 / untrusted 不可作结论 / none 无数据结论（只有执行记录）
// 每次读取结论时重新计算（上游重跑、dbt 状态变化都会反映出来），不写死在结论文件里。
const TRUST_LABEL = { trusted: "可信", partial: "部分可信", untrusted: "不可作结论", none: "无数据结论" };
const METHOD_CAVEATS = {
  "mine.hard": "难例挖掘的规则（密集 / 类别 / 域偏移打分）用了 COCO 真值，真实回流池没有标注，定向收益会被高估",
};
const DATA_CONSUMER_STAGES = new Set(["train", "eval", "sim", "clean", "quality"]);
// 不声明版本输入、但读的东西本身就是固定版本或「整体」的作业：不算「未绑定」
const PINNED_BY_NATURE = {
  "quality.dbt": "按所选数据集版本（或 all=整个湖仓）断言，作用域记录在门禁报告里",
};
const EXTERNAL_SOURCES = {
  "data.coco": "COCO val2017 官方发布",
  "collect.nuscenes": "nuScenes v1.0-mini 官方发布",
  "collect.kitti": "KITTI object 官方标注",
};
function runConclusionOf(r) {
  return (r && (r.conclusion || loadStoredConclusion(r.runId))) || null;
}
function lineageRuns(run, maxDepth = 12) {
  const out = [];
  const seen = new Set([run.runId]);
  let frontier = [run];
  for (let d = 0; d < maxDepth && frontier.length; d++) {
    const next = [];
    for (const r of frontier) {
      for (const i of effectiveInputs(r.inputs)) {
        if (!i.runId || seen.has(i.runId)) continue;
        seen.add(i.runId);
        const u = runById(i.runId);
        if (u) {
          out.push(u);
          next.push(u);
        } else out.push({ runId: i.runId, jobId: i.node, missing: true });
      }
    }
    frontier = next;
  }
  return out;
}
function needsClosure(job, seen = new Set()) {
  for (const n of (job && job.needs) || []) {
    if (seen.has(n)) continue;
    seen.add(n);
    needsClosure(JOB_MAP.get(n), seen);
  }
  return seen;
}
function trustAudit(run, c) {
  const job = JOB_MAP.get(run.jobId);
  const checks = [];
  const add = (id, label, status, detail) => checks.push({ id, label, status, detail });
  const now = new Date().toISOString();
  if (run.status !== "success" || !c || c.generic || c.verdict === "done") {
    const why = run.status !== "success" ? "运行未成功，没有数据结论" : "该作业没有结论规则，只确认了命令执行成功（退出码 0），不代表数据合格";
    return { level: "none", label: TRUST_LABEL.none, checks: [{ id: "rule", label: "结论规则", status: "fail", detail: why }], checkedAt: now };
  }
  const ups = lineageRuns(run);
  const chain = [run, ...ups.filter((u) => !u.missing)];
  const nm = (r) => `${r.jobId}（${String(r.runId).slice(0, 8)}）`;
  // ① 输入版本绑定
  const own = effectiveInputs(run.inputs);
  const loose = own.filter((i) => i.source === "live-artifacts" || i.source === "missing");
  const lostUp = ups.filter((u) => u.missing);
  if (loose.length) {
    add("pinned", "输入版本绑定", "fail", `输入 ${loose.map((i) => i.key).join("、")} 不是版本快照（实时目录回退或缺失）`);
  } else if (PINNED_BY_NATURE[run.jobId]) {
    add("pinned", "输入版本绑定", "ok", PINNED_BY_NATURE[run.jobId]);
  } else if (job && !(job.inputs || []).length && (job.needs || []).length && job.needs.every((n) => EXTERNAL_SOURCES[n])) {
    add("pinned", "输入版本绑定", "ok", `读取固定版本的外部原始数据：${job.needs.map((n) => EXTERNAL_SOURCES[n]).join("、")}`);
  } else if (job && !(job.inputs || []).length && (job.needs || []).length) {
    add("pinned", "输入版本绑定", "warn", `该作业不声明版本输入，直接读实时目录（依赖 ${job.needs.join("、")}），结果对应不到具体数据版本`);
  } else if (lostUp.length) {
    add("pinned", "输入版本绑定", "warn", `上游运行记录已不存在：${lostUp.map((u) => u.runId).join("、")}（血缘断链；运行历史现已不再截断，这些记录在修复前就已丢失）`);
  } else {
    add("pinned", "输入版本绑定", "ok", own.length ? `${own.length} 个输入均为版本快照，上游 ${ups.length} 次运行可追溯` : "源头作业（无上游输入）");
  }
  // ② 代码可追溯（整条链，不只最后一跳）
  const noCode = chain.filter((r) => !r.code || r.code.available === false);
  const stale = chain.filter((r) => r.code && r.code.serverStale);
  const dirty = chain.filter((r) => r.code && r.code.dirty);
  if (noCode.length) {
    add("code", "代码可追溯", "warn", `${noCode.length}/${chain.length} 次运行没有代码版本记录（早于版本绑定）：${noCode.slice(0, 4).map(nm).join("、")}${noCode.length > 4 ? " 等" : ""}——需用当前代码重跑这些上游`);
  } else if (stale.length) {
    add("code", "代码可追溯", "warn", `${stale.slice(0, 3).map(nm).join("、")} 运行时服务未重启，作业定义可能是旧版`);
  } else if (dirty.length) {
    add("code", "代码可追溯", "warn", `${dirty.length} 次运行带未提交改动（patch 已存、可复现，但未入库）：${dirty.slice(0, 3).map(nm).join("、")}`);
  } else {
    add("code", "代码可追溯", "ok", `链路上 ${chain.length} 次运行均绑定干净的 commit`);
  }
  // ③ 数据质量门禁（只对「消费数据集训练/评测/挖掘」的链路要求）
  const lakeRuns = chain.filter((r) => effectiveInputs(r.inputs).some((i) => i.node === "lakehouse.read"));
  const consumers = chain.filter((r) => {
    const j = JOB_MAP.get(r.jobId);
    return j && DATA_CONSUMER_STAGES.has(j.stage) && effectiveInputs(r.inputs).some((i) => /^dataset\./.test(i.node || "") || i.node === "lakehouse.read");
  });
  if (lakeRuns.length) {
    const unpassed = lakeRuns.filter((r) => !(r.preconditions || []).some((n) => /湖仓质量门禁：dbt 运行 \S+ 通过/.test(String(n))));
    if (unpassed.length) add("quality", "数据质量门禁", "fail", `${unpassed.map(nm).join("、")} 读了湖仓数据，但没有记录到通过的 dbt 门禁`);
    else add("quality", "数据质量门禁", "ok", `读湖仓数据的 ${lakeRuns.length} 次运行均在 dbt 通过后执行`);
  } else if (consumers.length) {
    add("quality", "数据质量门禁", "warn", `${consumers.slice(0, 3).map(nm).join("、")} 直接读本地数据集目录，数据没有经过入湖 + dbt 质量门禁`);
  } else {
    add("quality", "数据质量门禁", "na", "链路不消费数据集训练或评测");
  }
  // ④ 训练/测试泄漏（链路里每次模型评测都要核对过）
  const evals = chain.filter((r) => r.jobId === "eval.coco-map");
  if (evals.length) {
    const st = evals.map((r) => {
      const rc = runConclusionOf(r);
      return { r, lk: rc && rc.checks && rc.checks.leakage };
    });
    const leaked = st.filter((x) => x.lk && x.lk.overlap > 0);
    const unk = st.filter((x) => !x.lk || !x.lk.checked);
    if (leaked.length) add("leakage", "训练/测试泄漏", "fail", `${leaked.map((x) => nm(x.r)).join("、")} 的测试集与训练集重叠`);
    else if (unk.length) add("leakage", "训练/测试泄漏", "warn", `${unk.map((x) => nm(x.r)).join("、")} 没有做泄漏检查（早于该检查，或训练集已不可追溯）`);
    else add("leakage", "训练/测试泄漏", "ok", `评测 ${evals.map((r) => String(r.runId).slice(0, 8)).join("、")} 已核对：训练/验证图与测试集零重叠`);
  } else {
    add("leakage", "训练/测试泄漏", "na", "链路中没有模型评测");
  }
  // ⑨ 训练与评测同一数据集版本（#2）：评测的测试集必须与挑战者训练集同一份 test 切分
  if (evals.length) {
    const st = evals.map((r) => ({ r, cs: (runConclusionOf(r) || {}).checks && (runConclusionOf(r) || {}).checks.consistency }));
    const bad = st.filter((x) => x.cs && x.cs.ok === false);
    const unk = st.filter((x) => !x.cs || !x.cs.checked);
    if (bad.length) add("dsver", "训练与评测同一数据集版本", "fail", `${bad.map((x) => nm(x.r)).join("、")} 的测试集与训练集不是同一份切分`);
    else if (unk.length) add("dsver", "训练与评测同一数据集版本", "warn", `${unk.map((x) => nm(x.r)).join("、")} 没有核对数据集版本（早于该检查，或训练报告缺数据集身份）`);
    else add("dsver", "训练与评测同一数据集版本", "ok", "评测测试集与训练集来自同一份 test 切分（test_ids_hash 一致）");
  }
  // ⑤ 方法与数据真实性
  const jobsInChain = new Set(chain.map((r) => r.jobId));
  if (job && !(job.inputs || []).length) for (const n of needsClosure(job)) jobsInChain.add(n);
  const demo = [...jobsInChain].filter((id) => (JOB_MAP.get(id) || {}).kind === "demo");
  const meth = [...jobsInChain].filter((id) => METHOD_CAVEATS[id]);
  if (demo.length) add("method", "方法与数据真实性", "fail", `链路含演示 / 模拟数据：${demo.join("、")}——不能作为业务结论`);
  else if (meth.length) add("method", "方法与数据真实性", "warn", meth.map((id) => METHOD_CAVEATS[id]).join("；"));
  else add("method", "方法与数据真实性", "ok", "真实数据与真实模型，未发现已知方法缺陷");
  // ⑦ 可复现：链路上每次运行引用的输入文件仍在磁盘上（被清理就无法复现，不能再算「可信」）
  const gone = chain.map((r) => ({ r, miss: missingInputFiles(r) })).filter((x) => x.miss.length);
  if (gone.length) {
    add("files", "可复现（输入文件仍在）", "fail", gone.slice(0, 3).map((x) => `${nm(x.r)} 的 ${x.miss.map((i) => `${i.key}=v${i.version}`).join("、")}`).join("；") + (gone.length > 3 ? ` 等 ${gone.length} 处` : "") + " 的文件已被清理——结论无法复现，需从备份恢复或重跑上游");
  } else {
    add("files", "可复现（输入文件仍在）", "ok", `链路上 ${chain.length} 次运行引用的输入文件都在`);
  }
  // ⑩ 结论可按本次运行的版本快照复核（#1）：没有快照的运行，结论可能在规则升级时被实时目录里别人的产物改写过
  if (CONCLUSIONS.COVERED.includes(run.jobId)) {
    const own = readAssets(run.projectId || "default").filter((a) => a.runId === run.runId && a.kind !== "table" && a.path && fs.existsSync(path.join(ROOT, a.path)));
    if (!own.length) {
      add("snapshot", "结论可按本次快照复核", "fail", "这次运行没有可用的版本快照（早于快照机制或已被清理）：结论无法按它自己的产物复核，历史上可能被后续运行的产物改写过——请重跑该作业");
    } else if (c.rebuildSkipped) {
      add("snapshot", "结论可按本次快照复核", "warn", c.rebuildSkipped);
    } else {
      add("snapshot", "结论可按本次快照复核", "ok", `本次运行的 ${own.length} 项快照仍在${c.source && c.source.kind === "snapshot" ? "，结论按快照生成" : ""}`);
    }
  }
  // ⑧ 湖仓实体仍在（D4：湖仓被重置后，历史入湖链路不能再算可信）
  const lakeChain = chain.filter((r) => r.jobId === "lakehouse.ingest" || r.jobId === "lakehouse.read");
  const loopChain = chain.filter((r) => r.jobId === "lakehouse.loop");
  if (lakeChain.length || loopChain.length) {
    if (!LAKE_INV.at) {
      add("lake", "湖仓实体仍在", "warn", "尚未探测湖仓（服务刚启动），稍后刷新");
    } else if (!LAKE_INV.ok) {
      add("lake", "湖仓实体仍在", "warn", `湖仓不可达（${LAKE_INV.error}），无法确认链路引用的湖内数据仍在`);
    } else {
      const gone = lakeChain.filter((r) => {
        const d = dsOf(r);
        return d && !LAKE_INV.versions.has(`${d.node}:${d.version}`);
      });
      const martsGone = loopChain.length > 0 && !(LAKE_INV.marts > 0);
      if (gone.length || martsGone) {
        const parts = [];
        if (gone.length) parts.push(`湖里已找不到 ${gone.map((r) => { const d = dsOf(r); return `${d.node} v${d.version}（${nm(r)}）`; }).join("、")}`);
        if (martsGone) parts.push("marts 闭环表为空");
        add("lake", "湖仓实体仍在", "fail", parts.join("；") + "——湖仓被重置过，需重新入湖、重跑闭环入湖与 dbt");
      } else {
        add("lake", "湖仓实体仍在", "ok", `链路引用的 ${lakeChain.length + loopChain.length} 次湖仓写入/读取，对应数据仍在湖里`);
      }
    }
  }
  // ⑪ 报告与 marts 对账（#3）
  if (loopChain.length) {
    const rcs = loopChain.map((r) => ({ r, rc: ((runConclusionOf(r) || {}).checks || {}).reconcile }));
    const bad = rcs.filter((x) => x.rc && x.rc.ok === false);
    const unk = rcs.filter((x) => !x.rc);
    if (bad.length) add("reconcile", "报告与 marts 对账", "fail", `${bad.map((x) => nm(x.r)).join("、")} 写入 marts 的数字与报告不一致`);
    else if (unk.length) add("reconcile", "报告与 marts 对账", "warn", `${unk.map((x) => nm(x.r)).join("、")} 没有对账（早于对账功能），重跑「闭环产物入湖」即可`);
    else add("reconcile", "报告与 marts 对账", "ok", `${rcs.map((x) => `${x.rc.fields} 个字段`).join("、")} 与报告一致`);
  }
  // ⑬ 门禁断言完整性：链上的 dbt 门禁跑的是不是完整的内置用例集（内置用例禁止停用；停用清单里出现内置用例视为篡改）
  const gates = chain.filter((r) => r.jobId === "quality.dbt");
  if (gates.length) {
    const reps = gates.map((r) => {
      try {
        const a = readAssets(r.projectId || "default").find((x) => x.runId === r.runId && x.node === "quality.dbt");
        return { r, g: a ? JSON.parse(fs.readFileSync(path.join(ROOT, a.path, "dbt_gate.json"), "utf8")) : null };
      } catch {
        return { r, g: null };
      }
    });
    const tampered = reps.filter((x) => x.g && (x.g.illegalDisabled || []).length);
    const legacy = reps.filter((x) => x.g && !x.g.suiteVersion);
    if (tampered.length) add("suite", "门禁断言完整性", "fail", `${tampered.map((x) => nm(x.r)).join("、")} 的停用清单里有内置用例（${tampered[0].g.illegalDisabled.join("、")}）——内置用例禁止停用`);
    else if (legacy.length === reps.length) add("suite", "门禁断言完整性", "ok", "门禁早于用例集版本记录（全量执行，无停用机制）");
    else add("suite", "门禁断言完整性", "ok", `门禁执行完整内置用例集（用例集版本 ${reps.map((x) => x.g && x.g.suiteVersion).filter(Boolean).join("、")}）`);
  }

  // ⑫ 信任旁路：评测时设置了跳过基线核验的环境变量（结论照出，但不能算可信）
  const bypass = chain.map((r) => {
    if (r.jobId !== "eval.coco-map") return null;
    try {
      const a = readAssets(r.projectId || "default").find((x) => x.runId === r.runId && x.node === "eval.coco-map");
      const j = a && JSON.parse(fs.readFileSync(path.join(ROOT, a.path, "coco_metrics.json"), "utf8"));
      return j && j.dataset_consistency && j.dataset_consistency.bypass ? { r, why: j.dataset_consistency.bypass } : null;
    } catch {
      return null;
    }
  }).filter(Boolean);
  if (bypass.length) add("bypass", "信任旁路", "warn", `${bypass.map((x) => nm(x.r)).join("、")}：${bypass[0].why}`);

  // ⑥ 结论规则
  add("rule", "结论规则", "ok", `专属结论规则（${(c.engine && c.engine.version) || "—"}）`);
  const level = checks.some((x) => x.status === "fail") ? "untrusted" : checks.some((x) => x.status === "warn") ? "partial" : "trusted";
  return { level, label: TRUST_LABEL[level], checks, chainRuns: chain.length, checkedAt: now, grade: productionGrade(run, c, level) };
}
// 生产级认证：可信度之上的第二层——结论必须出自「可靠的生产链路」才算生产级，门禁 / 发布 / 总报告总判定只认生产级。
// ① 在编排实例里运行；② 上游（同属流水线的作业）都来自同一实例；③ 代码干净；④ 可信度=可信 且有专属规则
// 生产级认证见 lib/grade.js（纯函数 + 单元测试）；上游等级取其结论里冻结的 grade，没有时现算（带递归保护）
const GRADE_LIB = require("./lib/grade.js");
const PIPELINE_JOBS = GRADE_LIB.PIPELINE_JOBS;
const GRADING = new Set();
function gradeOfRun(u) {
  if (!u) return null;
  const cached = u.conclusion && u.conclusion.trust && u.conclusion.trust.grade;
  if (cached) return cached;
  if (GRADING.has(u.runId) || u.status !== "success") return null;
  GRADING.add(u.runId);
  try {
    const c = ensureConclusion(u, { llm: false });
    return c && c.trust && c.trust.grade ? c.trust.grade : null;
  } catch {
    return null;
  } finally {
    GRADING.delete(u.runId);
  }
}
function productionGrade(run, c, level) {
  return GRADE_LIB.productionGrade(run, c, level, { runById, gradeOf: gradeOfRun, effectiveInputs });
}
// B8：可信度缓存——运行开始/结束、湖仓盘点刷新时整体失效，避免列表接口每次全量重算
let TRUST_GEN = 0;
const TRUST_CACHE = new Map();
function bumpTrustGen() {
  TRUST_GEN += 1;
}
function withTrust(run, c) {
  if (!c) return c;
  // 冻结可信度：运行结束后生成结论时冻结（kind=at-run，时间≈运行结束）；升级前就结束的历史运行在首次核验时补冻结（kind=backfill），页面如实标注
  const freeze = () => {
    if (c.trust && !run.trustAtRun && run.status !== "running") {
      const live = liveRuns.get(run.runId);
      const atRun = Boolean(live) || (run.endedAt && Date.now() - Date.parse(run.endedAt) < 10 * 60 * 1000);
      run.trustAtRun = { level: c.trust.level, grade: c.trust.grade ? c.trust.grade.level : null, reasons: c.trust.grade ? c.trust.grade.reasons : [],
        at: new Date().toISOString(), endedAt: run.endedAt || null, kind: atRun ? "at-run" : "backfill", engine: (c.engine && c.engine.version) || null };
    }
    c.trustAtRun = run.trustAtRun || null;
  };
  const hit = TRUST_CACHE.get(run.runId);
  if (hit && hit.gen === TRUST_GEN && hit.c === c && Date.now() - hit.at < 60000) {
    c.trust = hit.trust;
    freeze();
    return c;
  }
  try {
    c.trust = trustAudit(run, c);
  } catch (e) {
    c.trust = { level: "none", label: "检查失败", checks: [], error: e.message };
  }
  TRUST_CACHE.set(run.runId, { gen: TRUST_GEN, c, at: Date.now(), trust: c.trust });
  freeze();
  return c;
}

// 上游血缘：输入资产的产出运行 → 其生效输入（递归；每条分支独立防环）
function upstreamOf(runId, depth, seen) {
  const visited = seen || new Set();
  if (!runId || !depth || depth <= 0 || visited.has(runId)) return [];
  const r = runById(runId);
  if (!r) return [];
  const next = new Set(visited);
  next.add(runId);
  return effectiveInputs(r.inputs).map((i) => ({
    key: i.key,
    node: i.node,
    role: i.role || null,
    version: i.version,
    source: i.source,
    via: i.via || null,
    assetId: i.assetId || null,
    path: i.path || "",
    runId: i.runId || null,
    // producedBy：产出这个输入资产的作业；consumedBy：使用它的那次运行的作业
    producedBy: (runById(i.runId) || {}).jobId || null,
    consumedBy: r.jobId,
    upstream: upstreamOf(i.runId, depth - 1, next),
  }));
}
function lineageInputs(list, depth) {
  return effectiveInputs(list).map((i) => {
    const { upstream, ...rest } = i;
    return { ...rest, upstream: upstreamOf(i.runId, depth) };
  });
}

function codeVersion(job, run, cwd, cmd) {
  const commit = gitOut(["rev-parse", "--short=12", "HEAD"]);
  if (!commit) return { available: false, reason: "git 不可用或项目不是 git 仓库" };
  const lines = (gitOut(["status", "--porcelain", "--untracked-files=normal"]) || "").split("\n").filter(Boolean);
  const dirtyFiles = lines.filter((l) => !l.startsWith("??")).map((l) => l.slice(3));
  const untracked = lines.filter((l) => l.startsWith("??")).map((l) => l.slice(3));
  let patch = null;
  if (dirtyFiles.length) {
    const d = gitOut(["diff", "HEAD"]);
    if (d) {
      patch = path.join(RUNS_DIR, `${run.runId}.patch`);
      try {
        fs.writeFileSync(patch, d.slice(0, 4 * 1024 * 1024) + "\n");
      } catch {
        patch = null;
      }
    }
  }
  // 从展开后的命令里找脚本（${PROJ} 已是绝对路径，可能含空格；dataclose 作业是相对 cwd 的路径）
  const q = String(cmd).match(/"([^"]*(?:scripts|projects)\/[^"]+\.(?:py|sh))"/);
  const u = q ? null : String(cmd).match(/(\S*(?:scripts|projects)\/\S+\.(?:py|sh))/);
  const rawScript = q ? q[1] : u ? u[1] : null;
  const scriptAbs = rawScript ? path.resolve(cwd, rawScript) : null;
  const inRepo = scriptAbs ? !path.relative(ROOT, scriptAbs).startsWith("..") : null;
  return {
    available: true,
    commit,
    dirty: dirtyFiles.length > 0,
    dirtyFiles: dirtyFiles.slice(0, 50),
    untracked: untracked.slice(0, 50).map((f) => ({ path: f, sha: sha1File(path.join(ROOT, f)) })),
    patch: patch ? path.relative(ROOT, patch) : null,
    script: scriptAbs ? (inRepo ? path.relative(ROOT, scriptAbs) : scriptAbs) : null,
    scriptSha: scriptAbs ? sha1File(scriptAbs) : null,
    scriptInRepo: inRepo,
    jobsSha: sha1File(path.join(ROOT, "jobs.js")),
    serverCommit: SERVER_CODE.commit,
    serverStartedAt: SERVER_CODE.at,
    serverStale: Boolean(SERVER_CODE.commit && SERVER_CODE.commit !== commit),
  };
}
function codeTag(code) {
  if (!code) return "未记录（早于版本绑定）";
  if (!code.available) return `未记录（${code.reason || "git 不可用"}）`;
  const short = String(code.commit).slice(0, 7);
  const dirty = code.dirty ? ` + 未提交 ${code.dirtyFiles.length} 个文件${code.patch ? "（patch 已存）" : ""}` : "（干净）";
  const stale = code.serverStale ? " · ⚠ 服务启动后有新提交，作业定义/结论规则仍是启动时版本，请重启服务" : "";
  const ext = code.scriptInRepo === false ? ` · 脚本在仓库外（sha ${code.scriptSha || "—"}）` : "";
  return short + dirty + ext + stale;
}

// 输入在日志/报告/资产 note 里的统一写法：版本 + 实际来源
function inputTag(i) {
  if (!i) return "—";
  if (i.source === "unused") return "未使用";
  const v = i.version ? "v" + i.version : "—";
  if (i.source === "live-artifacts") return `${v}（实时产物回退）`;
  if (i.source === "missing") return `${v}（缺失）`;
  if (i.source === "via") return `${v}（经 ${i.via} 生效）`;
  return v;
}
function effectiveInputs(list) {
  return (list || []).filter((i) => i.source !== "unused");
}

// 解析作业输入：dataset=latest|v3 → 快照目录；无快照时回退实时产物目录
// 可选输入（optional）默认「不使用」，必须显式选择版本才生效，避免静默覆盖主输入；
// 声明了 supersedes 的输入（如 lakehouse 导出取代 dataset）生效时，会把被取代输入改写为其上游真实版本，
// 并在显式版本冲突时直接拒绝（400），保证「报告写的输入 = 实际用的数据」。
function resolveRunInputs(job, projectId, reqInputs, artifactsDir, orchInst) {
  const out = { env: {}, list: [] };
  for (const inp of job.inputs || []) {
    const assets = readAssets(projectId).filter((a) => a.node === inp.node);
    const versions = [...new Set(assets.map((a) => a.version || 1))].sort((a, b) => b - a);
    const rawReq = reqInputs && reqInputs[inp.key];
    const explicit = rawReq != null && String(rawReq).trim() !== "";
    const requested = String(rawReq || (inp.optional && !inp.defaultLatest ? "none" : "latest")).trim();
    if (inp.optional && (requested === "none" || requested === "")) {
      out.env[`IN_${inp.key.toUpperCase()}`] = "";
      out.list.push({ key: inp.key, label: inp.label || inp.key, node: inp.node, role: inp.role || null, optional: true, version: null, assetId: null, requested: "none", source: "unused", path: "" });
      continue;
    }
    // inp.asset 指定优先资产名（同一节点一次运行可能产出多个资产：数据集目录 + 报告 + 表）
    const pickAsset = (v) => {
      const pool = assets.filter((a) => (a.version || 1) === v);
      if (!pool.length) return null;
      if (inp.asset) {
        const named = pool.find((a) => a.name === inp.asset);
        if (named) return named;
      }
      return pool[0];
    };
    let chosen = null;
    if (requested === "pinned") {
      // 编排专用：取本实例「起点入湖节点」所用的数据集版本——整条实例只在入湖时解析一次 latest，之后全部沿用（消除版本漂移）
      if (!orchInst) throw new Error(`输入 ${inp.key}=pinned 只能在编排实例里使用`);
      const ing = state.runs.filter((r) => r.jobId === "lakehouse.ingest" && r.orch && String(r.orch.instance) === String(orchInst) && r.status === "success")
        .sort((a, b) => String(a.startedAt).localeCompare(String(b.startedAt)))[0];
      const d = ing && effectiveInputs(ing.inputs).find((x) => x.node === inp.node && x.version != null);
      if (!d) throw new Error(`输入 ${inp.key}=pinned：实例 #${orchInst} 的入湖节点没有用过 ${inp.node}（先跑入湖节点）`);
      chosen = pickAsset(d.version);
      if (!chosen) throw new Error(`输入 ${inp.key}=pinned：${inp.node} v${d.version} 的资产不存在`);
    } else if (requested.startsWith("instance:")) {
      // 编排专用：取「本实例里指定节点名产出」的版本——用于第二轮eval-ext取第一轮train权重
      if (!orchInst) throw new Error(`输入 ${inp.key}=instance:<节点名> 只能在编排实例里使用`);
      const targetNode = requested.split(":", 2)[1];
      if (!targetNode) throw new Error(`输入 ${inp.key}=instance:<节点名> 语法错误，需要指定节点名`);
      
      // 查找目标节点的运行
      const targetRuns = state.runs.filter((r) => 
        r.orch && String(r.orch.instance) === String(orchInst) && 
        r.status === "success" && String(r.orch.task) === String(targetNode)
      );
      
      if (targetRuns.length === 0) {
        throw new Error(`输入 ${inp.key}：实例 #${orchInst} 里还没有节点「${targetNode}」的产出`);
      }
      
      // 取最新的一次运行（按开始时间排序）
      const targetRun = targetRuns.sort((a, b) => 
        String(b.startedAt).localeCompare(String(a.startedAt))
      )[0];
      
      const targetAssets = assets.filter((a) => a.runId === targetRun.runId);
      chosen = targetAssets.length ? pickAsset(targetAssets[0].version || 1) : null;
      if (!chosen) {
        throw new Error(`输入 ${inp.key}：节点「${targetNode}」的产出没有对应资产（资产可能被清理）`);
      }
    } else if (requested === "instance") {
      // 编排专用：取「本实例里上游节点产出」的版本——实例内版本链闭合，不会被期间的手动运行插队
      if (!orchInst) throw new Error(`输入 ${inp.key}=instance 只能在编排实例里使用`);
      const mineRuns = new Set(state.runs.filter((r) => r.orch && String(r.orch.instance) === String(orchInst) && r.status === "success").map((r) => r.runId));
      const own = assets.filter((a) => mineRuns.has(a.runId)).sort((a, b) => (b.version || 1) - (a.version || 1));
      chosen = own.length ? pickAsset(own[0].version || 1) : null;
      if (!chosen) {
        if (inp.optional) {
          out.env[`IN_${inp.key.toUpperCase()}`] = "";
          out.list.push({ key: inp.key, label: inp.label || inp.key, node: inp.node, role: inp.role || null, optional: true, version: null, assetId: null, requested: "instance", source: "unused", path: "" });
          continue;
        }
        throw new Error(`输入 ${inp.key}：实例 #${orchInst} 里还没有 ${inp.node} 的产出（上游节点没跑或失败）`);
      }
    } else if (requested === "latest") {
      chosen = pickAsset(versions[0] || 0);
    } else {
      const v = Number(String(requested).replace(/^v/i, ""));
      if (!Number.isInteger(v) || !versions.includes(v)) {
        throw new Error(`输入 ${inp.key} 的版本 ${requested} 不存在（可用：latest、v${versions.join("、v") || "—"}）`);
      }
      chosen = pickAsset(v);
    }
    let resolved = null;
    let source = "snapshot";
    if (chosen) {
      const abs = path.join(ROOT, chosen.path);
      if (fs.existsSync(abs)) {
        resolved = abs;
      } else if (requested !== "latest") {
        throw new Error(`输入 ${inp.key} 的 v${chosen.version} 快照目录不存在（可能已被清理），请用 latest 或先重建上游`);
      }
    }
    if (!resolved && requested === "latest") {
      // 最新版本的目录被清理时，退到仍存在的最近版本
      for (const v of versions) {
        const cand = pickAsset(v); // B4：与显式版本同一套挑选规则（inp.asset 名称优先）
        if (cand && fs.existsSync(path.join(ROOT, cand.path))) {
          resolved = path.join(ROOT, cand.path);
          chosen = cand;
          break;
        }
      }
    }
    if (!resolved && inp.fallback) {
      const fb = path.join(artifactsDir, String(inp.fallback).replace(/^\/+/, ""));
      if (fs.existsSync(fb)) {
        resolved = fb;
        source = "live-artifacts";
      }
    }
    if (!resolved && !inp.optional) {
      throw new Error(`输入 ${inp.key}（节点 ${inp.node}）没有可用快照，也没有实时产物 ${inp.fallback || ""}`);
    }
    if (!resolved && inp.optional) {
      // 可选输入（含 defaultLatest）没有任何可用版本：按「未使用」记录，不注入路径
      out.env[`IN_${inp.key.toUpperCase()}`] = "";
      out.list.push({ key: inp.key, label: inp.label || inp.key, node: inp.node, role: inp.role || null, optional: true, version: null, assetId: null, requested, source: "unused", path: "" });
      continue;
    }
    const envKey = `IN_${inp.key.toUpperCase()}`;
    let finalPath = resolved || "";
    // weights 类输入：把目录解析成具体权重文件（供 --weights 直接用）
    if (inp.file && finalPath) {
      const fp = path.join(finalPath, ...String(inp.file).split("/").filter(Boolean));
      finalPath = fs.existsSync(fp) ? fp : "";
      if (!finalPath) source = "missing";
    }
    out.env[envKey] = finalPath;
    out.list.push({
      key: inp.key,
      label: inp.label || inp.key,
      node: inp.node,
      role: inp.role || null,
      optional: Boolean(inp.optional),
      explicit,
      version: chosen ? chosen.version : null,
      assetId: chosen ? chosen.id : null,
      asset: chosen ? chosen.name : null,
      requested,
      source,
      path: finalPath ? path.relative(ROOT, finalPath) : "",
      runId: chosen ? chosen.runId : null,
      supersedes: inp.supersedes || null,
      upstream: upstreamOf(chosen ? chosen.runId : null, 2),
    });
  }
  // 同角色互斥：同一角色（如 dataset）一次运行只能有一个可选输入生效
  const byRole = {};
  for (const i of out.list) {
    if (!i.role) continue;
    (byRole[i.role] = byRole[i.role] || []).push(i);
  }
  for (const [role, arr] of Object.entries(byRole)) {
    let active = arr.filter((i) => i.optional && i.source !== "unused" && i.path);
    if (active.length > 1 && active.some((i) => i.explicit)) {
      // 显式选择的可选输入优先；只是「默认取最新」的同角色输入自动让位为未使用
      for (const i of active.filter((x) => !x.explicit)) {
        i.source = "unused";
        i.path = "";
        i.version = null;
        i.yielded = true;
        out.env[`IN_${i.key.toUpperCase()}`] = "";
      }
      active = active.filter((i) => i.explicit);
    }
    if (active.length > 1) {
      throw new Error(`输入冲突：${active.map((i) => `${i.key}=v${i.version}`).join("、")} 同属「${role}」角色，一次运行只能选一个`);
    }
  }
  // 取代：生效的可选输入取代同角色的必选输入（或显式 supersedes 指定的输入），
  // 并把被取代输入改写为它的上游真实版本，保证「报告写的输入 = 实际用的数据」
  for (const sup of out.list) {
    if (sup.source === "unused" || !sup.path) continue;
    let target = null;
    if (sup.supersedes) target = out.list.find((x) => x.key === sup.supersedes);
    else if (sup.optional && sup.role) target = out.list.find((x) => x !== sup && x.role === sup.role && !x.optional);
    if (!target) continue;
    const upRun = runById(sup.runId);
    const upInputs = (upRun && upRun.inputs) || [];
    const upIn =
      upInputs.find((x) => x.role && x.role === (sup.role || target.role) && x.source !== "unused") ||
      upInputs.find((x) => x.key === target.key && x.source !== "unused") ||
      ((sup.role || target.role) === "dataset" ? upInputs.find((x) => ["dataset", "base"].includes(x.key) && x.source !== "unused") : null);
    const upVer = upIn ? upIn.version : null;
    if (target.requested !== "latest" && upVer && target.version !== upVer) {
      throw new Error(
        `输入冲突：${sup.key}=v${sup.version} 来自 ${target.key}=v${upVer}，与显式选择的 ${target.key}=v${target.version} 不一致。请改选 ${target.key}=v${upVer}（或 latest），或不使用 ${sup.key}`
      );
    }
    target.version = upVer;
    target.source = "via";
    target.via = `${sup.key}=v${sup.version}`;
    target.path = sup.path;
    target.assetId = upIn ? upIn.assetId : target.assetId;
    target.runId = upIn ? upIn.runId || null : null;
    target.upstream = [];
  }
  return out;
}


// ── 编排视图：把 DS 工作流（节点 + 依赖）与实例状态映射回控制台作业卡片 ─────────────
// GET  /api/projects/:id/orchestration?instance=<id>  只读：工作流定义、最近实例、所选实例的节点状态与对应运行
// POST /api/projects/:id/orchestration/run           通过 DS 启动整条工作流（前置条件 / 门禁仍由控制台在每个节点强制）
const DS_PROJECT_NAME = process.env.DS_PROJECT || "self-data-close";
const ORCH_CACHE = new Map(); // `${instanceId}:${taskInstanceId}` -> runId（日志里的 run id 不会再变）
async function dsJson(pathname, opts) {
  const { resp, text } = await dsFetch(pathname, Object.assign({ timeout: 12000 }, opts || {}));
  let j = null;
  try {
    j = JSON.parse(text);
  } catch {
    throw new Error(`DS 返回非 JSON（HTTP ${resp.status}）`);
  }
  if (j.code !== 0) throw new Error(`DS ${pathname}：${j.msg || j.code}`);
  return j.data;
}
function parseOrchScript(raw) {
  const s = String(raw || "");
  const m = s.match(/-d '(\{[^']*\})' "\$API\/api\/jobs\/([\w.\-]+)\/run"/);
  if (!m) return null;
  let body = {};
  try {
    body = JSON.parse(m[1]);
  } catch {
    body = {};
  }
  return { jobId: m[2], projectId: body.projectId || "default", inputs: body.inputs || {} };
}
async function orchestrationOf(projectId, instanceId, workflowCode) {
  const projs = await dsJson(`/projects?pageSize=100&pageNo=1&searchVal=${encodeURIComponent(DS_PROJECT_NAME)}`);
  const proj = ((projs && projs.totalList) || []).find((x) => x.name === DS_PROJECT_NAME);
  if (!proj) return { reachable: true, workflows: [], note: `调度器里还没有项目「${DS_PROJECT_NAME}」：先运行「同步主线到 DolphinScheduler」` };
  const pc = proj.code;
  const defs = ((await dsJson(`/projects/${pc}/process-definition?pageSize=50&pageNo=1`)) || {}).totalList || [];
  const workflows = [];
  for (const d of defs) {
    const full = await dsJson(`/projects/${pc}/process-definition/${d.code}`);
    const tasks = (full.taskDefinitionList || []).map((t) => {
      const params = typeof t.taskParams === "string" ? JSON.parse(t.taskParams || "{}") : t.taskParams || {};
      const meta = parseOrchScript(params.rawScript);
      return { code: String(t.code), name: t.name, jobId: meta && meta.jobId, projectId: meta && meta.projectId, inputs: (meta && meta.inputs) || {} };
    });
    // 只展示「节点都调用本项目作业」的工作流；探测/非控制台工作流不进视图
    if (!tasks.length || tasks.some((t) => !t.jobId || t.projectId !== projectId)) continue;
    const edges = (full.processTaskRelationList || [])
      .filter((r) => String(r.preTaskCode) !== "0")
      .map((r) => ({ from: String(r.preTaskCode), to: String(r.postTaskCode) }));
    // 列（层级）= 到起点的最长路径，按依赖自左向右排
    const pre = {};
    for (const t of tasks) pre[t.code] = [];
    for (const e of edges) (pre[e.to] = pre[e.to] || []).push(e.from);
    const level = {};
    const lv = (c, seen = new Set()) => {
      if (level[c] != null) return level[c];
      if (seen.has(c)) return 0;
      seen.add(c);
      level[c] = (pre[c] || []).length ? Math.max(...pre[c].map((x) => lv(x, seen))) + 1 : 0;
      return level[c];
    };
    tasks.forEach((t) => (t.level = lv(t.code)));
    workflows.push({ code: String(d.code), name: d.name, description: d.description || "", release: d.releaseState, tasks, edges });
  }
  const wfCodes = new Set(workflows.map((w) => w.code));
  const instList = (((await dsJson(`/projects/${pc}/process-instances?pageSize=20&pageNo=1`)) || {}).totalList || [])
    .filter((x) => wfCodes.has(String(x.processDefinitionCode)))
    .map((x) => ({ id: x.id, name: x.name, workflow: String(x.processDefinitionCode), state: x.state, startTime: x.startTime, endTime: x.endTime }));
  // 当前工作流：显式选择 > 最近一次实例所属的工作流 > 节点最多的工作流
  const byNodes = workflows.slice().sort((a, b) => b.tasks.length - a.tasks.length)[0];
  const instWf = instanceId && instanceId !== "none" ? (instList.find((x) => String(x.id) === String(instanceId)) || {}).workflow : null;
  const reportsNow = pipelineReports(projectId);
  const reportedWf = workflows.find((w) => reportsNow.some((r) => r.workflow === w.name || String(r.workflowCode) === w.code));
  const curWf = workflows.find((w) => w.code === String(workflowCode || "")) || workflows.find((w) => w.code === instWf) || workflows.find((w) => instList[0] && w.code === instList[0].workflow) || reportedWf || byNodes;
  const mine = curWf ? instList.filter((x) => x.workflow === curWf.code) : [];
  // 默认实例：正在运行的 > 最近一次完整跑完的 > 最近一个（被中断 / 失败的实例只在显式选择时展示）
  const pick = instanceId === "none" ? null : instanceId ? mine.find((x) => String(x.id) === String(instanceId))
    : mine.find((x) => /RUNNING|SUBMITTED|READY|DISPATCH|DELAY|SERIAL_WAIT/.test(String(x.state))) || mine.find((x) => x.state === "SUCCESS") || mine[0];
  let nodes = null;
  if (pick) {
    const tis = (((await dsJson(`/projects/${pc}/task-instances?processInstanceId=${pick.id}&pageNo=1&pageSize=50`)) || {}).totalList || []);
    // 同一节点可能因容错重跑出现多条：取最新一条
    const latest = {};
    for (const t of tis) {
      const k = String(t.taskCode);
      if (!latest[k] || String(t.startTime) > String(latest[k].startTime)) latest[k] = t;
    }
    nodes = {};
    for (const [code, t] of Object.entries(latest)) {
      const key = `${pick.id}:${t.id}`;
      let runId = ORCH_CACHE.get(key) || null;
      if (!runId) {
        // 新版节点脚本把实例号 / 节点编码随作业请求带过来：直接按标记找（同一节点重跑取最新）
        const tagged = state.runs.filter((r) => r.orch && String(r.orch.instance) === String(pick.id) && String(r.orch.task) === code);
        if (tagged.length) runId = tagged[tagged.length - 1].runId;
      }
      if (!runId && t.state !== "SUBMITTED_SUCCESS") {
        try {
          const lg = await dsJson(`/log/detail?taskInstanceId=${t.id}&skipLineNum=0&limit=200`);
          const msg = String((lg && (lg.message || lg)) || "");
          const m = msg.match(/run ([\w\-]+) 已启动/);
          if (m) {
            runId = m[1];
            ORCH_CACHE.set(key, runId);
          }
        } catch {
          /* 日志暂不可读：下次刷新再取 */
        }
      }
      const run = runId ? runById(runId) : null;
      const brief = run ? conclusionBrief(run) : null;
      nodes[code] = {
        state: t.state,
        startTime: t.startTime,
        endTime: t.endTime,
        retries: tis.filter((x) => String(x.taskCode) === code).length - 1,
        runId,
        runStatus: run ? run.status : null,
        // 卡片按实例显示用：本实例这次运行的事实（不是该作业全局最近一次）
        run: run ? { runId: run.runId, status: run.status, startedAt: run.startedAt, endedAt: run.endedAt, exitCode: run.exitCode, gateFailed: Boolean(run.gateFailed), note: run.note || null } : null,
        verdict: brief ? brief.verdict : null,
        trust: brief ? brief.trust : null,
        headline: brief && brief.headline ? brief.headline.zh : null,
      };
    }
  }
  const reports = pipelineReports(projectId);
  for (const x of instList) {
    const rp = reports.find((r) => String(r.instance) === String(x.id));
    if (rp) x.report = { version: rp.version, verdict: rp.verdict };
  }
  const report = pick ? reports.find((r) => String(r.instance) === String(pick.id)) || null : null;
  return { reachable: true, dsProjectCode: String(pc), ui: DS_UI, workflows, workflow: curWf ? curWf.code : null, instances: instList, instance: pick || null, nodes, report, reportRunning: pick ? pipelineReportRunning(projectId, pick.id) : null };
}

// 启动 DS 工作流的唯一入口：按钮和旧版 /run 都走同一套上线、互斥与启动参数校验。
async function startDsWorkflow(projectId, workflowCode) {
  const o = await orchestrationOf(projectId);
  const wf = (o.workflows || []).find((w) => w.code === String(workflowCode || "")) || (o.workflows || [])[0];
  if (!wf) throw Object.assign(new Error(o.note || "本项目在调度器里没有可运行的工作流"), { status: 400 });
  if (wf.release !== "ONLINE") throw Object.assign(new Error(`工作流「${wf.name}」未上线（${wf.release}）`), { status: 400 });
  const busy = (o.instances || []).find((x) => x.workflow === wf.code && /RUNNING|SUBMITTED|READY|SERIAL_WAIT|DELAY/.test(String(x.state)));
  if (busy) throw Object.assign(new Error(`工作流「${wf.name}」已有实例 #${busy.id} 在运行（${busy.state}），等它结束再启动`), { status: 409 });
  const form = new URLSearchParams({
    processDefinitionCode: wf.code, scheduleTime: "", failureStrategy: "END", warningType: "NONE", warningGroupId: "0",
    execType: "START_PROCESS", taskDependType: "TASK_POST", runMode: "RUN_MODE_SERIAL", processInstancePriority: "MEDIUM",
    workerGroup: "default", dryRun: "0", testFlag: "0",
  }).toString();
  const data = await dsJson(`/projects/${o.dsProjectCode}/executors/start-process-instance`, {
    method: "POST", body: form, headers: { "Content-Type": "application/x-www-form-urlencoded" },
  });
  return { workflow: wf, dsProjectCode: o.dsProjectCode, data };
}

// 首次使用项目时，先由控制台作业把项目绑定的链路同步成 DS 工作流。
// 返回同步运行号而不是阻塞 HTTP 请求，前端在同步完成后再次调用 launch 即可启动。
function startOrchestrationSync(projectId) {
  const job = JOB_MAP.get("orchestrate.ds-sync");
  if (!job) throw Object.assign(new Error("同步主线作业不存在"), { status: 500 });
  const running = state.runs.find((r) => r.jobId === job.id && r.status === "running" && (r.projectId || "default") === projectId);
  if (running) return running;
  if (isBusy(job, projectId)) throw Object.assign(new Error("同步主线正在运行，等它结束再试"), { status: 409 });
  const pipeline = (getProject(projectId) || {}).pipeline || "mainline";
  const run = startJob(job, { projectId, PIPELINE: pipeline }, { pipeline }, [], [`一键启动：先同步 ${pipeline} 工作流`], []);
  saveState();
  return run;
}

// ── 流水线总报告：一次工作流实例 = 一份带版本的报告（资产 pipeline.report/vN）──────────────
const PIPE_JOB = "pipeline.report";
const PIPE_CACHE = new Map(); // assetId -> 报告摘要（报告版本不可变）
const ORCH_TERMINAL = /^(SUCCESS|FAILURE|STOP|KILL|PAUSE|NEED_FAULT_TOLERANCE)$/;
const PIPE_LIB = require("./lib/pipeline.js");
function pipelineReports(projectId) {
  const list = [];
  for (const a of readAssets(projectId).filter((x) => x.node === PIPE_JOB && x.name === "report")) {
    let s = PIPE_CACHE.get(a.id);
    if (!s) {
      let r = null;
      try {
        r = JSON.parse(fs.readFileSync(path.join(ROOT, a.path, "report.json"), "utf8"));
      } catch {
        r = null;
      }
      if (!r) continue;
      s = PIPE_LIB.summarize(a, r);
      PIPE_CACHE.set(a.id, s);
      // 只对新近生成的报告告警（启动时读到的历史报告不补发）
      if (Date.now() - Date.parse(a.createdAt || 0) < 30 * 60 * 1000) alertFromReport(projectId, s);
    }
    list.push(Object.assign({}, s));
  }
  return PIPE_LIB.orderWithSupersede(list);
}
function pipelineReportRunning(projectId, instanceId) {
  const r = state.runs.find((x) => x.jobId === PIPE_JOB && x.status === "running" && (x.projectId || "default") === projectId && x.orch && String(x.orch.instance) === String(instanceId));
  return r ? r.runId : null;
}
async function buildPipelineManifest(projectId, instanceId) {
  const o = await orchestrationOf(projectId, String(instanceId));
  if (!o.instance || String(o.instance.id) !== String(instanceId)) throw new Error(`调度器里找不到本项目工作流的实例 #${instanceId}（只看最近 20 个实例）`);
  const wf = o.workflows.find((w) => w.code === o.workflow);
  const assets = readAssets(projectId);
  const tasks = [];
  for (const t of wf.tasks.slice().sort((a, b) => a.level - b.level)) {
    if (t.jobId === PIPE_JOB) continue; // 报告节点自身不进清单
    const n = (o.nodes || {})[t.code] || null;
    const run = n && n.runId ? runById(n.runId) : null;
    let c = null;
    if (run && run.status !== "running") {
      try {
        c = ensureConclusion(run, { llm: false });
      } catch {
        c = run.conclusion || null;
      }
    }
    tasks.push({
      name: t.name, code: t.code, jobId: t.jobId, level: t.level,
      state: n ? n.state : null, startTime: n ? n.startTime : null, endTime: n ? n.endTime : null, retries: n ? n.retries : 0,
      runId: run ? run.runId : null, runStatus: run ? run.status : null,
      runStartedAt: run ? run.startedAt : null, runEndedAt: run ? run.endedAt : null, orchInstance: run && run.orch ? run.orch.instance : null,
      verdict: c ? c.verdict : null, headline: c && c.headline ? c.headline.zh : null, metrics: c ? c.metrics || [] : [],
      // 节点报告的完整事实层（图表定义、解读、注意事项）：总报告直接复用，并随报告版本冻结
      jobTitle: c ? c.jobTitle : (JOB_MAP.get(t.jobId) || {}).title, charts: c ? c.charts || [] : [],
      critical: Boolean((JOB_MAP.get(t.jobId) || {}).critical),
      params: run ? run.params || {} : {},
      interpretation: c && c.interpretation ? c.interpretation.zh || "" : "", caveats: c ? (c.caveats || []).map((x) => (x && x.zh) || x) : [],
      trustLevel: c && c.trust ? c.trust.level : null, trust: c && c.trust ? { level: c.trust.level, checks: c.trust.checks || [] } : null,
      grade: c && c.trust && c.trust.grade ? c.trust.grade : null,
      codeVersion: run ? run.code || null : null,
      inputs: run ? effectiveInputs(run.inputs).map((i) => ({ key: i.key, node: i.node, role: i.role || null, version: i.version, runId: i.runId || null, producedBy: (runById(i.runId) || {}).jobId || null })) : [],
      assets: run ? assets.filter((a) => a.runId === run.runId).map((a) => ({ node: a.node, version: a.version, name: a.name, path: a.path })) : [],
    });
  }
  const others = tasks.filter((t) => t.state);
  const terminal = ORCH_TERMINAL.test(String(o.instance.state)) || (tasks.length > 0 && tasks.every((t) => t.state && ORCH_TERMINAL.test(String(t.state)))) ||
    // 实例还在跑（报告节点本身在执行）：其余节点都已结束即视为终态
    (others.length > 0 && others.every((t) => !/RUNNING|SUBMITTED|DISPATCH|DELAY|READY|SERIAL_WAIT/.test(String(t.state))));
  const prev = pipelineReports(projectId).find((r) => !r.supersededBy && (r.workflow === wf.name || r.workflowCode === wf.code) && String(r.instance) !== String(instanceId) && Number(r.instance) < Number(instanceId));
  let previous = null;
  if (prev) {
    try {
      const pr = JSON.parse(fs.readFileSync(path.join(ROOT, (assets.find((a) => a.id === prev.assetId) || {}).path || "", "report.json"), "utf8"));
      previous = { instance: prev.instance, run: prev.runId, generatedAt: pr.generatedAt, key: pr.key, warnings: (pr.warnings || []).map((w) => ({ label: w.label })), version: prev.version };
    } catch {
      previous = null;
    }
  }
  const history = pipelineReports(projectId)
    .filter((r) => !r.supersededBy && (r.workflow === wf.name || r.workflowCode === wf.code) && String(r.instance) !== String(instanceId))
    .map((r) => ({ instance: r.instance, version: r.version, verdict: r.verdict, delta: r.delta, ci: r.ci, gatePassed: r.gatePassed, replica: r.replica, startTime: r.startTime,
                   counts: r.counts, target: r.target || null }))
    .sort((a, b) => Number(a.instance) - Number(b.instance));
  // 实例里手动单独执行的 dbt 用例（不算流水线节点，只在报告里单列）
  const caseRuns = state.runs
    .filter((r) => r.jobId === "quality.dbt-case" && r.orch && String(r.orch.instance) === String(instanceId) && r.status !== "running")
    .map((r) => {
      const rep = dbtReportOf(r) || {};
      const c = (rep.cases || [])[0] || {};
      return { runId: r.runId, case: rep.select, status: c.status || (rep.passed ? "pass" : "error"), failures: c.failures, version: c.version,
        scope: rep.scope && rep.scope.mode === "version" ? `${rep.scope.node} v${rep.scope.version}` : "全量", at: r.startedAt, dryRun: Boolean(r.dryRunCase) };
    });
  return { projectId, root: ROOT, workflow: { code: wf.code, name: wf.name }, instance: o.instance, terminal, tasks, previous, history, caseRuns, builtAt: new Date().toISOString() };
}

function latestGrokChain(projectId) {
  const mine = (jobId) => state.runs.filter((r) => r.jobId === jobId && r.status === "success" && (r.projectId || "default") === projectId)
    .slice().sort((a, b) => String(b.startedAt || "").localeCompare(String(a.startedAt || "")));
  const uses = (run, runId) => effectiveInputs(run.inputs).some((i) => i.runId === runId);
  for (const gen of mine("grok.gen-algo")) {
    const train = mine("grok.train").find((r) => uses(r, gen.runId));
    if (!train) continue;
    const curve = mine("grok.curve").find((r) => uses(r, train.runId));
    const sweep = mine("grok.sweep").find((r) => uses(r, gen.runId));
    if (curve && sweep) return { gen, train, curve, sweep };
  }
  return null;
}

function manifestTaskFromRun(name, level, run) {
  let c = null;
  if (run && run.status !== "running") {
    try { c = ensureConclusion(run, { llm: false }); } catch { c = run.conclusion || null; }
  }
  const assets = run ? readAssets(run.projectId || "default").filter((a) => a.runId === run.runId).map((a) => ({ node: a.node, version: a.version, name: a.name, path: a.path })) : [];
  return {
    name, code: name, jobId: run ? run.jobId : "", level,
    state: run && run.status === "success" ? "SUCCESS" : run ? "FAILURE" : null,
    startTime: run ? run.startedAt : null, endTime: run ? run.endedAt : null, retries: 0,
    runId: run ? run.runId : null, runStatus: run ? run.status : null,
    runStartedAt: run ? run.startedAt : null, runEndedAt: run ? run.endedAt : null,
    orchInstance: run && run.orch ? run.orch.instance : null,
    verdict: c ? c.verdict : null, headline: c && c.headline ? c.headline.zh : null, metrics: c ? c.metrics || [] : [],
    jobTitle: c ? c.jobTitle : (run ? (JOB_MAP.get(run.jobId) || {}).title : ""),
    charts: c ? c.charts || [] : [],
    critical: Boolean(run && (JOB_MAP.get(run.jobId) || {}).critical),
    params: run ? run.params || {} : {},
    interpretation: c && c.interpretation ? c.interpretation.zh || "" : "",
    caveats: c ? (c.caveats || []).map((x) => (x && x.zh) || x) : [],
    trustLevel: c && c.trust ? c.trust.level : null,
    trust: c && c.trust ? { level: c.trust.level, checks: c.trust.checks || [] } : null,
    grade: c && c.trust && c.trust.grade ? c.trust.grade : null,
    codeVersion: run ? run.code || null : null,
    inputs: run ? effectiveInputs(run.inputs).map((i) => ({ key: i.key, node: i.node, role: i.role || null, version: i.version, runId: i.runId || null, producedBy: (runById(i.runId) || {}).jobId || null })) : [],
    assets,
  };
}

async function buildGrokChainManifest(projectId) {
  const chain = latestGrokChain(projectId);
  if (!chain) throw new Error("还没有一套串得起来的 Grokking 闭环（生成 → 训练 → 曲线 → 扫描，且后面三步钉的是同一次生成）");
  let wf = { code: "grok-local", name: `sdc-grok-${projectId}` };
  try {
    const o = await orchestrationOf(projectId, "none");
    const hit = (o.workflows || []).find((w) => w.name === wf.name);
    if (hit) wf = { code: hit.code, name: hit.name };
  } catch {
    /* 调度器不可达时仍按工作流名归到这条 Grokking 流水线 */
  }
  const tasks = [["grok-gen", chain.gen], ["grok-train", chain.train], ["grok-curve", chain.curve], ["grok-sweep", chain.sweep]]
    .map(([name, run], i) => manifestTaskFromRun(name, i, run));
  return {
    projectId, root: ROOT, workflow: wf, terminal: true, tasks, previous: null, history: [], caseRuns: [], builtAt: new Date().toISOString(),
    instance: {
      id: "g" + chain.gen.runId.slice(0, 8), state: "SUCCESS", startTime: chain.gen.startedAt, endTime: chain.sweep.endedAt,
      note: "这四步是在站点上分别运行的，不是调度器实例。总报告按输入版本把它们串成一次闭环。",
    },
  };
}

// 算术涌现同构：语料 → 训练 → 曲线。同一次语料派生的训练、曲线才算一套闭环。
function latestArithChain(projectId) {
  const mine = (jobId) => state.runs.filter((r) => r.jobId === jobId && r.status === "success" && (r.projectId || "default") === projectId)
    .slice().sort((a, b) => String(b.startedAt || "").localeCompare(String(a.startedAt || "")));
  const uses = (run, runId) => effectiveInputs(run.inputs).some((i) => i.runId === runId);
  for (const gen of mine("arith.gen")) {
    const train = mine("arith.train").find((r) => uses(r, gen.runId));
    if (!train) continue;
    const curve = mine("arith.curve").find((r) => uses(r, train.runId));
    if (curve) return { gen, train, curve };
  }
  return null;
}
async function buildArithChainManifest(projectId) {
  const chain = latestArithChain(projectId);
  if (!chain) throw new Error("还没有一套串得起来的算术涌现闭环（语料 → 训练 → 曲线，且后两步钉的是同一次语料）");
  let wf = { code: "arith-local", name: `sdc-arith-${projectId}` };
  try {
    const o = await orchestrationOf(projectId, "none");
    const hit = (o.workflows || []).find((w) => w.name === wf.name);
    if (hit) wf = { code: hit.code, name: hit.name };
  } catch {
    /* 调度器不可达时仍按工作流名归到这条算术涌现流水线 */
  }
  const tasks = [["arith-gen", chain.gen], ["arith-train", chain.train], ["arith-curve", chain.curve]]
    .map(([name, run], i) => manifestTaskFromRun(name, i, run));
  return {
    projectId, root: ROOT, workflow: wf, terminal: true, tasks, previous: null, history: [], caseRuns: [], builtAt: new Date().toISOString(),
    instance: {
      id: "a" + chain.gen.runId.slice(0, 8), state: "SUCCESS", startTime: chain.gen.startedAt, endTime: chain.curve.endedAt,
      note: "这三步是在站点上分别运行的，不是调度器实例。总报告按输入版本把它们串成一次闭环。",
    },
  };
}
// 小说长程状态追踪（项目C）：n6 之后的步骤用「run 名」串起来，不是输入版本——
// B2 的 cpt_run 必须指向某次 CPT，B3 的 sft_run 必须指向 B2，对比报告必须引用同一套 B1/B2/B3。
// 卡片没有声明 inputs（产物按 ${ARTIFACTS}/novel/<step> 落盘），所以这里按 params 判定血缘。
function latestNovelChain(projectId) {
  const mine = (jobId) => state.runs.filter((r) => r.jobId === jobId && r.status === "success" && (r.projectId || "default") === projectId)
    .slice().sort((a, b) => String(b.startedAt || "").localeCompare(String(a.startedAt || "")));
  const P = (r, k, d) => String((r && r.params && r.params[k]) || d);
  const sftB2 = mine("novel.sft").filter((r) => P(r, "init", "base") === "cpt");
  for (const cpt of mine("novel.cpt-train")) {
    const b2 = sftB2.find((r) => P(r, "cpt_run", "") === P(cpt, "run_name", "r1"));
    if (!b2) continue;
    const b3 = mine("novel.dpo").find((r) => P(r, "sft_run", "b2") === P(b2, "run_name", "b2"));
    if (!b3) continue;
    const cmp = mine("novel.compare").find((r) => P(r, "b2_run", "b2") === P(b2, "run_name", "b2") && P(r, "b3_run", "b3") === P(b3, "run_name", "b3"));
    if (!cmp) continue;
    const b1 = mine("novel.sft").find((r) => P(r, "init", "base") === "base" && P(r, "run_name", "b1") === P(cmp, "b1_run", "b1"));
    return {
      mix: mine("novel.cpt-mix")[0] || null, build: mine("novel.sft-build")[0] || null, gate: mine("novel.gate")[0] || null,
      b1: b1 || null, cpt, b2, b3, cmp,
    };
  }
  return null;
}
async function buildNovelChainManifest(projectId) {
  const chain = latestNovelChain(projectId);
  if (!chain) throw new Error("还没有一套串得起来的小说闭环（CPT → B2 → B3 → 对比，且 B2 的 cpt_run、B3 的 sft_run、对比的 b2_run/b3_run 指的都是同一次运行）");
  let wf = { code: "novel-local", name: `sdc-novel-${projectId}` };
  try {
    const o = await orchestrationOf(projectId, "none");
    const hit = (o.workflows || []).find((w) => w.name === wf.name);
    if (hit) wf = { code: hit.code, name: hit.name };
  } catch {
    /* 调度器不可达时仍按工作流名归到这条小说流水线 */
  }
  const tasks = [
    ["novel-cpt-mix", chain.mix], ["novel-sft-build", chain.build], ["novel-gate", chain.gate], ["novel-sft-b1", chain.b1],
    ["novel-cpt-train", chain.cpt], ["novel-sft-b2", chain.b2], ["novel-dpo", chain.b3], ["novel-compare", chain.cmp],
  ].map(([name, run], i) => manifestTaskFromRun(name, i, run));
  return {
    projectId, root: ROOT, workflow: wf, terminal: true, tasks, previous: null, history: [], caseRuns: [], builtAt: new Date().toISOString(),
    instance: {
      id: "n" + chain.cpt.runId.slice(0, 8), state: "SUCCESS", startTime: (chain.mix || chain.b1 || chain.cpt).startedAt, endTime: chain.cmp.endedAt,
      note: "这些步骤是在站点上分别运行的，不是调度器实例。总报告按 run 名把它们串成一次闭环；B0 由 novel.sft --b0 单独跑，没跑时对比报告会标「缺 B0」。",
    },
  };
}
// 统一入口：DS 报告节点 / 控制台手动 / 失败兜底 / 站点上的 Grokking、算术涌现、小说闭环都走这里
// instanceId: 调度器实例号；"chain" = 站点上的 Grokking 闭环；"chain-arith" = 算术涌现闭环；"chain-novel" = 小说状态追踪闭环
async function launchPipelineReport(projectId, instanceId, source) {
  const job = JOB_MAP.get(PIPE_JOB);
  if (!job) throw new Error("作业 pipeline.report 不存在");
  const chainKind = String(instanceId) === "chain" ? "grok" : String(instanceId) === "chain-arith" ? "arith" : String(instanceId) === "chain-novel" ? "novel" : null;
  const chain = chainKind !== null;
  if (!chain && !/^\d+$/.test(String(instanceId || ""))) throw new Error("需要工作流实例号");
  if (isBusy(job, projectId)) throw Object.assign(new Error("流水线总报告正在生成，等它结束再试"), { status: 409 });
  const man = chainKind === "arith" ? await buildArithChainManifest(projectId)
    : chainKind === "novel" ? await buildNovelChainManifest(projectId)
      : chain ? await buildGrokChainManifest(projectId) : await buildPipelineManifest(projectId, instanceId);
  const fileKey = chain ? man.instance.id : String(instanceId);
  // 清单写到项目目录下按实例号命名（命令按 ${INSTANCE} 取），每次生成前覆盖为最新
  const dir = path.join(projectDir(projectId), "pipeline_manifests");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `instance-${fileKey}.json`);
  fs.writeFileSync(file + ".tmp", JSON.stringify(man, null, 1));
  fs.renameSync(file + ".tmp", file);
  const resolved = resolveRunInputs(job, projectId, {}, projectArtifacts(projectId));
  const run = startJob(job, { projectId, INSTANCE: String(fileKey), ...resolved.env }, { instance: String(fileKey) }, resolved.list, [`报告对象：${man.workflow.name} 实例 #${fileKey}（${source}）`], []);
  run.orch = Object.assign(run.orch || {}, { instance: String(fileKey), workflow: man.workflow.code, source });
  saveState();
  return run;
}
// ── 告警：流水线实例失败、总报告判失败、门禁未过时记一条；配置 SDC_ALERT_WEBHOOK 时同时 POST（JSON），页面顶部横幅展示未读 ──
const ALERTS_FILE = path.join(DATA, "alerts.json");
let ALERTS = (() => {
  try {
    return JSON.parse(fs.readFileSync(ALERTS_FILE, "utf8"));
  } catch {
    return [];
  }
})();
function raiseAlert(a) {
  const key = a.key || `${a.kind}:${a.instance || a.runId || ""}:${a.version || ""}`;
  if (ALERTS.some((x) => x.key === key)) return;
  const item = Object.assign({ key, at: new Date().toISOString(), read: false }, a);
  ALERTS.push(item);
  ALERTS = ALERTS.slice(-200);
  try {
    fs.writeFileSync(ALERTS_FILE, JSON.stringify(ALERTS, null, 1));
  } catch {
    /* 告警落盘失败不影响主流程 */
  }
  console.log(`[alert] ${item.title}`);
  const hook = process.env.SDC_ALERT_WEBHOOK;
  if (hook) {
    fetch(hook, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: `【self-data-close】${item.title}\n${item.detail || ""}`, alert: item }), signal: AbortSignal.timeout(8000) })
      .catch((e) => console.error(`[alert] webhook 失败：${e.message}`));
  }
}
// 总报告生成后：按报告结果发告警
function alertFromReport(projectId, rep) {
  if (!rep) return;
  if (rep.verdict === "fail") raiseAlert({ kind: "pipeline-fail", level: "err", projectId, instance: rep.instance, version: rep.version, title: `流水线实例 #${rep.instance} 失败`, detail: rep.headline, link: `#/pipeline/${projectId}/${rep.version}` });
  else if (rep.gatePassed === false) raiseAlert({ kind: "gate-fail", level: "warn", projectId, instance: rep.instance, version: rep.version, title: `实例 #${rep.instance} 门禁未通过`, detail: rep.headline, link: `#/pipeline/${projectId}/${rep.version}` });
}
// ── dbt 用例管理（目录由 scripts/_dbt_cases.py 产出，保证与门禁同一套口径）──────────────
const DBT_LIB = require("./lib/dbtcases.js");
const DBT_DIR = path.join(ROOT, "dbt");
const DBT_STATE = path.join(DBT_DIR, "case_state.json");
let DBT_CAT_CACHE = { at: 0, sig: "", data: null };
// 用例编辑开关：在用例管理页上开启，30 分钟自动关闭；只管 dbt 用例（新增 / 停用 / 启用），不放开网页改代码。
// 不依赖 SDC_DEV_MODE：用例改动本身有兜底——内置用例禁止停用、新增 SQL 静态校验 + 强制试跑、
// 改动写进 git 跟踪的文件，未提交前跑出的门禁按「代码未提交」降为探索级。
const DBT_EDIT = { until: 0, by: null };
const dbtEditOn = () => DEV_MODE || Date.now() < DBT_EDIT.until;
const DBT_AUDIT_LOG = path.join(DATA, "dbt_case_audit.log");
function dbtAudit(action, detail) {
  try {
    // 简单轮转：超过 512KB 时只保留最近一半行，避免无限增长
    try {
      const st = fs.statSync(DBT_AUDIT_LOG);
      if (st.size > 512 * 1024) {
        const lines = fs.readFileSync(DBT_AUDIT_LOG, "utf8").split("\n");
        fs.writeFileSync(DBT_AUDIT_LOG, lines.slice(Math.floor(lines.length / 2)).join("\n"));
      }
    } catch {
      /* 首次写入或读不出大小：直接追加 */
    }
    fs.appendFileSync(DBT_AUDIT_LOG, JSON.stringify({ at: new Date().toISOString(), action, ...detail }) + "\n");
  } catch {
    /* 审计落盘失败不阻断 */
  }
}
function dbtLatestManifest() {
  // 最近一次门禁 / 单条运行的 manifest（每次运行独立 target 目录）
  const cands = state.runs.filter((r) => (r.jobId === "quality.dbt" || r.jobId === "quality.dbt-case") && r.status !== "running").slice(-20).reverse();
  for (const r of cands) {
    const f = path.join(RUNS_DIR, r.runId, "dbt", "manifest.json");
    if (fs.existsSync(f)) return f;
  }
  const legacy = path.join(DBT_DIR, "target", "manifest.json");
  return fs.existsSync(legacy) ? legacy : null;
}
function dbtCatalog() {
  const mf = dbtLatestManifest() || "";
  const testsDir = path.join(DBT_DIR, "tests");
  const sig = [mf, (() => { try { return fs.statSync(mf).mtimeMs; } catch { return 0; } })(),
    ...[testsDir, path.join(testsDir, "custom")].map((d) => { try { return fs.readdirSync(d).join(",") + fs.statSync(d).mtimeMs; } catch { return ""; } }),
    (() => { try { return fs.statSync(DBT_STATE).mtimeMs; } catch { return 0; } })(), (() => { try { return fs.statSync(path.join(DBT_DIR, "models", "sources.yml")).mtimeMs; } catch { return 0; } })()].join("|");
  if (DBT_CAT_CACHE.sig === sig && DBT_CAT_CACHE.data) return DBT_CAT_CACHE.data;
  const code = `import json,sys; sys.path.insert(0, ${JSON.stringify(path.join(ROOT, "scripts"))}); import _dbt_cases as c
m=None
p=${JSON.stringify(mf)}
if p:
    try: m=json.load(open(p))
    except Exception: m=None
cs=c.all_cases(m)
print(json.dumps({"cases":cs,"suiteVersion":c.suite_version(cs),"manifest":p}, ensure_ascii=False))`;
  const r = spawnSync(fs.existsSync(VENV_PY) ? VENV_PY : "python3", ["-c", code], { encoding: "utf8", timeout: 20000, maxBuffer: 32 * 1024 * 1024 });
  if (r.status !== 0) throw new Error(`读取用例目录失败：${(r.stderr || "").slice(-300)}`);
  const data = JSON.parse(r.stdout);
  DBT_CAT_CACHE = { at: Date.now(), sig, data };
  return data;
}
function dbtReportOf(r) {
  try {
    const a = readAssets(r.projectId || "default").find((x) => x.runId === r.runId && (x.node === "quality.dbt" || x.node === "quality.dbt-case"));
    if (!a) return null;
    const f = r.jobId === "quality.dbt" ? path.join(ROOT, a.path, "dbt_gate.json") : path.join(ROOT, a.path, "result.json");
    return JSON.parse(fs.readFileSync(fs.existsSync(f) ? f : path.join(ROOT, a.path), "utf8"));
  } catch {
    return null;
  }
}
async function dbtCasesApi(req, res, url, p) {
  const pid = url.searchParams.get("project") || "default";
  try {
    if (req.method === "GET" && p === "/api/dbt/cases") {
      const cat = dbtCatalog();
      const inst = url.searchParams.get("instance");
      let names = {};
      let gateNodes = [];
      if (inst) {
        try {
          const o = await orchestrationOf(pid, inst);
          const wf = (o.workflows || []).find((w) => w.code === o.workflow);
          for (const [code, n] of Object.entries(o.nodes || {})) if (n.runId) names[n.runId] = ((wf && wf.tasks.find((t) => t.code === code)) || {}).name;
          gateNodes = ((wf && wf.tasks) || []).filter((t) => t.jobId === "quality.dbt").sort((a, b) => a.level - b.level).map((t) => {
            const n = (o.nodes || {})[t.code] || {};
            const r = n.runId ? runById(n.runId) : null;
            const rep = r ? dbtReportOf(r) : null;
            return { name: t.name, runId: n.runId || null, state: n.state || null, perCase: Boolean(rep && Array.isArray(rep.cases)), suiteVersion: rep && rep.suiteVersion };
          });
        } catch {
          names = {};
        }
      }
      const runs = state.runs
        .filter((r) => (r.jobId === "quality.dbt" || r.jobId === "quality.dbt-case") && (r.projectId || "default") === pid && r.status !== "running")
        .filter((r) => (inst ? r.orch && String(r.orch.instance) === String(inst) : true))
        .slice(inst ? 0 : -6)
        .map((r) => ({ runId: r.runId, jobId: r.jobId, startedAt: r.startedAt, nodeName: names[r.runId] || (r.jobId === "quality.dbt-case" ? null : "门禁"), report: dbtReportOf(r) }));
      const byCase = DBT_LIB.casesByInstance(runs);
      const cases = cat.cases.map((c) => ({ id: c.id, kind: c.kind, origin: c.origin, targets: c.targets, scoped: c.scoped, doc: c.doc, version: c.version, enabled: c.enabled,
        disabled: c.disabled, test: c.test || null, runs: byCase[c.id] || [], stale: (byCase[c.id] || []).some((x) => x.version && x.version !== c.version) }));
      return sendJson(res, 200, { ok: true, instance: inst || null, suiteVersion: cat.suiteVersion, cases, devMode: dbtEditOn(), editUntil: DEV_MODE ? null : DBT_EDIT.until ? new Date(DBT_EDIT.until).toISOString() : null, alwaysEdit: DEV_MODE, gateNodes, template: DBT_LIB.TEMPLATE,
        runningCase: (state.runs.find((r) => r.jobId === "quality.dbt-case" && r.status === "running" && (r.projectId || "default") === pid) || {}).runId || null });
    }
    if (req.method === "POST" && p === "/api/dbt/cases/edit-mode") {
      const body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
      if (body.on) {
        DBT_EDIT.until = Date.now() + 30 * 60 * 1000;
        DBT_EDIT.by = process.env.USER || "console";
      } else DBT_EDIT.until = 0;
      dbtAudit(body.on ? "edit-on" : "edit-off", { by: DBT_EDIT.by });
      return sendJson(res, 200, { ok: true, editable: dbtEditOn(), until: DBT_EDIT.until ? new Date(DBT_EDIT.until).toISOString() : null });
    }
    const one = p.match(/^\/api\/dbt\/cases\/([\w.]+)(\/toggle)?$/);
    if (req.method === "GET" && one && !one[2]) {
      const c = dbtCatalog().cases.find((x) => x.id === one[1]);
      if (!c) return sendError(res, 404, "用例不存在");
      return sendJson(res, 200, { ok: true, case: c });
    }
    if (req.method === "POST" && one && one[2]) {
      const body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
      // 编辑窗口校验放在读 body 之后：请求跨越窗口过期时刻时不再写入
      if (!dbtEditOn()) return sendError(res, 403, "先在用例管理页点「开启编辑」（30 分钟后自动关闭）");
      const c = dbtCatalog().cases.find((x) => x.id === one[1]);
      const ok = DBT_LIB.canToggle(c, Boolean(body.enable), body.reason);
      if (!ok.ok) return sendError(res, 400, ok.error);
      const st = (() => { try { return JSON.parse(fs.readFileSync(DBT_STATE, "utf8")); } catch { return { disabled: {} }; } })();
      st.disabled = st.disabled || {};
      if (body.enable) delete st.disabled[c.id];
      else st.disabled[c.id] = { reason: String(body.reason).trim().slice(0, 300), by: process.env.USER || "console", at: new Date().toISOString() };
      // 唯一临时文件名：并发 toggle 时各写各的 tmp，避免同名 tmp 互相覆盖后 rename 错内容
      const stTmp = `${DBT_STATE}.${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.tmp`;
      fs.writeFileSync(stTmp, JSON.stringify(st, null, 2) + "\n");
      fs.renameSync(stTmp, DBT_STATE);
      dbtAudit(body.enable ? "enable" : "disable", { case: c.id, reason: body.reason || null });
      DBT_CAT_CACHE.sig = "";
      bumpTrustGen();
      return sendJson(res, 200, { ok: true, enabled: Boolean(body.enable), note: "dbt/case_state.json 已更新：提交 git 后，下一次门禁按新清单执行" });
    }
    if (req.method === "POST" && p === "/api/dbt/cases") {
      const body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
      // 编辑窗口校验放在读 body 之后：请求跨越窗口过期时刻时不再写入
      if (!dbtEditOn()) return sendError(res, 403, "先在用例管理页点「开启编辑」（30 分钟后自动关闭）");
      const pidB = body.projectId || pid;
      if (!getProject(pidB)) return sendError(res, 404, "项目不存在");
      const name = String(body.name || "").trim();
      const sql = String(body.sql || "");
      const v = DBT_LIB.validateCustomCase(name, sql, dbtCatalog().cases.map((x) => x.id));
      if (!v.ok) return sendJson(res, 200, { ok: false, stage: "validate", errors: v.errors });
      const file = path.join(DBT_DIR, "tests", "custom", `${name}.sql`);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      // 试跑：写入草稿文件 → 单条执行 → 通过（或断言失败但 SQL 能执行）才保留；编译 / 执行出错则删除草稿
      fs.writeFileSync(file, sql.endsWith("\n") ? sql : sql + "\n");
      DBT_CAT_CACHE.sig = "";
      const job = JOB_MAP.get("quality.dbt-case");
      if (isBusy(job, pidB)) {
        fs.unlinkSync(file);
        return sendError(res, 409, "湖仓作业正在运行，等它结束再试跑");
      }
      const inputs = body.instance ? { dataset: "pinned" } : {};
      let resolved;
      try {
        resolved = resolveRunInputs(job, pidB, inputs, projectArtifacts(pidB), body.instance || null);
      } catch (e) {
        fs.unlinkSync(file);
        return sendError(res, 400, e.message);
      }
      const run = startJob(job, { projectId: pidB, CASE: name, SCOPE: "version", ...resolved.env }, { case: name, scope: "version" }, resolved.list, ["新增用例试跑"], []);
      run.dryRunCase = { name, file: path.relative(ROOT, file) };
      dbtAudit("add-dryrun", { case: name, runId: run.runId });
      if (body.instance) run.orch = { instance: String(body.instance), task: null, source: "用例管理" };
      saveState();
      return sendJson(res, 200, { ok: true, stage: "dryrun", runId: run.runId, note: "已写入草稿并开始试跑；试跑出错（编译 / 执行失败）会自动删除草稿" });
    }
    return sendError(res, 404, "接口不存在");
  } catch (e) {
    return sendError(res, 500, e.message);
  }
}

// 失败兜底：调度器在节点失败时会结束整个实例，报告节点就跑不到。控制台每分钟查一次带标记运行所属的实例，
// 已结束且还没有报告的（最近 24 小时内）自动补一份。
const PIPE_AUTO_TRIED = new Set();
async function pipelineAutoReport() {
  const since = Date.now() - 24 * 3600 * 1000;
  const want = new Map();
  for (const r of state.runs) {
    if (!r.orch || !r.orch.instance || r.jobId === PIPE_JOB) continue;
    if (Date.parse(r.startedAt || 0) < since) continue;
    want.set(`${r.projectId || "default"}:${r.orch.instance}`, { projectId: r.projectId || "default", instance: String(r.orch.instance) });
  }
  for (const [k, w] of want) {
    if (PIPE_AUTO_TRIED.has(k)) continue;
    if (pipelineReports(w.projectId).some((x) => String(x.instance) === w.instance)) continue;
    if (pipelineReportRunning(w.projectId, w.instance)) continue;
    if (state.runs.some((r) => r.status === "running" && r.orch && String(r.orch.instance) === w.instance)) continue;
    let o;
    try {
      o = await orchestrationOf(w.projectId, w.instance);
    } catch {
      return; // 调度器不可达：下一分钟再试
    }
    if (!o.instance || String(o.instance.id) !== w.instance || !ORCH_TERMINAL.test(String(o.instance.state))) continue;
    PIPE_AUTO_TRIED.add(k);
    try {
      const run = await launchPipelineReport(w.projectId, w.instance, `实例结束（${o.instance.state}）后控制台自动补报告`);
      console.log(`[pipeline] 实例 #${w.instance} 已结束（${o.instance.state}），自动生成总报告：run ${run.runId}`);
    } catch (e) {
      console.error(`[pipeline] 实例 #${w.instance} 自动报告失败：${e.message}`);
    }
    return; // 一次只补一份
  }
}
async function route(req, res) {
  const url = new URL(req.url, "http://localhost");
  const p = url.pathname;

  // 基础安全头 + 本机 Host/Origin 校验（本地平台，无鉴权但拒绝跨站请求）
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Frame-Options", "SAMEORIGIN"); // 只允许本站页面嵌入（实战教程用 iframe 嵌 /tutorials/*.html），其它网站仍不能嵌入
  res.setHeader("Referrer-Policy", "same-origin");
  const hostOk = /^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(String(req.headers.host || ""));
  const origin = req.headers.origin;
  const originOk = !origin || /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(String(origin));
  // 编排回调：DolphinScheduler 在容器里经 host.docker.internal 访问，只放行带正确令牌的作业/运行接口
  const orchOk =
    Boolean(process.env.SDC_ORCH_TOKEN) &&
    req.headers["x-sdc-token"] === process.env.SDC_ORCH_TOKEN &&
    /^host\.docker\.internal(:\d+)?$/.test(String(req.headers.host || "")) &&
    /^\/api\/(jobs\/[\w.\-]+\/run|runs\/[\w\-]+(\/conclusion)?)$/.test(p);
  if ((!hostOk || !originOk) && !orchOk) {
    return sendError(res, 403, "forbidden: only localhost is allowed");
  }
  if (req.method === "POST" && p.startsWith("/api/") && !p.startsWith("/api/ds/")) {
    const ct = String(req.headers["content-type"] || "").toLowerCase();
    if (!ct.includes("application/json")) return sendError(res, 415, "Content-Type must be application/json");
  }

  // 作业运行
  const runMatch = p.match(/^\/api\/jobs\/([\w.\-]+)\/run$/);
  if (req.method === "POST" && runMatch) {
    const job = JOB_MAP.get(runMatch[1]);
    if (!job) return sendError(res, 404, "作业不存在");
    let extra = {};
    try {
      const raw = await readBody(req);
      if (raw.length) extra = JSON.parse(raw.toString("utf8"));
    } catch {
      /* 忽略 */
    }
    // B11：并发按（项目, 作业）判定；湖仓类作业操作共享湖仓，全局互斥
    if (isBusy(job, extra.projectId || "default")) {
      const h = busyHolder(job);
      return sendError(res, 409, LAKE_EXCLUSIVE.test(job.id) ? `湖仓作业全局互斥：${h ? `「${(JOB_MAP.get(h.jobId) || {}).title || h.jobId}」（运行 ${h.runId}）` : "另一个湖仓作业"}正在操作湖仓，等它结束再启动` : "该作业在本项目正在运行，请先停止或等待结束");
    }
    const extraEnv = { projectId: extra.projectId || "default" };
    // 运行参数：只接受 job.params 里声明过的键。
    // - 非法值（不是数字、越界、整数参数给了小数、不在可选项里、文本含非法字符）一律 400，不再静默忽略后退回默认值；
    // - 没传的参数注入卡片上的默认值：参数默认值只有一个来源（jobs.js params），命令里的 ${X:-d} 不再起作用，
    //   run.params 记录的是「实际生效的全部参数」，并标出哪些是默认值。
    const declared = (job.params || []).reduce((m, d) => ((m[d.key] = d), m), {});
    const extraParams = {};
    const paramErrors = [];
    const defaulted = [];
    const given = {};
    for (const [k, v] of Object.entries(extra)) {
      if (k === "projectId" || k === "inputs") continue;
      if (!declared[k]) continue;
      if (v === undefined || v === null || String(v).trim() === "") continue;
      given[k] = v;
    }
    // 同步编排：项目绑定了自己的流水线就以绑定为准。卡片下拉的默认值是 mainline（COCO 主线），
    // 不能让它把别的项目的流水线同步出去，所以这里覆盖下拉的值，run.params 里能看到实际生效的是哪条。
    if (job.id === "orchestrate.ds-sync") {
      const bound = (getProject(extraEnv.projectId) || {}).pipeline;
      if (bound) given.pipeline = bound;
    }
    for (const d of job.params || []) {
      const k = d.key;
      const has = Object.prototype.hasOwnProperty.call(given, k);
      const v = has ? given[k] : d.default;
      if (!has) defaulted.push(k);
      if (v === undefined || v === null) continue;
      if (d.type === "text" || d.type === "path") {
        const s = String(v).trim();
        const badPath = d.type === "path" && s && (!s.startsWith("${INPUTS}/") || s.includes("..") || /[\r\n\0]/.test(s));
        const badText = d.type === "text" && (d.allowUnicode ? /[\r\n\0"'`$]/.test(s) : /[^A-Za-z0-9._\/\-:@+,]/.test(s));
        if (badPath || badText || s.length > 240) {
          const why = d.type === "path" ? "路径必须来自项目 inputs 目录"
            : d.allowUnicode ? "不能包含换行、引号或 $" : "只能包含字母数字和 ._/-:@+,";
          paramErrors.push(`${d.label || k}：${why}，长度不超过 240 字符，收到「${s.slice(0, 60)}」`);
          continue;
        }
        extraEnv[k.toUpperCase()] = s;
        extraParams[k] = extraEnv[k.toUpperCase()];
        continue;
      }
      if (d.type === "choice") {
        // 选项可能是数字（如 votes 的 [2, 1]），表单传来的是字符串，统一按字符串比较
        const s = String(v).trim();
        const opts = (d.options || []).map((x) => String(x));
        if (!opts.includes(s)) { paramErrors.push(`${d.label || k}：只能是 ${(d.options || []).join(" / ")}，收到「${s}」`); continue; }
        extraEnv[k.toUpperCase()] = s;
        extraParams[k] = s;
        continue;
      }
      if (d.type === "bool") {
        extraEnv[k.toUpperCase()] = v === true || v === 1 || v === "1" || v === "true" ? "1" : "0";
        extraParams[k] = extraEnv[k.toUpperCase()] === "1";
        continue;
      }
      const n = Number(v);
      if (!Number.isFinite(n)) { paramErrors.push(`${d.label || k}：不是数字（${String(v).slice(0, 20)}）`); continue; }
      if (n < (d.min ?? -1e12) || n > (d.max ?? 1e12)) { paramErrors.push(`${d.label || k}：${n} 超出范围 [${d.min}, ${d.max}]`); continue; }
      if (paramIsInt(d) && !Number.isInteger(n)) { paramErrors.push(`${d.label || k}：必须是整数，收到 ${n}`); continue; }
      extraEnv[k.toUpperCase()] = String(n);
      extraParams[k] = n;
    }
    if (paramErrors.length) return sendError(res, 400, `参数不合法：${paramErrors.join("；")}`);
    // 编排标记：调度器节点把实例号 / 节点编码带过来（未替换的 ${system.*} 占位符不是数字，忽略）
    const orchTag = extra.orch && /^\d+$/.test(String(extra.orch.instance || "")) ? {
      instance: String(extra.orch.instance),
      task: /^\d+$/.test(String(extra.orch.task || "")) ? String(extra.orch.task) : null,
      workflow: /^\d+$/.test(String(extra.orch.workflow || "")) ? String(extra.orch.workflow) : null,
      source: extra.orch && extra.orch.source === "用例管理" ? "用例管理" : "调度器节点",
    } : null;
    if (job.id === PIPE_JOB) {
      const inst = (orchTag && orchTag.instance) || (String(extraParams.instance || "") !== "latest" ? extraParams.instance : null);
      try {
        let target = inst;
        if (!target) {
          const o = await orchestrationOf(extraEnv.projectId);
          const done = (o.instances || []).find((x) => x.workflow === o.workflow && ORCH_TERMINAL.test(String(x.state)));
          if (done) target = String(done.id);
          else if (latestGrokChain(extraEnv.projectId)) target = "chain"; // 站点上跑完的 Grokking 闭环，没有调度器实例
          else if (latestArithChain(extraEnv.projectId)) target = "chain-arith"; // 站点上跑完的算术涌现闭环
          else if (latestNovelChain(extraEnv.projectId)) target = "chain-novel"; // 站点上跑完的小说状态追踪闭环
          else return sendError(res, 400, "没有已结束的工作流实例可出报告");
        }
        const run = await launchPipelineReport(extraEnv.projectId, target, orchTag ? "调度器报告节点" : "控制台手动");
        if (orchTag && orchTag.task) run.orch.task = orchTag.task;
        return sendJson(res, 200, { ok: true, run });
      } catch (e) {
        return sendError(res, e.status || 400, e.message);
      }
    }
    // 湖仓互斥占坑：必须在第一个 await 之前完成占坑与复查（见 LAKE_PENDING 注释）
    const lakeExclusive = LAKE_EXCLUSIVE.test(job.id);
    if (lakeExclusive) {
      if (LAKE_PENDING.size) return sendError(res, 409, "另一个湖仓作业正在启动（前置条件检查中），等它结束再试");
      LAKE_PENDING.add(job.id);
    }
    let resolvedInputs = { env: {}, list: [] };
    try {
      try {
        resolvedInputs = resolveRunInputs(job, extraEnv.projectId, extra.inputs, projectArtifacts(extraEnv.projectId), orchTag && orchTag.instance);
      } catch (e) {
        return sendError(res, 400, e.message);
      }
      const pre = await checkPreconditions(job, resolvedInputs.list, extraEnv.projectId);
      if (pre.error) {
        // 编排里的条件节点（如发布）：前置条件不满足 = 本实例不该执行，记为「跳过」而不是让整个实例失败
        if (orchTag && job.skipInOrchWhenBlocked) return sendJson(res, 200, { ok: true, skipped: true, reason: pre.error });
        return sendError(res, 400, pre.error);
      }
      const run = startJob(job, { ...extraEnv, ...resolvedInputs.env }, extraParams, resolvedInputs.list, pre.notes, defaulted);
      if (orchTag) {
        run.orch = orchTag;
        saveState();
      }
      return sendJson(res, 200, { ok: true, run });
    } finally {
      // startJob 已同步把 run 标为 running，互斥由 isBusy 接管；这里释放占坑（错误/跳过路径也要释放）
      if (lakeExclusive) LAKE_PENDING.delete(job.id);
    }
  }

  // 运行列表
  if (req.method === "GET" && p === "/api/runs") {
    const n = Number(url.searchParams.get("limit") || 50);
    const limit = Number.isFinite(n) ? Math.min(Math.max(Math.trunc(n), 1), 300) : 50;
    const project = url.searchParams.get("project");
    const before = url.searchParams.get("before"); // 游标：取这条运行之前的一页
    const filtered = project
      ? state.runs.filter((r) => (r.projectId || "default") === project)
      : state.runs;
    const pg = PIPE_LIB.pageRuns(filtered, limit, before);
    // ETag：集合、最近一次变化、游标、页大小都参与，不同游标不会命中同一个 304
    const lastR = filtered[filtered.length - 1];
    const etag = `W/"runs-${filtered.length}-${lastR ? lastR.runId + (lastR.endedAt || "") + lastR.status : ""}-${TRUST_GEN}-${limit}-${before || ""}"`;
    if (req.headers["if-none-match"] === etag) {
      res.writeHead(304, { ETag: etag });
      return res.end();
    }
    res.setHeader("ETag", etag);
    const runs = pg.page.map((r) => {
      if (r.conclusion) {
        try {
          ensureConclusion(r, { llm: false }); // 刷新可信度、重建旧口径通用结论
        } catch {
          /* 列表不因单条失败而失败 */
        }
      }
      // 列表只带摘要字段（完整记录走 /api/runs/:id）
      const { inputs, params, resolvedCmd, preconditions, code, lineageFile, ...lite } = r;
      return Object.assign(lite, { conclusion: conclusionBrief(r), inputs: (inputs || []).filter((i) => i.source !== "unused").map((i) => ({ key: i.key, node: i.node, version: i.version, runId: i.runId, role: i.role, source: i.source })),
        params, code: code ? { commit: code.commit, dirty: code.dirty } : null });
    });
    return sendJson(res, 200, { ok: true, runs, hasMore: pg.hasMore, nextBefore: pg.nextBefore });
  }

  // 运行详情
  const detailMatch = p.match(/^\/api\/runs\/([\w\-]+)$/);
  if (req.method === "GET" && detailMatch) {
    const run = runById(detailMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    const live = liveRuns.get(run.runId);
    let tail = "";
    let logTailFrom = 0;
    if (live) {
      const joined = live.chunks.map((c) => c.text).join("");
      tail = joined.slice(-16000);
      logTailFrom = live.dropped + (joined.length - tail.length);
    } else {
      const buf = readTail(run.logFile, 16000);
      tail = buf.toString("utf8");
      logTailFrom = 0; // 已结束的运行不会走 SSE 重放
    }
    try {
      ensureConclusion(run);
    } catch {
      /* 结论生成失败不阻塞详情 */
    }
    const job = JOB_MAP.get(run.jobId);
    const ctx = { artifacts: run.artifactsDir || ARTIFACTS, inputs: run.inputsDir || INPUTS };
    const artifacts = (job ? job.produces : []).map((f) => {
      const expanded = escPath(f, ctx);
      const size = sizeOf(expanded);
      return { path: expanded, exists: size.files > 0, files: size.files, bytes: size.bytes };
    });
    return sendJson(res, 200, { ok: true, run, logTail: tail, logTailFrom, artifacts,
      assets: readAssets(run.projectId || "default").filter((a) => a.runId === run.runId).map((a) => ({ id: a.id, name: a.name, kind: a.kind, path: a.path, files: a.files, bytes: a.bytes, note: a.note })) });
  }

  // 作业历史输出汇总：供查看输出抽屉的三级折叠树使用。
  // 注意：无论流水线触发还是非流水线（卡片单独运行）触发，snapshotAssets() 都会把产物快照进
  // projects/{id}/assets/{stage}/{jobId}/v{版本号}/ 并登记进 assets.json（同一套全局递增版本号）——
  // job.produces 指向的 projects/{id}/artifacts/... 只是运行期工作区中转站，会被下一次运行覆盖，不是真正的产出位置。
  // 所以这里两类都从 assets 台账读，只按 run.orch 是否存在分组（「流水线产出」「非流水线产出」只是分类标签，不是真实目录层级）。
  // 真实目录层级：分类（标签）→ 版本目录（nodeRoot/v{n}）→ 按磁盘真实结构递归展开的子目录/文件树（直接 readdirSync，不经台账里的多条资产记录分别展开再拼接，避免同一文件被多条资产记录重复数出来；systemJunk 过滤 .DS_Store 等噪音）。
  const jobOutputsMatch = p.match(/^\/api\/jobs\/([\w.\-]+)\/outputs$/);
  if (req.method === "GET" && jobOutputsMatch) {
    const jobId = jobOutputsMatch[1];
    const job = JOB_MAP.get(jobId);
    if (!job) return sendError(res, 404, "作业不存在");
    const projectId = url.searchParams.get("project") || "default";
    const project = getProject(projectId);
    if (!project) return sendError(res, 404, "项目不存在");

    const nodeAssets = readAssets(projectId).filter((a) => a.node === jobId);
    const pipelineVersions = new Map(); // version -> { version, runId, createdAt, files: [] }
    const nonPipelineVersions = new Map(); // 同结构：非流水线触发的版本各自独立保留，不做「只留最新」的裁剪
    const nodeRoot = path.join(projectAssetsRoot(projectId), job.stage, jobId); // v{n} 的真实父目录
    const SYS_JUNK = /^(\.DS_Store|Thumbs\.db|\.localized)$/i; // 系统噪音文件，不是产出数据，过滤掉
    for (const a of nodeAssets) {
      const r = runById(a.runId);
      const isPipeline = Boolean(r && r.orch && r.orch.instance);
      const bucket = isPipeline ? pipelineVersions : nonPipelineVersions;
      const key = a.version || 0;
      const dirPath = path.join(nodeRoot, `v${key}`); // 这个版本在磁盘上的真实完整目录
      if (!bucket.has(key)) bucket.set(key, { version: key, runId: a.runId, createdAt: a.createdAt, absDir: dirPath, dirPath: path.relative(ROOT, dirPath), pathToAssetId: new Map() });
      // 同一版本下常有多条资产记录指向重叠路径（如一条指向子目录、一条指向版本根），按「资产路径」而非资产 id 登记，
      // 后面按磁盘真实路径找文件时用这张表反查 assetId（给文件标出可预览），不再用资产记录自己的 scanFiles 结果去拼文件列表
      bucket.get(key).pathToAssetId.set(path.resolve(ROOT, a.path), a.id);
    }
    // 递归读出版本目录在磁盘上的真实树（目录保留嵌套层级，不拍平），每一层都可折叠展开；
    // 文件/目录能否预览靠 pathToAssetId 反查——某个节点的绝对路径正好等于某条资产记录登记的路径时才带 assetId
    const buildRealTree = (absPath, relRoot, pathToAssetId) => {
      let entries;
      try { entries = fs.readdirSync(absPath, { withFileTypes: true }); } catch { return []; }
      const nodes = [];
      for (const e of entries.sort((x, y) => x.name.localeCompare(y.name))) {
        if (SYS_JUNK.test(e.name)) continue; // 过滤系统噪音文件/目录
        const abs = path.join(absPath, e.name);
        const assetId = pathToAssetId.get(path.resolve(abs));
        if (e.isDirectory()) {
          nodes.push({ type: "dir", name: e.name, path: path.relative(ROOT, abs), id: assetId, children: buildRealTree(abs, relRoot, pathToAssetId) });
        } else {
          let bytes = 0;
          try { bytes = fs.statSync(abs).size; } catch { /* 忽略 */ }
          nodes.push({ type: "file", name: e.name, path: path.relative(ROOT, abs), bytes, id: assetId });
        }
      }
      return nodes;
    };
    const expandVersionDir = (g) => {
      const tree = buildRealTree(g.absDir, g.dirPath, g.pathToAssetId);
      return { version: g.version, runId: g.runId, createdAt: g.createdAt, dirPath: g.dirPath, tree };
    };
    const pipeline = [...pipelineVersions.values()].sort((x, y) => (y.version || 0) - (x.version || 0)).map(expandVersionDir);
    const nonPipeline = [...nonPipelineVersions.values()].sort((x, y) => (y.version || 0) - (x.version || 0)).map(expandVersionDir);

    return sendJson(res, 200, {
      ok: true,
      jobId,
      projectId,
      pipeline,
      nonPipeline,
    });
  }

  // 重新生成 LLM 解读（配置密钥后无需重跑作业）
  const llmMatch = p.match(/^\/api\/runs\/([\w\-]+)\/conclusion\/llm$/);
  if (req.method === "POST" && llmMatch) {
    const run = runById(llmMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    const c = run.conclusion || loadStoredConclusion(run.runId);
    if (!c) return sendError(res, 400, "该运行还没有事实结论");
    if (!LLM.isConfigured()) return sendError(res, 400, "LLM 未配置：请设置 DEEPSEEK_API_KEY（或 data/llm.env）");
    try {
      const resNarr = await LLM.generateNarration(c);
      c.llm = resNarr;
      run.conclusion = c;
      storeConclusion(run, c);
      saveState();
      return sendJson(res, 200, { ok: true, llm: { status: c.llm.status, engine: c.llm.engine || "", reason: c.llm.reason || "" } });
    } catch (e) {
      return sendError(res, 500, `LLM 解读生成失败：${e.message}`);
    }
  }

  // 运行结论（确定性事实层；LLM 解读异步补齐）
  const conclMatch = p.match(/^\/api\/runs\/([\w\-]+)\/conclusion$/);
  if (req.method === "GET" && conclMatch) {
    const run = runById(conclMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    try {
      const had = Boolean(run.conclusion);
      const c = ensureConclusion(run);
      if (!had) saveState(); // B8：只有新生成结论时才落盘，读接口不再每次重写状态文件
      return sendJson(res, 200, { ok: true, conclusion: c, llmConfigured: LLM.isConfigured() });
    } catch (e) {
      return sendError(res, 500, `结论生成失败：${e.message}`);
    }
  }

  // 独立 HTML 报告（导出，可离线打开）
  const reportMatch = p.match(/^\/api\/runs\/([\w\-]+)\/report\.html$/);
  if (req.method === "GET" && reportMatch) {
    const run = runById(reportMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    try {
      const c = ensureConclusion(run);
      const html = renderConclusionHtml(run, c);
      const buf = Buffer.from(html, "utf8");
      res.writeHead(200, {
        "Content-Type": "text/html; charset=utf-8",
        "Content-Length": buf.length,
        "Content-Disposition": `attachment; filename="${run.runId}-report.html"`,
        "Cache-Control": "no-store",
      });
      return res.end(buf);
    } catch (e) {
      return sendError(res, 500, `报告生成失败：${e.message}`);
    }
  }

  // 结论时间线（观测中心/站点页）
  if (req.method === "GET" && p === "/api/conclusions") {
    const project = url.searchParams.get("project");
    const n = Number(url.searchParams.get("limit") || 40);
    const limit = Number.isFinite(n) ? Math.min(Math.max(Math.trunc(n), 1), 200) : 40;
    const list = state.runs
      .filter((r) => (project ? (r.projectId || "default") === project : true))
      .filter((r) => r.conclusion)
      .slice(-limit)
      .reverse()
      .map((r) => ({
        runId: r.runId,
        jobId: r.jobId,
        jobTitle: r.jobTitle,
        stage: r.stage,
        projectId: r.projectId || "default",
        endedAt: r.endedAt,
        status: r.status,
        ...conclusionBrief(r),
      }));
    return sendJson(res, 200, { ok: true, conclusions: list, llmConfigured: LLM.isConfigured() });
  }

  // 日志全文下载
  const logTextMatch = p.match(/^\/api\/runs\/([\w\-]+)\/log$/);
  if (req.method === "GET" && logTextMatch) {
    const run = runById(logTextMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    try {
      const st = fs.statSync(run.logFile);
      res.writeHead(200, {
        "Content-Type": "text/plain; charset=utf-8",
        "Content-Disposition": `attachment; filename="${run.runId}.log"`,
        "Content-Length": st.size,
      });
      const rs = fs.createReadStream(run.logFile);
      rs.on("error", () => {
        try {
          res.destroy();
        } catch {
          /* 忽略 */
        }
      });
      return rs.pipe(res);
    } catch {
      return sendError(res, 404, "日志文件不存在");
    }
  }

  // 日志流（SSE）
  const streamMatch = p.match(/^\/api\/runs\/([\w\-]+)\/stream$/);
  if (req.method === "GET" && streamMatch) {
    const run = runById(streamMatch[1]);
    if (!run) return sendError(res, 404, "运行不存在");
    const from = Number(url.searchParams.get("from") || 0);
    res.writeHead(200, {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-store",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    });
    res.write(": connected\n\n");

    const send = (obj) => res.write(`data: ${JSON.stringify(obj)}\n\n`);

    const live = liveRuns.get(run.runId);
    let sent = from;
    if (!live) {
      // 运行已结束：详情接口已返回 logTail，这里只回结束信号，避免按字符/字节偏移重放造成重复
      send({ end: true, status: run.status });
      return res.end();
    }

    const push = (chunkText) => {
      if (!chunkText) return;
      sent += chunkText.length;
      send({ o: sent - chunkText.length, t: chunkText });
    };

    // 历史部分
    if (live.dropped > 0 && from < live.dropped) {
      send({ o: 0, t: `（更早的日志已省略）\n` });
    }
    for (const c of live.chunks) {
      const end = c.start + c.text.length;
      if (end <= Math.max(from, live.dropped)) continue;
      const slice = c.text.slice(Math.max(0, Math.max(from, live.dropped) - c.start));
      if (slice) send({ o: c.start, t: slice });
    }

    const sub = (text, meta) => {
      if (meta && meta.end) {
        send({ end: true, status: meta.status });
        res.end();
        return;
      }
      push(text);
    };
    if (live.finished) {
      send({ end: true, status: live.run.status });
      return res.end();
    }
    live.subs.add(sub);
    const hb = setInterval(() => res.write(": ping\n\n"), 15000);
    req.on("close", () => {
      clearInterval(hb);
      live.subs.delete(sub);
    });
    return;
  }

  // 停止运行
  const killMatch = p.match(/^\/api\/runs\/([\w\-]+)\/kill$/);
  if (req.method === "POST" && killMatch) {
    const live = liveRuns.get(killMatch[1]);
    if (live) {
      try {
        process.kill(-live.child.pid, "SIGTERM");
      } catch {
        /* 已退出 */
      }
      const t = setTimeout(() => {
        try {
          process.kill(-live.child.pid, "SIGKILL");
        } catch {
          /* 已退出 */
        }
      }, 8000);
      if (live.killTimer2) clearTimeout(live.killTimer2);
      live.killTimer2 = t;
      return sendJson(res, 200, { ok: true });
    }
    // 没有活的子进程：如果状态还停在 running（如服务重启后的僵尸），直接标记中断
    const run = runById(killMatch[1]);
    if (!run) return sendError(res, 404, "该运行不存在");
    if (run.status !== "running") return sendJson(res, 200, { ok: true });
    run.status = "error";
    run.exitCode = null;
    run.endedAt = new Date().toISOString();
    run.note = "手动停止（进程未跟踪）";
    saveState();
    return sendJson(res, 200, { ok: true, marked: true });
  }

  // 作业目录
  if (req.method === "GET" && p === "/api/jobs") {
    const pid = url.searchParams.get("project") || "default";
    const lastJ = state.runs[state.runs.length - 1];
    const etag = `W/"jobs-${pid}-${state.runs.length}-${lastJ ? lastJ.runId + lastJ.status : ""}-${TRUST_GEN}"`;
    if (req.headers["if-none-match"] === etag) {
      res.writeHead(304, { ETag: etag });
      return res.end();
    }
    res.setHeader("ETag", etag);
    return sendJson(res, 200, { ok: true, jobs: JOB_LIST.map((j) => jobSummary(j, pid)) });
  }

  // 探针
  if (req.method === "GET" && p === "/api/health") {
    try {
      const h = await health(url.searchParams.get("fresh") === "1");
      return sendJson(res, 200, { ok: true, ...h });
    } catch (e) {
      return sendError(res, 500, e.message);
    }
  }

  // 项目输入文件 / 目录选项（卡片 path 参数使用 ${INPUTS}/ 相对路径，运行时绑定到本次运行输入快照）
  if (req.method === "GET" && p === "/api/input-options") {
    const pid = url.searchParams.get("project") || "default";
    if (!getProject(pid)) return sendError(res, 404, "项目不存在");
    return sendJson(res, 200, { ok: true, projectId: pid, ...inputOptions(pid) });
  }
  // 盘点
  if (req.method === "GET" && p === "/api/inventory") {
    return sendJson(res, 200, { ok: true, inventory: inventory() });
  }

  // 产物明细
  if (req.method === "GET" && p === "/api/artifacts") {
    const out = [];
    const walk = (dir, rel) => {
      let entries;
      try {
        entries = fs.readdirSync(dir, { withFileTypes: true });
      } catch {
        return;
      }
      entries.sort((a, b) => a.name.localeCompare(b.name));
      for (const e of entries) {
        const abs = path.join(dir, e.name);
        const relPath = rel ? `${rel}/${e.name}` : e.name;
        if (e.isDirectory()) walk(abs, relPath);
        else if (e.isFile()) {
          const st = fs.statSync(abs);
          out.push({ path: relPath, bytes: st.size, mtime: st.mtime.toISOString() });
        }
      }
    };
    walk(ARTIFACTS, "");
    out.sort((a, b) => b.mtime.localeCompare(a.mtime));
    return sendJson(res, 200, { ok: true, files: out.slice(0, 600) });
  }

  // 配置
  if (req.method === "GET" && p === "/api/config") {
    return sendJson(res, 200, {
      ok: true,
      port: PORT,
      startedAt: STARTED_AT,
      dataclose: WORK,
      project: ROOT,
      store: STORE,
      devMode: DEV_MODE,
      ds: { api: DS_API, ui: DS_UI, user: DS_USER },
      lakehouse: { trino: TRINO_URL, rest: REST_URL, jupyter: JUPYTER_URL },
    });
  }

  // 湖仓服务入口
  if (req.method === "GET" && p === "/api/services") {
    try {
      await health(false);
    } catch {
      /* 探针失败也返回目录 */
    }
    return sendJson(res, 200, { ok: true, services: servicesWithStatus() });
  }

  // Iceberg 元数据代理
  if (req.method === "GET" && p === "/api/iceberg/namespaces") {
    try {
      const data = await icebergGet("/v1/namespaces");
      return sendJson(res, 200, { ok: true, namespaces: data });
    } catch (e) {
      return sendError(res, 502, e.message);
    }
  }
  if (req.method === "GET" && p === "/api/iceberg/tables") {
    const ns = url.searchParams.get("ns") || "";
    if (!ns) return sendError(res, 400, "缺少 ns 参数");
    try {
      const data = await icebergGet(`/v1/namespaces/${encodeURIComponent(ns)}/tables`);
      return sendJson(res, 200, { ok: true, tables: data });
    } catch (e) {
      return sendError(res, 502, e.message);
    }
  }

  // SQL 查询（Trino 协议）
  if (req.method === "POST" && p === "/api/query") {
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      /* 空请求体 */
    }
    const sql = String(body.sql || "").trim();
    if (!sql) return sendError(res, 400, "SQL 不能为空");
    // 工作台默认只读：marts 是闭环的事实层，不允许从网页随手改删（且不留记录）。需要写时启动服务加 SDC_SQL_WRITE=1
    const head = sql.replace(/^(\s*(--[^\n]*\n|\/\*[\s\S]*?\*\/))*\s*/, "").split(/\s+/)[0].toUpperCase();
    const READ_ONLY = ["SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN", "VALUES", "TABLE"];
    if (process.env.SDC_SQL_WRITE !== "1" && (!READ_ONLY.includes(head) || /;\s*\S/.test(sql))) {
      return sendError(res, 403, `SQL 工作台是只读的（只允许 ${READ_ONLY.join(" / ")}，且一次一条）；需要写入请用作业，或以 SDC_SQL_WRITE=1 启动服务`);
    }
    try {
      const result = await trinoStatement(sql);
      return sendJson(res, 200, { ok: true, ...result });
    } catch (e) {
      return sendJson(res, 200, { ok: false, error: e.message });
    }
  }

  // 项目
  if (req.method === "GET" && p === "/api/projects") {
    return sendJson(res, 200, { ok: true, projects: projectState.projects.map(projectSummary) });
  }
  if (req.method === "POST" && p === "/api/projects") {
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      /* 空请求体 */
    }
    const name = String(body.name || "").trim();
    if (!name) return sendError(res, 400, "项目名称不能为空");
    const id = "p-" + crypto.randomUUID().slice(0, 6);
    const proj = {
      id,
      name,
      description: String(body.description || "").trim(),
      createdAt: new Date().toISOString(),
    };
    fs.mkdirSync(projectDir(id), { recursive: true });
    projectState.projects.push(proj);
    saveProjects();
    return sendJson(res, 200, { ok: true, project: proj });
  }
  const projMatch = p.match(/^\/api\/projects\/([\w-]+)$/);
  if (req.method === "GET" && projMatch) {
    const proj = getProject(projMatch[1]);
    if (!proj) return sendError(res, 404, "项目不存在");
    return sendJson(res, 200, { ok: true, ...projectDetail(proj) });
  }
  if (req.method === "PATCH" && projMatch) {
    // 验证 Content-Type
    const ct = req.headers["content-type"];
    if (!ct || !ct.includes("application/json")) {
      return sendError(res, 415, "只接受 application/json");
    }
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch (e) {
      return sendError(res, 400, `JSON 解析失败：${e.message}`);
    }
    const proj = getProject(projMatch[1]);
    if (!proj) return sendError(res, 404, "项目不存在");
    
    // 允许更新的字段
    const allowed = ["description", "background", "goal", "features"];
    const update = {};
    for (const key of allowed) {
      if (key in body) {
        const val = String(body[key] || "").trim();
        // 长度限制：描述 500，其他各 1000
        const max = key === "description" ? 500 : 1000;
        if (val.length > max) {
          return sendError(res, 400, `${key} 超过 ${max} 字符限制`);
        }
        update[key] = val;
      }
    }
    // 项目绑定的编排流水线：同步主线时只会同步这一条（空字符串 = 解绑）
    if ("pipeline" in body) {
      const v = String(body.pipeline || "").trim();
      if (v && !SYNC_PIPELINES.includes(v)) return sendError(res, 400, `流水线必须是 ${SYNC_PIPELINES.join("、")} 之一`);
      update.pipeline = v || null;
    }
    if (Object.keys(update).length === 0) {
      return sendError(res, 400, "没有提供可更新的字段（允许：description, background, goal, features, pipeline）");
    }
    
    // 更新项目
    Object.assign(proj, update);
    saveProjects();
    return sendJson(res, 200, { ok: true, project: proj });
  }

  // 数据资产
  const assetMatch = p.match(/^\/api\/assets\/([\w.-]+)$/);
  if (req.method === "GET" && assetMatch) {
    const found = findAsset(assetMatch[1]);
    if (!found) return sendError(res, 404, "资产不存在");
    return sendJson(res, 200, { ok: true, asset: found.asset, project: found.project });
  }
  const assetPreviewMatch = p.match(/^\/api\/assets\/([\w.-]+)\/preview$/);
  if (req.method === "GET" && assetPreviewMatch) {
    const found = findAsset(assetPreviewMatch[1]);
    if (!found) return sendError(res, 404, "资产不存在");
    const data = await assetPreview(found.asset);
    return sendJson(res, 200, { ok: data.ok !== false, data });
  }
  const assetQueryMatch = p.match(/^\/api\/assets\/([\w.-]+)\/query$/);
  if (req.method === "POST" && assetQueryMatch) {
    const found = findAsset(assetQueryMatch[1]);
    if (!found) return sendError(res, 404, "资产不存在");
    const asset = found.asset;
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      /* 空请求体 */
    }
    const eq = effectiveAssetQuery(asset);
    let sql = String(body.sql || eq.sql || "").trim();
    if (!sql) return sendError(res, 400, "SQL 不能为空");
    const t0 = Date.now();
    if (eq.engine === "trino") {
      try {
        const r = await trinoStatement(sql);
        return sendJson(res, 200, { ok: true, engine: "trino", sql, columns: r.columns, rows: r.rows, elapsedMs: r.elapsedMs });
      } catch (e) {
        return sendJson(res, 200, { ok: false, engine: "trino", sql, error: e.message });
      }
    }
    if (eq.engine === "duckdb") {
      const r = await runDuckQuery({ sql });
      return sendJson(res, 200, { ok: r.ok, engine: "duckdb", sql, columns: r.columns || [], rows: r.rows || [], error: r.error || "", elapsedMs: Date.now() - t0 });
    }
    return sendJson(res, 200, { ok: false, engine: eq.engine, sql, error: (eq.note || asset.note) || "该资产不支持在线 SQL" });
  }
  // 图片悬浮预览：数据预览表格里的图片路径可直接看真图（限制在 workspace 与 dataclose 内）
  const PREVIEW_IMG_EXT = /\.(jpe?g|png|webp|gif|bmp)$/i;
  if (req.method === "GET" && p === "/api/preview-image") {
    const raw = (url.searchParams.get("path") || "").trim();
    if (!raw) return sendError(res, 400, "缺少 path 参数");
    let abs;
    try {
      abs = fs.realpathSync(raw);
    } catch {
      return sendError(res, 404, "文件不存在");
    }
    // data/ 可能是指向项目外的软链接（数据目录外迁）：realpath 后把 data 真实位置也加入允许根，
    // 否则 data 内图片的 realpath 不在 ROOT/WORK 下会被误判 403
    const roots = [fs.realpathSync(ROOT), fs.realpathSync(WORK)];
    try {
      const dataReal = fs.realpathSync(DATA);
      if (!roots.includes(dataReal)) roots.push(dataReal);
    } catch {
      /* data/ 不存在：跳过 */
    }
    if (!roots.some((r) => abs === r || abs.startsWith(r + path.sep))) {
      return sendError(res, 403, "路径不在允许的目录内");
    }
    if (!PREVIEW_IMG_EXT.test(abs)) return sendError(res, 400, "只支持图片文件");
    const lower = abs.toLowerCase();
    const type = lower.endsWith(".png")
      ? "image/png"
      : lower.endsWith(".webp")
        ? "image/webp"
        : lower.endsWith(".gif")
          ? "image/gif"
          : lower.endsWith(".bmp")
            ? "image/bmp"
            : "image/jpeg";
    res.writeHead(200, { "Content-Type": type, "Cache-Control": "private, max-age=300" });
    fs.createReadStream(abs).pipe(res);
    return true;
  }

  const assetFileMatch = p.match(/^\/api\/assets\/([\w.-]+)\/file$/);
  if (req.method === "GET" && assetFileMatch) {
    const found = findAsset(assetFileMatch[1]);
    if (!found) return sendError(res, 404, "资产不存在");
    return serveAssetFile(req, res, found.asset, url.searchParams.get("rel"));
  }


  // ── dbt 用例管理 ──────────────────────────────────────────────
  // GET  /api/dbt/cases?project=&instance=   用例目录 + 本实例执行记录
  // GET  /api/dbt/cases/:id                  用例代码（源码 + 最近一次编译 SQL）
  // POST /api/dbt/cases/:id/toggle           { enable, reason }（仅自定义用例；开发模式）
  // POST /api/dbt/cases                      { name, sql, dryRun? }（开发模式；保存前必须试跑通过）
  // 单独执行 = POST /api/jobs/quality.dbt-case/run { case, inputs, orch? }（作业接口，统一前置条件与审计）
  if (p === "/api/dbt/cases" || p.startsWith("/api/dbt/cases/")) {
    return dbtCasesApi(req, res, url, p);
  }

  // 告警
  if (req.method === "GET" && p === "/api/alerts") {
    return sendJson(res, 200, { ok: true, alerts: ALERTS.slice().reverse().slice(0, 50), unread: ALERTS.filter((x) => !x.read).length, webhook: Boolean(process.env.SDC_ALERT_WEBHOOK) });
  }
  if (req.method === "POST" && p === "/api/alerts/read") {
    for (const a of ALERTS) a.read = true;
    try {
      fs.writeFileSync(ALERTS_FILE, JSON.stringify(ALERTS, null, 1));
    } catch {
      /* 忽略 */
    }
    return sendJson(res, 200, { ok: true });
  }

  // 流水线总报告：列表 / 单份（含 Markdown 下载地址）
  const prListMatch = p.match(/^\/api\/projects\/([\w-]+)\/pipeline-reports$/);
  if (req.method === "GET" && prListMatch) {
    if (!getProject(prListMatch[1])) return sendError(res, 404, "项目不存在");
    return sendJson(res, 200, { ok: true, reports: pipelineReports(prListMatch[1]) });
  }
  const prOneMatch = p.match(/^\/api\/projects\/([\w-]+)\/pipeline-reports\/(\d+)$/);
  if (req.method === "GET" && prOneMatch) {
    const a = readAssets(prOneMatch[1]).find((x) => x.node === PIPE_JOB && x.name === "report" && x.version === Number(prOneMatch[2]));
    if (!a) return sendError(res, 404, "报告版本不存在");
    try {
      const report = JSON.parse(fs.readFileSync(path.join(ROOT, a.path, "report.json"), "utf8"));
      const meta = pipelineReports(prOneMatch[1]).find((x) => x.version === a.version) || {};
      return sendJson(res, 200, { ok: true, version: a.version, assetId: a.id, runId: a.runId, supersededBy: meta.supersededBy || null, regenerated: meta.regenerated || 0,
        md: `/api/assets/${encodeURIComponent(a.id)}/file?rel=report.md`, report });
    } catch (e) {
      return sendError(res, 500, `报告读取失败：${e.message}`);
    }
  }

  const prZipMatch = p.match(/^\/api\/projects\/([\w-]+)\/pipeline-reports\/(\d+)\/bundle\.zip$/);
  if (req.method === "GET" && prZipMatch) {
    const a = readAssets(prZipMatch[1]).find((x) => x.node === PIPE_JOB && x.name === "report" && x.version === Number(prZipMatch[2]));
    if (!a) return sendError(res, 404, "报告版本不存在");
    const f = path.join(ROOT, a.path, "bundle.zip");
    if (!fs.existsSync(f)) return sendError(res, 404, "该版本没有打包文件（旧格式报告：重新生成即可）");
    const st = fs.statSync(f);
    res.writeHead(200, { "Content-Type": "application/zip", "Content-Length": st.size, "Content-Disposition": `attachment; filename="pipeline-report-v${a.version}.zip"`, "Cache-Control": "no-store" });
    return fs.createReadStream(f).pipe(res);
  }

  // 编排视图（只读）与整条工作流启动
  const orchMatch = p.match(/^\/api\/projects\/([\w-]+)\/orchestration$/);
  if (req.method === "GET" && orchMatch) {
    if (!getProject(orchMatch[1])) return sendError(res, 404, "项目不存在");
    try {
      return sendJson(res, 200, { ok: true, ...(await orchestrationOf(orchMatch[1], url.searchParams.get("instance"), url.searchParams.get("workflow"))) });
    } catch (e) {
      return sendJson(res, 200, { ok: true, reachable: false, error: e.message, workflows: [], instances: [] });
    }
  }
  const orchRunMatch = p.match(/^\/api\/projects\/([\w-]+)\/orchestration\/run$/);
  const orchLaunchMatch = p.match(/^\/api\/projects\/([\w-]+)\/orchestration\/launch$/);
  if (req.method === "POST" && (orchRunMatch || orchLaunchMatch)) {
    const match = orchRunMatch || orchLaunchMatch;
    const projectId = match[1];
    if (!getProject(projectId)) return sendError(res, 404, "项目不存在");
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      /* 空请求体 */
    }
    try {
      // /run 保持兼容：直接启动已同步的定义；/launch 每次先幂等同步，避免项目里的旧定义漏掉新节点或旧参数。
      if (orchLaunchMatch && body.sync !== false) {
        const current = await orchestrationOf(projectId);
        const busy = (current.instances || []).find((x) => /RUNNING|SUBMITTED|READY|SERIAL_WAIT|DELAY|DISPATCH/.test(String(x.state)));
        if (busy) throw Object.assign(new Error(`工作流已有实例 #${busy.id} 在运行（${busy.state}），等它结束再启动`), { status: 409 });
        const syncRun = startOrchestrationSync(projectId);
        return sendJson(res, 200, { ok: true, phase: "syncing", pipeline: (getProject(projectId) || {}).pipeline || "mainline", syncRun: { runId: syncRun.runId, status: syncRun.status, startedAt: syncRun.startedAt } });
      }
      const launched = await startDsWorkflow(projectId, body.workflow);
      return sendJson(res, 200, { ok: true, phase: "started", workflow: launched.workflow.name, workflowCode: launched.workflow.code });
    } catch (e) {
      return sendError(res, e.status || (orchLaunchMatch ? 502 : 502), orchLaunchMatch ? e.message : `调度器启动失败：${e.message}`);
    }
  }
  // DS 会话状态
  if (req.method === "GET" && p === "/api/ds/session") {
    try {
      if (!dsSession.cookie) await dsLogin();
      const { resp, text } = await dsFetch("/projects?pageSize=1&pageNo=1", { timeout: 6000 });
      let user = null;
      try {
        const j = JSON.parse(text);
        if (j.data && j.data.totalList && j.data.totalList.length) user = j.data.totalList[0].userName;
      } catch {
        /* 忽略 */
      }
      return sendJson(res, 200, {
        ok: true,
        api: DS_API,
        ui: DS_UI,
        user: DS_USER,
        reachable: resp.status === 200,
        loggedIn: Boolean(dsSession.cookie),
      });
    } catch (e) {
      return sendJson(res, 200, { ok: true, api: DS_API, ui: DS_UI, user: DS_USER, reachable: false, loggedIn: false, error: e.message });
    }
  }

  if (req.method === "POST" && p === "/api/ds/login") {
    try {
      await dsLogin();
      return sendJson(res, 200, { ok: true, user: DS_USER });
    } catch (e) {
      return sendError(res, 502, e.message);
    }
  }

  // DS 代理（/api/ds/xxx -> /dolphinscheduler/xxx）
  if (p.startsWith("/api/ds/")) {
    return dsProxy(req, res, p.slice("/api/ds/".length));
  }

  // 静态资源与 SPA 回退
  // ── 代码目录与读写 API ──────────────────────────────────────────
  if (req.method === "GET" && p === "/api/code/list") {
    return sendJson(res, 200, { ok: true, entries: buildCodeCatalog() });
  }
  if (req.method === "GET" && p === "/api/code") {
    const rel = url.searchParams.get("path") || "";
    const cat = buildCodeCatalog().find((e) => e.path === rel);
    if (!cat) return sendError(res, 404, "代码条目不存在");
    try {
      const st = fs.statSync(codeAbs(rel));
      if (st.size > 2 * 1024 * 1024) return sendError(res, 413, "文件过大（>2MB），请用编辑器/命令行查看");
      const content = fs.readFileSync(codeAbs(rel), "utf8");
      return sendJson(res, 200, { ok: true, entry: cat, content, backups: listBackups(rel).slice(0, 10) });
    } catch (e) {
      return sendError(res, 500, "读取失败：" + e.message);
    }
  }
  if (req.method === "POST" && p === "/api/code/save") {
    if (!DEV_MODE) return sendError(res, 403, "网页改代码只在开发模式开放：在 .env 里设 SDC_DEV_MODE=1 并重启服务；生产脚本请用 git 提交");
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      return sendError(res, 400, "请求体不是 JSON");
    }
    const rel = String(body.path || "");
    const content = String(body.content ?? "");
    const cat = buildCodeCatalog().find((e) => e.path === rel);
    if (!cat) return sendError(res, 404, "代码条目不存在");
    if (!cat.editable) return sendError(res, 403, "该代码为只读（教学脚本/胶水代码/固定管道）");
    if (content.length > 1024 * 1024) return sendError(res, 413, "文件过大（>1MB）");
    const check = checkCode(rel, content);
    if (!check.ok) return sendJson(res, 200, { ok: false, error: "语法检查失败，未保存", detail: check.error });
    try {
      fs.mkdirSync(CODE_BACKUP, { recursive: true });
      const abs = codeAbs(rel);
      const backup = path.join(CODE_BACKUP, backupNameOf(rel));
      let mode = 0o644;
      if (fs.existsSync(abs)) {
        const st = fs.statSync(abs);
        mode = st.mode & 0o777;
        fs.copyFileSync(abs, backup);
      }
      const tmp = path.join(path.dirname(abs), `.${path.basename(abs)}.${crypto.randomUUID()}.tmp`);
      try {
        fs.writeFileSync(tmp, content);
        fs.chmodSync(tmp, mode);
        fs.renameSync(tmp, abs);
      } catch (e) {
        try {
          fs.unlinkSync(tmp);
        } catch {
          /* 忽略 */
        }
        throw e;
      }
      // 每个文件只保留最近 20 个备份
      try {
        const all = listBackups(rel);
        for (const old of all.slice(20)) fs.unlinkSync(path.join(CODE_BACKUP, old));
      } catch {
        /* 忽略 */
      }
      const lines = content.split("\n").length;
      return sendJson(res, 200, { ok: true, backup: path.relative(ROOT, backup), lines });
    } catch (e) {
      return sendError(res, 500, "保存失败：" + e.message);
    }
  }
  if (req.method === "GET" && p === "/api/code/backups") {
    const rel = url.searchParams.get("path") || "";
    const cat = buildCodeCatalog().find((e) => e.path === rel);
    if (!cat) return sendError(res, 404, "代码条目不存在");
    return sendJson(res, 200, { ok: true, backups: listBackups(rel).slice(0, 20) });
  }
  if (req.method === "POST" && p === "/api/code/restore") {
    if (!DEV_MODE) return sendError(res, 403, "网页改代码只在开发模式开放：在 .env 里设 SDC_DEV_MODE=1 并重启服务；生产脚本请用 git 提交");
    let body = {};
    try {
      body = JSON.parse((await readBody(req)).toString("utf8") || "{}");
    } catch {
      return sendError(res, 400, "请求体不是 JSON");
    }
    const rel = String(body.path || "");
    const backup = String(body.backup || "");
    const cat = buildCodeCatalog().find((e) => e.path === rel);
    if (!cat) return sendError(res, 404, "代码条目不存在");
    if (!cat.editable) return sendError(res, 403, "该代码为只读");
    const suffix = `-${codeHash(rel)}-${path.basename(rel)}`;
    if (!backup.endsWith(suffix)) return sendError(res, 400, "备份不属于该文件");
    const src = path.join(CODE_BACKUP, backup);
    if (!fs.existsSync(src)) return sendError(res, 404, "备份不存在");
    const abs = codeAbs(rel);
    const content = fs.readFileSync(src, "utf8");
    const check = checkCode(rel, content);
    if (!check.ok) return sendJson(res, 200, { ok: false, error: "备份内容语法检查失败，未恢复", detail: check.error });
    try {
      if (fs.existsSync(abs)) {
        const cur = path.join(CODE_BACKUP, backupNameOf(rel));
        fs.copyFileSync(abs, cur);
      }
      const tmp = path.join(path.dirname(abs), `.${path.basename(abs)}.${crypto.randomUUID()}.tmp`);
      fs.writeFileSync(tmp, content);
      fs.renameSync(tmp, abs);
      return sendJson(res, 200, { ok: true, lines: content.split("\n").length });
    } catch (e) {
      return sendError(res, 500, "恢复失败：" + e.message);
    }
  }

  if (p === "/") {
    return serveStatic(res, path.join(WEB, "index.html"));
  }
  if (p.startsWith("/api/")) {
    return sendError(res, 404, "接口不存在");
  }
  if (!p.includes(".")) {
    return serveStatic(res, path.join(WEB, "index.html"));
  }
  // 实战教程：/tutorials/<文件名>.html 直接读 docs/ 下的原文件（先找 docs/，再找 docs/labs/），不再复制一份到 web/
  const tut = p.match(/^\/tutorials\/([\w.-]+\.html)$/);
  if (tut) {
    const DOCS = path.join(ROOT, "docs");
    const hit = [path.join(DOCS, tut[1]), path.join(DOCS, "labs", tut[1])].find((f) => fs.existsSync(f));
    return serveStatic(res, hit || path.join(DOCS, tut[1]));
  }
  const safe = path.normalize(p).replace(/^(\.\.[/\\])+/, "");
  return serveStatic(res, path.join(WEB, safe));
}

// ── 启动 ────────────────────────────────────────────────────────────
ensureDataDirs();
try {
  if (fs.existsSync(RUNTMP)) {
    for (const d of fs.readdirSync(RUNTMP)) {
      if (!/^(stage-|check-|__pycache__)/.test(d)) continue;
      const p2 = path.join(RUNTMP, d);
      try {
        if (Date.now() - fs.statSync(p2).mtimeMs > 3600_000) fs.rmSync(p2, { recursive: true, force: true });
      } catch {
        /* 忽略 */
      }
    }
  }
} catch {
  /* 忽略 */
}
loadProjects();
// 评测单独成站：历史运行与资产台账里 eval.* 的 stage 从 sim 迁到 eval（幂等）
(() => {
  const evalIds = new Set(JOB_LIST.filter((j) => j.stage === "eval").map((j) => j.id));
  let nr = 0;
  let na = 0;
  for (const r of state.runs) {
    if (evalIds.has(r.jobId) && r.stage !== "eval") {
      r.stage = "eval";
      nr += 1;
    }
  }
  for (const p of projectState.projects) {
    const assets = readAssets(p.id);
    let ch = false;
    for (const a of assets) {
      if (evalIds.has(a.node) && a.stage !== "eval") {
        a.stage = "eval";
        ch = true;
        na += 1;
      }
    }
    if (ch) writeAssets(p.id, assets);
  }
  if (nr) saveState();
  if (nr || na) console.log(`[self-data-close] 评测站迁移：运行 ${nr} 条、资产 ${na} 项 sim → eval`);
})();
try {
  backfillLegacy();
} catch {
  /* 历史导入失败不影响启动 */
}
setTimeout(() => {
  backfillConclusions()
    .then((n) => {
      if (n) console.log(`[self-data-close] 启动回填结论 ${n} 条（不含 LLM 解读）`);
    })
    .catch(() => {});
}, 2500);

// D4：湖仓实体盘点（启动时与每分钟一次）
setTimeout(() => {
  refreshLakeInventory().catch(() => {});
}, 1500);
setInterval(() => {
  refreshLakeInventory().catch(() => {});
}, 60000).unref();
setInterval(() => {
  if (process.env.SDC_PIPELINE_AUTO === "0") return;
  pipelineAutoReport().catch((e) => console.error(`[pipeline] 自动报告检查失败：${e.message}`));
}, 60000).unref();

const server = http.createServer((req, res) => {
  Promise.resolve()
    .then(() => route(req, res))
    .catch((e) => {
      if (!res.headersSent) sendError(res, 500, e.message || String(e));
      else res.end();
    });
});

function shutdown(sig) {
  console.log(`[self-data-close] 收到 ${sig}，正在退出（先停作业、再落盘状态）…`);
  for (const live of liveRuns.values()) {
    try {
      process.kill(-live.child.pid, "SIGTERM");
    } catch {
      /* 已退出 */
    }
  }
  flushStateSync();
  setTimeout(() => process.exit(0), 1500).unref();
}
process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));

server.listen(PORT, HOST, () => {
  console.log(`[self-data-close] ${new Date().toLocaleString("zh-CN", { hour12: false })}`);
  console.log(`[self-data-close] 控制台：http://${HOST}:${PORT}`);
  console.log(`[self-data-close] 环境包：${WORK}`);
  console.log(`[self-data-close] 运行记录存储：${STORE.mode}${STORE.note ? "（" + STORE.note + "）" : ""}`);
  console.log(`[self-data-close] 调度器：${DS_API} | 控制台 ${DS_UI}`);
});
