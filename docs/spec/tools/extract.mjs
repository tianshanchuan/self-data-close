#!/usr/bin/env node
// 事实抽取器：从代码生成复刻规格的机器可读侧车，避免手抄 71 个作业 / 40+ 路由出错。
// 用法：node docs/spec/tools/extract.mjs
// 产出：docs/spec/assets/jobs.json、docs/spec/assets/api.json
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../../..");
const outDir = resolve(here, "../assets");
mkdirSync(outDir, { recursive: true });

// ── jobs.json ────────────────────────────────────────────────
const require = createRequire(import.meta.url);
const mod = require(resolve(root, "jobs.js"));
const raw = mod.JOBS || mod.jobs || mod;
const list = Array.isArray(raw) ? raw : Object.values(raw);

const keys = new Set();
for (const j of list) for (const k of Object.keys(j)) keys.add(k);
const ORDER = ["id", "stage", "track", "kind", "title", "blurb", "cmd", "cwd", "timeout",
  "needs", "inputs", "produces", "assets", "next", "params"];

const jobs = list.map((j, i) => {
  const o = { n: String(i + 1).padStart(3, "0") };
  for (const k of ORDER) if (j[k] !== undefined) o[k] = j[k];
  for (const k of [...keys].sort()) if (o[k] === undefined && j[k] !== undefined) o[k] = j[k];
  return o;
});

const count = (k) => {
  const m = {};
  for (const j of jobs) m[j[k]] = (m[j[k]] || 0) + 1;
  return m;
};

writeFileSync(resolve(outDir, "jobs.json"), JSON.stringify({
  $source: "jobs.js",
  $note: "复刻时作业声明以此为准；n 为 J-nnn 编号来源，顺序即数组顺序。",
  count: jobs.length, byStage: count("stage"), byKind: count("kind"), byTrack: count("track"),
  fieldUnion: [...keys].sort(), jobs,
}, null, 2) + "\n");

// ── api.json ─────────────────────────────────────────────────
// 三种声明形式：
//   1) if (req.method === "GET" && p === "/api/x")
//   2) if (req.method === "POST" && p.startsWith("/api/x"))
//   3) const xMatch = p.match(/^\/api\/x\/([\w-]+)$/)   ← 方法在随后几行的 if 里
const src = readFileSync(resolve(root, "server.js"), "utf8");
const lines = src.split("\n");
const routes = [];

lines.forEach((ln, i) => {
  let m = ln.match(/req\.method === "(GET|POST|PUT|DELETE|PATCH)"\s*&&\s*p\s*(===|\.startsWith\()\s*"([^"]+)"/);
  if (m && m[3] !== "/api/") {
    routes.push({ method: m[1], path: m[3], match: m[2] === "===" ? "exact" : "prefix", line: i + 1 });
    return;
  }
  m = ln.match(/(?:const\s+)?(\w+)\s*=\s*p\.match\(\s*\/\^(.+?)\$?\/\s*\)/);
  if (m) {
    const varName = m[1];
    const path = m[2].replace(/\\\//g, "/").replace(/\\\./g, ".").replace(/\\-/, "-");
    if (!path.includes("/api/")) return;
    let method = "ANY";
    for (let k = i; k < Math.min(i + 6, lines.length); k++) {
      const mm = lines[k].match(/req\.method === "(GET|POST|PUT|DELETE|PATCH)"\s*&&\s*(\w+)/);
      if (mm && mm[2] === varName) { method = mm[1]; break; }
    }
    routes.push({ method, path, match: "regex:" + varName, line: i + 1 });
  }
});

routes.push({ method: "GET", path: "/api/ds/*", match: "proxy", line: 4489 });
routes.push({ method: "ALL", path: "/api/*", match: "fallback-404", line: 4607 });

const byMethod = {};
for (const r of routes) byMethod[r.method] = (byMethod[r.method] || 0) + 1;

writeFileSync(resolve(outDir, "api.json"), JSON.stringify({
  $source: "server.js",
  $note: "按源码出现顺序；match=exact 全等 / prefix startsWith / regex 命名捕获 / proxy 转发 DS。",
  count: routes.length, byMethod, routes,
}, null, 2) + "\n");

console.log(JSON.stringify({ jobs: jobs.length, byStage: count("stage"), byKind: count("kind"), byTrack: count("track"), routes: routes.length, byMethod }));
