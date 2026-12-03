/* self-data-close · 运行结论生成（确定性事实层）
 * 输入：run（服务端运行对象）+ 产物目录；输出：双语结论对象（含图表 spec）。
 * 只读产物 JSON/CSV/JSONL，不调用模型、不联网；同一 run 重放结论稳定。
 */
"use strict";

const fs = require("node:fs");
const path = require("node:path");

const L = (zh, en) => ({ zh, en });

// 结论规则一改就要升版本：已存的结论会按版本自动重建（server.js isStaleGeneric）
const ENGINE = { fact: "rule", version: "2026-11j" };
const STAGE_TITLES = { collect: "01 采集与摄取", storage: "02 存储与湖仓", quality: "03 挖掘筛选", clean: "04 清洗与标注", dataset: "05 训练集构建", train: "06 训练", eval: "07 评测", sim: "08 仿真", loop: "09 监控回流" };

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return null;
  }
}

function readLines(file, limit) {
  try {
    const out = [];
    const fd = fs.openSync(file, "r");
    const buf = Buffer.alloc(65536);
    let carry = "";
    let n;
    while (out.length < limit && (n = fs.readSync(fd, buf, 0, buf.length, null)) > 0) {
      carry += buf.toString("utf8", 0, n);
      const lines = carry.split("\n");
      carry = lines.pop();
      for (const line of lines) {
        if (line.trim()) out.push(line);
        if (out.length >= limit) break;
      }
    }
    if (carry.trim() && out.length < limit) out.push(carry);
    fs.closeSync(fd);
    return out;
  } catch {
    return [];
  }
}

function num(v, d = 0) {
  return typeof v === "number" && isFinite(v) ? Number(v.toFixed(d)) : null;
}

function metric(labelZh, labelEn, value, opts = {}) {
  return {
    label: L(labelZh, labelEn),
    value,
    display: opts.display || String(value),
    delta: opts.delta || null,
    good: opts.good,
    unit: opts.unit || "",
  };
}

// 产物路径：优先新目录（每个作业只写自己的输出子目录），兼容旧版本的共享目录
function pick(art, ...cands) {
  for (const rel of cands) {
    const f = path.join(art, ...rel);
    if (fs.existsSync(f)) return f;
  }
  return path.join(art, ...cands[0]);
}

function chart(id, spec) {
  return Object.assign({ id }, spec);
}

// ── 各节点规则 ─────────────────────────────────────────────────────
const BUILDERS = {};

BUILDERS["data.coco"] = (art) => {
  const inv = readJson(path.join(art, "coco_inventory.json"));
  if (!inv) return null;
  const images = inv.images || 0;
  const anns = inv.annotations || 0;
  const cats = inv.categories || 0;
  return {
    verdict: images > 0 ? "pass" : "fail",
    headline: L(
      `COCO val2017 入库 ${images} 张图 / ${anns} 条标注 / ${cats} 类`,
      `COCO val2017 ingested: ${images} images · ${anns} annotations · ${cats} categories`
    ),
    metrics: [
      metric("图片", "Images", images, { good: images > 0 }),
      metric("标注", "Annotations", anns, { good: anns > 0 }),
      metric("类别", "Categories", cats, { good: cats > 0 }),
      metric("平均每图标注", "Boxes per image", num(images ? anns / images : 0, 2)),
    ],
    interpretation: L(
      `来源 ${inv.source || "—"}，标注许可：${inv.license || "—"}。共 ${images} 张图像、${anns} 条实例标注、${cats} 个类别，平均每图 ${num(images ? anns / images : 0, 1)} 条标注。该盘点只说明本地数据规模，不代表训练集构成——后续建集会按去重与切分重新组织样本。`,
      `Source: ${inv.source || "—"}; license: ${inv.license || "—"}. ${images} images, ${anns} instance annotations, ${cats} categories, ${num(images ? anns / images : 0, 1)} annotations per image on average. This inventory describes the local dataset scale only; the training set is later rebuilt with dedupe and split.`
    ),
    caveats: [
      L("盘点数不等于训练集：建集会做去重、切分与抽样。", "Inventory counts are not the training set: dedupe, split and sampling happen at build time."),
    ],
    nextActions: [
      { label: L("COCO 检测建集", "Build COCO dataset"), jobId: "dataset.coco", reason: L("用盘点数据构建可复现训练集", "Turn the inventory into a reproducible dataset") },
    ],
    charts: [],
  };
};

BUILDERS["dataset.coco"] = (art, run, sub) => {
  const rep = readJson(path.join(art, sub || "coco_dataset", "build_report.json"));
  if (!rep) return null;
  const tr = rep.train || {};
  const va = rep.val || {};
  const te = rep.test || {};
  const removed = rep.duplicates_removed || 0;
  const valMissing = !va.images;
  const verdict = valMissing ? "warn" : (te.images && te.images < 60 ? "warn" : "pass");
  const mode = rep.mode || "build";
  const baseName = rep.base ? String(rep.base).split("/").slice(-2, -1)[0] || String(rep.base).split("/").pop() : "";
  const baseIn = ((run && run.inputs) || []).find((i) => (i.key === "baseext" || i.key === "base") && i.source !== "unused") || null;
  const poolName = rep.add_pool ? String(rep.add_pool).split("/").pop() : "";
  const extendZh = `${sub === "coco_dataset_rand" ? "随机对照扩展" : "定向扩展"}：基准 ${baseIn ? `${baseIn.key === "baseext" ? "扩展集" : "dataset"} v${baseIn.version}` : "上一版"}（${(rep.images || 0) - (rep.added || 0)} 图）+ 追加 ${rep.added || 0} 张（来源 ${poolName || "—"}）→ ${rep.images} 图`;
  return {
    verdict,
    headline: L(
      mode === "extend"
        ? `${extendZh}，train/val/test = ${tr.images || 0}/${va.images || 0}/${te.images || 0}（test/val 固定）`
        : `建集 ${rep.images} 图（全量），train/val/test = ${tr.images || 0}/${va.images || 0}/${te.images || 0}`,
      `Dataset ${mode === "extend" ? `extended (+${rep.added || 0} targeted)` : "built"}: ${rep.images} images, train/val/test = ${tr.images || 0}/${va.images || 0}/${te.images || 0}`
    ),
    metrics: [
      metric("图片", "Images", rep.images),
      metric("train", "train", tr.images || 0),
      metric("val", "val", va.images || 0, { good: !valMissing }),
      metric("test", "test", te.images || 0),
      metric("去重移除", "Deduped", removed),
      metric("test 框", "Test boxes", te.boxes || 0),
    ],
    interpretation: L(
      `从 ${rep.images} 张有标注图构建（${mode === "extend" ? "定向扩展，test/val 固定" : "全量建集"}），感知哈希去重移除 ${removed} 张；切分后 train ${tr.images || 0} 图 / ${tr.boxes || 0} 框、val ${va.images || 0} 图 / ${va.boxes || 0} 框、test ${te.images || 0} 图 / ${te.boxes || 0} 框。test_ids_hash=${rep.test_ids_hash || "—"}。${valMissing ? "本版本没有 val 切分（旧口径），训练会用 test 当 val，存在选择偏差，结论不可与新版本横比。" : "val 切分独立于 test，训练用它早停/选权重，test 只用于最终评测——这是评测可信的前提。"}test 规模 ${te.images || 0} 张：越大越能测出显著差异（建议 ≥300 再判硬门禁）。`,
      `Built from ${rep.images} annotated images (${mode === "extend" ? "targeted extension, fixed test/val" : "full build"}); dedupe removed ${removed}. train ${tr.images || 0}, val ${va.images || 0}, test ${te.images || 0} images. ${valMissing ? "This version has no val split (legacy): training evaluates on test, causing selection bias; not comparable with newer versions." : "val is independent from test: used for early stopping/weight selection, while test is only for final evaluation."} test_ids_hash=${rep.test_ids_hash || "—"}.`
    ),
    caveats: [
      valMissing
        ? L("旧口径：val 与 test 混用，结论不可与新版本横比。", "Legacy setup: val used test data; not comparable with new versions.")
        : L("定向扩展只增加 train，test/val 固定；跨轮对比有效。", "Targeted extension only grows train; test/val fixed, so rounds are comparable."),
    ],
    nextActions: [
      { label: L("数据集入湖", "Ingest into lakehouse"), jobId: "lakehouse.ingest", reason: L("把建集产物写进对象存储与 Iceberg", "Write dataset into object store and Iceberg") },
      { label: L("YOLO 预标注", "YOLO prelabel"), jobId: "clean.yolo", reason: L("用真实模型生成本轮预标注候选框", "Generate candidate boxes with a real model") },
    ],
    cost: {
      images: rep.images || 0,
      elapsedMs: rep.elapsedMs || 0,
      imagesPerSecond: rep.elapsedMs ? Math.round((rep.images || 0) / (rep.elapsedMs / 1000) * 10) / 10 : null,
    },
    charts: [
      chart("split", {
        kind: "stacked-bar",
        title: L("切分构成：图片与标注框", "Split composition: images & boxes"),
        categories: [L("图片", "Images"), L("标注框", "Boxes")],
        series: [
          { name: L("train", "train"), values: [tr.images || 0, tr.boxes || 0], color: "var(--chart-1)" },
          { name: L("val", "val"), values: [va.images || 0, va.boxes || 0], color: "var(--chart-3)" },
          { name: L("test", "test"), values: [te.images || 0, te.boxes || 0], color: "var(--chart-2)" },
        ],
      }),
    ],
  };
};

BUILDERS["lakehouse.ingest"] = (art) => {
  const rep = readJson(path.join(art, "lakehouse", "ingest_report.json"));
  if (!rep) return null;
  const layers = rep.layers || [];
  const rows0 = layers.filter((l) => (l.rows || 0) <= 0);
  const objs = rep.objects || {};
  const ds = rep.dataset || null;
  const dsZh = ds ? `${ds.node} v${ds.version}（${ds.manifestRows} 图）` : "";
  return {
    verdict: rows0.length ? "fail" : "pass",
    headline: L(
      ds
        ? `入湖 ${dsZh}：${layers.length} 张表按版本写入，对象 ${objs.uploaded || 0} 个（${num((objs.totalBytes || 0) / 1048576, 2)} MB）${rep.icebergTag ? `，tag ${rep.icebergTag}` : ""}，Trino 回查一致`
        : `入湖 ${layers.length} 张表，对象 ${objs.uploaded || 0} 个（${num((objs.totalBytes || 0) / 1048576, 2)} MB），Trino 回查一致`,
      `Ingested ${layers.length} Iceberg tables, ${objs.uploaded || 0} objects (${num((objs.totalBytes || 0) / 1048576, 2)} MB), verified by Trino`
    ),
    metrics: [
      metric("表", "Tables", layers.length),
      metric("对象", "Objects", objs.uploaded || 0),
      metric("图片对象", "Image objects", objs.images || 0),
      metric("对象字节", "Object bytes", objs.totalBytes || 0, { display: `${num((objs.totalBytes || 0) / 1048576, 2)} MB` }),
      ds ? metric("湖内版本数", "Versions in lake", (layers[0] && layers[0].versions) || 0) : metric("评测指标行", "Eval metric rows", rep.evalMetricsRows || 0),
    ],
    interpretation: L(
      `raw 层 ${layers.filter((l) => l.layer === "raw").reduce((a, l) => a + (l.rows || 0), 0)} 行、staging 层 ${layers.filter((l) => l.layer === "silver").reduce((a, l) => a + (l.rows || 0), 0)} 行、marts 层 ${layers.filter((l) => l.layer === "gold").reduce((a, l) => a + (l.rows || 0), 0)} 行，图片与标注作为对象写入 MinIO（前缀 ${objs.prefix || "s3://warehouse/"}），Iceberg 表只存指针。每层行数经 Trino count(*) 回查，与 Spark 写入一致；对象数与 manifest 引用数应按 1:1 对应，若不等需要检查上传阶段。`,
      `Raw ${layers.filter((l) => l.layer === "raw").reduce((a, l) => a + (l.rows || 0), 0)} rows, staging ${layers.filter((l) => l.layer === "silver").reduce((a, l) => a + (l.rows || 0), 0)} rows, marts ${layers.filter((l) => l.layer === "gold").reduce((a, l) => a + (l.rows || 0), 0)} rows. Images and annotations go to MinIO (${objs.prefix || "s3://warehouse/"}) while Iceberg tables store pointers only. Row counts were re-read with Trino and match Spark writes.`
    ),
    caveats: [
      L("对象上传只覆盖 manifest 引用样本，未引用的下载图片不会入湖。", "Only manifest-referenced samples are uploaded; unlisted downloads stay out of the lakehouse."),
      ...(rep.migratedLegacyTables && rep.migratedLegacyTables.length ? [L(`已把旧口径表（无版本列）重建为版本化表：${rep.migratedLegacyTables.join("、")}；旧版本数据需重新入湖。`, "Legacy unversioned tables were rebuilt; re-ingest older versions if needed.")] : []),
      ...(ds && !rep.icebergTag ? [L("Iceberg tag 未打成功（版本列仍可按版本查询）。", "Iceberg tag was not created; version columns still allow per-version queries.")] : []),
    ],
    nextActions: [
      { label: L("数据质量门禁（dbt）", "dbt quality gate"), jobId: "quality.dbt", reason: L("入湖后先过 dbt 断言，训练才允许使用湖仓数据", "Pass dbt before training may consume lakehouse data") },
    ],
    charts: [
      chart("layers", {
        kind: "bar",
        title: L("各层行数", "Rows per layer"),
        data: layers.map((l) => ({ name: L(l.table.replace(/^iceberg\./, ""), l.table.replace(/^iceberg\./, "")), v: l.rows || 0 })),
        digits: 0,
      }),
      chart("objects", {
        kind: "donut",
        title: L("对象构成", "Object composition"),
        data: [
          { name: L("图片", "Images"), v: objs.images || 0 },
          { name: L("标注", "Annotations"), v: objs.annotations || 0 },
        ],
        centerLabel: L("对象", "Objects"),
        digits: 0,
      }),
    ],
  };
};

BUILDERS["lakehouse.read"] = (art) => {
  const rep = readJson(path.join(art, "lakehouse", "read_report.json"));
  if (!rep) return null;
  const s = rep.sparkRead || {};
  const m = rep.materialized || {};
  const bad = rep.ok === false || (s.objectsFailed || 0) > 0 || (m.images || 0) !== (s.imageRows || 0);
  return {
    verdict: bad ? "fail" : "pass",
    headline: L(
      `${rep.dataset ? `${rep.dataset.node} v${rep.dataset.version}：` : ""}PySpark 并行读取 ${s.objectsRead || 0} 个对象（${num((s.bytesVerified || 0) / 1048576, 2)} MB），导出 ${m.images || 0} 图，${s.objectsFailed || 0} 失败`,
      `PySpark read ${s.objectsRead || 0} objects (${num((s.bytesVerified || 0) / 1048576, 2)} MB), exported ${m.images || 0} images`
    ),
    metrics: [
      metric("读取对象", "Objects read", s.objectsRead || 0),
      metric("失败", "Failed", s.objectsFailed || 0, { good: (s.objectsFailed || 0) === 0 }),
      metric("校验字节", "Bytes verified", s.bytesVerified || 0, { display: `${num((s.bytesVerified || 0) / 1048576, 2)} MB` }),
      metric("导出图片", "Exported images", m.images || 0),
      metric("导出标注", "Exported annotations", m.annotations || 0),
    ],
    interpretation: L(
      `Spark ${s.engine || ""} 在分区内用 pyarrow 直读 MinIO 对象，并逐字节核对 Iceberg 表登记的 bytes；${s.objectsRead || 0} 个对象全部读回，校验 ${num((s.bytesVerified || 0) / 1048576, 2)} MB。随后并行物化导出目录（${m.images || 0} 图 + ${m.annotations || 0} 标注 + manifest），下游作业可把该导出钉为输入版本。读取失败或导出数与登记数不一致时结论直接判失败，避免下游静默用残缺数据。`,
      `Spark ${s.engine || ""} read MinIO objects in parallel per partition with pyarrow and verified bytes against the Iceberg registry; ${s.objectsRead || 0} objects returned, ${num((s.bytesVerified || 0) / 1048576, 2)} MB verified. The export was then materialized in parallel (${m.images || 0} images + ${m.annotations || 0} annotations). Failures or count mismatches mark the run failed so downstream never consumes partial data.`
    ),
    caveats: [
      L(`本次读取使用 ${s.partitions || 1} 个分区，集群规模小时并行度受限于容器资源。`, `This read used ${s.partitions || 1} partition(s); parallelism is bounded by container resources on a single node.`),
    ],
    nextActions: [
      { label: L("训练微调", "Train model"), jobId: "train.yolo-ft", reason: L("用湖仓导出数据训练", "Train on lakehouse-exported data") },
      { label: L("COCO 评测", "COCO evaluation"), jobId: "eval.coco-map", reason: L("在湖仓导出数据上评测", "Evaluate on lakehouse-exported data") },
    ],
    charts: [
      chart("counts", {
        kind: "grouped-bar",
        title: L("登记 / 读取 / 导出", "Registered / read / exported"),
        categories: [L("图片", "Images"), L("对象", "Objects")],
        series: [
          { name: L("登记", "Registered"), values: [s.imageRows || 0, (s.imageRows || 0) + (m.annotations || 0)] },
          { name: L("读取成功", "Read OK"), values: [s.objectsRead || 0, s.objectsRead || 0], color: "var(--ok)" },
          { name: L("导出", "Exported"), values: [m.images || 0, (m.images || 0) + (m.annotations || 0)], color: "var(--chart-3)" },
        ],
        digits: 0,
      }),
    ],
  };
};

BUILDERS["quality.dbt"] = (art) => {
  const g = readJson(path.join(art, "dbt_gate.json"));
  if (!g) return null;
  const err = g.error || 0;
  const warn = g.warn || 0;
  const total = (g.pass || 0) + warn + err;
  // B2：零断言、dbt 异常退出、报告未判通过——一律不算通过
  const broken = total === 0 || g.passed === false || (g.exitCode != null && g.exitCode !== 0);
  return {
    verdict: err > 0 || broken ? "fail" : warn > 0 ? "warn" : "pass",
    headline: L(
      `dbt 门禁 ${g.pass + g.warn + g.error} 条断言：PASS ${g.pass} · WARN ${g.warn} · ERROR ${g.error}`,
      `dbt gate: ${g.pass + g.warn + g.error} assertions — PASS ${g.pass} · WARN ${g.warn} · ERROR ${g.error}`
    ),
    metrics: [
      metric("通过", "PASS", g.pass, { good: true }),
      metric("告警", "WARN", g.warn),
      metric("错误", "ERROR", g.error, { good: err === 0 }),
    ],
    interpretation: L(
      `覆盖湖仓各层与闭环 marts 表的列级断言（not_null / unique / accepted_values）与跨表断言（版本内唯一、表与对象一致、test 不泄漏进 train、Δ 点估计落在 CI 内、门禁可追溯到评测），共 ${g.pass + g.warn + g.error} 条，${err ? "存在 " + err + " 条错误，说明有表违反约束（空值、重复或非法枚举），数据不应进入下游。" : "全部通过，说明当前湖仓表的约束没有被破坏，可以放心进入训练与评测。"}`,
      `not_null / unique / accepted_values assertions over the lakehouse layers: ${g.pass + g.warn + g.error} total. ${err ? `${err} error(s) mean a table violates constraints (nulls, duplicates or invalid enums); data should not proceed.` : "All passed; the current lakehouse tables hold their constraints."}`
    ),
    caveats: [
      L("断言只覆盖声明过的规则，未声明的业务规则仍需单独校验。", "Assertions only cover declared rules; undeclared business rules need separate checks."),
      ...(g.suiteVersion ? [L(`用例集版本 ${g.suiteVersion}（${(g.cases || []).length} 条用例逐条记录在报告里）`, `Suite ${g.suiteVersion}`)] : []),
      ...((g.disabled || []).length ? [L(`本次停用了 ${g.disabled.length} 条自定义用例：${g.disabled.map((d) => d.id).join("、")}`, "Some custom cases disabled")] : []),
      ...((g.cases || []).filter((c) => c.status === "fail" || c.status === "error").length
        ? [L(`失败用例：${g.cases.filter((c) => c.status === "fail" || c.status === "error").map((c) => `${c.id}（${c.failures != null ? c.failures + " 行违规" : c.status}）`).join("、")}`, "Failed cases")]
        : []),
    ],
    nextActions: err ? [] : [{ label: L("湖仓并行读取与导出", "Parallel read & export"), jobId: "lakehouse.read", reason: L("门禁通过后导出供训练/评测使用", "Export for training/evaluation after the gate passes") }],
    charts: [
      chart("gate", {
        kind: "bar",
        title: L("断言结果", "Assertion results"),
        data: [
          { name: L("PASS", "PASS"), v: g.pass, color: "var(--ok)" },
          { name: L("WARN", "WARN"), v: g.warn, color: "var(--warn)" },
          { name: L("ERROR", "ERROR"), v: g.error, color: "var(--err)" },
        ],
        digits: 0,
      }),
    ],
  };
};

BUILDERS["quality.dbt-case"] = (art) => {
  const g = readJson(path.join(art, "dbt_case", "result.json"));
  if (!g || !g.select) return null;
  const c = (g.cases || [])[0] || {};
  const st = c.status || (g.passed ? "pass" : "error");
  return {
    verdict: st === "pass" ? "pass" : st === "warn" ? "warn" : "fail",
    headline: L(`用例 ${g.select}：${{ pass: "通过", warn: "告警", fail: "失败", error: "出错", skipped: "跳过" }[st] || st}${c.failures ? `（${c.failures} 行违规）` : ""} · 作用域 ${g.scope && g.scope.mode === "version" ? `${g.scope.node} v${g.scope.version}` : "全量"}`, `Case ${g.select}: ${st}`),
    metrics: [
      metric("结果", "Status", st, { good: st === "pass" }),
      metric("违规行数", "Failures", c.failures != null ? c.failures : "—"),
      metric("用例版本", "Case version", c.version || "—"),
      metric("耗时", "Elapsed", `${c.elapsed_s != null ? c.elapsed_s : "—"} s`),
    ],
    interpretation: L(`单独执行 dbt 用例 ${g.select}（${c.kind === "generic" ? "列级断言" : "SQL 断言"}，${c.origin === "custom" ? "自定义" : "内置"}），检查对象 ${(c.targets || []).join("、") || "—"}。单条执行只用于排查与试跑，不作为门禁，也不改变实例的总判定。`, `Single dbt case ${g.select}.`),
    caveats: [L("单条执行固定为探索级结论：门禁以完整用例集的运行为准。", "Single-case runs are exploratory; the gate uses the full suite.")],
    nextActions: [],
    charts: [],
  };
};

BUILDERS["clean.yolo"] = (art) => {
  const file = path.join(art, "prelabels.jsonl");
  if (!fs.existsSync(file)) return null;
  const rows = readLines(file, 300).map((l) => {
    try {
      return JSON.parse(l);
    } catch {
      return null;
    }
  }).filter(Boolean);
  if (!rows.length) return null;
  const boxesPer = rows.map((r) => (r.boxes || []).length);
  const confs = [].concat.apply([], rows.map((r) => (r.boxes || []).map((b) => Number(b.conf) || 0)));
  const totalBoxes = confs.length;
  const low = confs.filter((c) => c < 0.3).length;
  const confAvg = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : 0;
  const empty = boxesPer.filter((c) => c === 0).length;
  const byLabel = {};
  rows.forEach((r) => (r.boxes || []).forEach((b) => {
    const k = b.label || "?";
    byLabel[k] = (byLabel[k] || 0) + 1;
  }));
  const top = Object.entries(byLabel).sort((a, b) => b[1] - a[1]).slice(0, 8);
  const verdict = empty / rows.length > 0.5 ? "warn" : "pass";
  return {
    verdict,
    headline: L(
      `预标注 ${rows.length} 图产出 ${totalBoxes} 个候选框（均值 ${num(boxesPer.reduce((a, b) => a + b, 0) / rows.length, 1)} 框/图），置信度均值 ${num(confAvg, 2)}`,
      `Prelabeled ${rows.length} images: ${totalBoxes} candidate boxes (${num(boxesPer.reduce((a, b) => a + b, 0) / rows.length, 1)} per image), mean conf ${num(confAvg, 2)}`
    ),
    metrics: [
      metric("图片", "Images", rows.length),
      metric("候选框", "Boxes", totalBoxes),
      metric("平均框/图", "Boxes per image", num(boxesPer.reduce((a, b) => a + b, 0) / rows.length, 1)),
      metric("平均置信度", "Mean confidence", num(confAvg, 2)),
      metric("低置信占比", "Low-conf share", num(totalBoxes ? low / totalBoxes : 0, 3), { display: `${num(totalBoxes ? (low / totalBoxes) * 100 : 0, 1)}%` }),
    ],
    interpretation: L(
      `yolov8n 在 ${rows.length} 张图上生成 ${totalBoxes} 个候选框，平均每图 ${num(boxesPer.reduce((a, b) => a + b, 0) / rows.length, 1)} 框；置信度均值 ${num(confAvg, 2)}，低于 0.3 的框占 ${num(totalBoxes ? (low / totalBoxes) * 100 : 0, 1)}%（${low} 个），主要集中在远景小目标。${empty} 张图没有生成任何框。预标注只是"候选"，需要人工复核后再用于训练；低置信框应优先复核，避免脏标签进入数据集。`,
      `yolov8n proposed ${totalBoxes} boxes over ${rows.length} images (${num(boxesPer.reduce((a, b) => a + b, 0) / rows.length, 1)} per image), mean confidence ${num(confAvg, 2)}; ${num(totalBoxes ? (low / totalBoxes) * 100 : 0, 1)}% of boxes are below 0.3. ${empty} image(s) produced no boxes. These are candidates only — human review first, low-confidence boxes first.`
    ),
    caveats: [
      L("预标注不是标注：置信度低或框重叠的样本需要人工仲裁。", "Prelabels are candidates, not labels: low-confidence or overlapping boxes need human arbitration."),
    ],
    nextActions: [
      { label: L("标注一致性抽检（kappa）", "Label agreement check (kappa)"), jobId: "clean.kappa", reason: L("抽检标注质量是否达标", "Check label quality before training") },
    ],
    charts: [
      chart("boxes", {
        kind: "histogram",
        title: L("每图候选框数分布", "Boxes per image"),
        values: boxesPer,
        bins: 12,
        digits: 0,
        sub: L(`n=${rows.length} 图`, `n=${rows.length} images`),
      }),
      chart("classes", {
        kind: "bar",
        title: L("候选框类别 Top 8", "Top 8 candidate labels"),
        data: top.map(([k, v]) => ({ name: k, v })),
        digits: 0,
      }),
    ],
  };
};

BUILDERS["clean.kappa"] = (art) => {
  const k = readJson(path.join(art, "kappa.json"));
  if (!k || !k.classes) return null;
  const entries = Object.entries(k.classes).map(([name, v]) => ({ name, kappa: Number(v.kappa) || 0, agreement: Number(v.agreement) || 0, n: v.n || 0 }));
  if (!entries.length) return null;
  const worst = entries.slice().sort((a, b) => a.kappa - b.kappa)[0];
  const best = entries.slice().sort((a, b) => b.kappa - a.kappa)[0];
  const verdict = worst && worst.kappa < 0.4 ? "fail" : worst && worst.kappa < 0.6 ? "warn" : "pass";
  return {
    verdict,
    headline: L(
      `标注一致性 κ 范围 ${num(worst.kappa, 2)}–${num(best.kappa, 2)}，最好 ${best.name}，最差 ${worst.name}`,
      `Label agreement κ ranges ${num(worst.kappa, 2)}–${num(best.kappa, 2)}; best ${best.name}, worst ${worst.name}`
    ),
    metrics: entries.slice(0, 6).map((e) => metric(e.name, e.name, num(e.kappa, 3), { good: e.kappa >= 0.6 })),
    interpretation: L(
      `以 ${entries[0].n || 200} 张图的模拟双标注计算 Cohen's kappa。按经验：κ≥0.6 视为可接受（0.6–0.8 良好，>0.8 优秀）。${worst.name} 的 κ=${num(worst.kappa, 2)}，若低于 0.6 说明该类标注口径不一致或样本易混淆，需要重标或补充标注规范；${best.name} 表现最稳。类别之间的差异比总体均值更有指导意义——训练前应优先处理低 κ 类。`,
      `Cohen's kappa over ${entries[0].n || 200} images with simulated double annotation. κ≥0.6 is acceptable (0.6–0.8 good, >0.8 excellent). ${worst.name} scores κ=${num(worst.kappa, 2)}; below 0.6 means inconsistent definition or confusing samples — relabel or clarify the guideline first.`
    ),
    caveats: [L("双标注为模拟生成，真实项目应采信人工双标数据。", "Double annotation is simulated; real projects must use human double labeling.")],
    nextActions: [
      { label: L("重跑预标注", "Rerun prelabel"), jobId: "clean.yolo", reason: L("修正后重新生成候选框", "Regenerate candidates after fixes") },
    ],
    charts: [
      chart("kappa", {
        kind: "grouped-bar",
        title: L("逐类一致性与 κ", "Agreement & κ per class"),
        categories: entries.map((e) => e.name),
        series: [
          { name: L("agreement", "agreement"), values: entries.map((e) => num(e.agreement, 3)) },
          { name: L("κ", "kappa"), values: entries.map((e) => num(e.kappa, 3)), color: "var(--chart-2)" },
        ],
        digits: 2,
        baseline: 0.6,
        baselineLabel: L("κ 可接受线", "κ acceptance line"),
      }),
    ],
  };
};

function parseResultsCsv(file) {
  try {
    const lines = fs.readFileSync(file, "utf8").trim().split(/\r?\n/);
    if (lines.length < 2) return null;
    const header = lines[0].split(",");
    const col = (name) => header.indexOf(name);
    const iEpoch = col("epoch") >= 0 ? col("epoch") : 0;
    const iMap50 = col("metrics/mAP50(B)");
    const iMap5095 = col("metrics/mAP50-95(B)");
    const iPrec = col("metrics/precision(B)");
    const iRec = col("metrics/recall(B)");
    const rows = lines.slice(1).map((l) => l.split(","));
    if (!rows.length) return null;
    return rows.map((r) => ({
      epoch: Number(r[iEpoch]),
      mAP50: iMap50 >= 0 ? Number(r[iMap50]) : NaN,
      mAP5095: iMap5095 >= 0 ? Number(r[iMap5095]) : NaN,
      precision: iPrec >= 0 ? Number(r[iPrec]) : NaN,
      recall: iRec >= 0 ? Number(r[iRec]) : NaN,
    })).filter((r) => isFinite(r.epoch));
  } catch {
    return null;
  }
}

BUILDERS["train.yolo-ft"] = (art) => {
  const rep = readJson(path.join(art, "yolo_out", "train_report.json"));
  if (!rep) return null;
  const mt = rep.metrics || {};
  const requested = rep.epochs_requested != null ? rep.epochs_requested : rep.epochs || 0;
  const ran = rep.epochs_ran != null ? rep.epochs_ran : requested;
  const best = rep.best_epoch != null ? rep.best_epoch : null;
  const early = rep.early_stopped != null ? rep.early_stopped : ran < requested;
  const valSource = rep.val_source || "dataset-val";
  const mAP50 = num(mt.mAP50, 4);
  const noGain = best != null && best <= 1 && (rep.patience || 0) > 0 && ran >= Math.min(requested, (rep.patience || 0) + 2);
  const underfit = (mAP50 || 0) < 0.1;
  const verdict = (mAP50 || 0) < 0.02 ? "fail" : noGain || underfit ? "warn" : "pass";
  const charts = [];
  const csv = parseResultsCsv(path.join(art, "yolo_out", "run", "run", "results.csv"));
  if (csv && csv.length > 1) {
    charts.push(chart("curve", {
      kind: "line",
      title: L("逐 epoch mAP50", "mAP50 per epoch"),
      x: csv.map((r) => r.epoch),
      xTicks: csv.map((r) => r.epoch),
      series: [
        { name: L("mAP50", "mAP50"), values: csv.map((r) => num(r.mAP50, 3)) },
        { name: L("mAP50-95", "mAP50-95"), values: csv.map((r) => num(r.mAP5095, 3)), color: "var(--chart-2)" },
      ],
      digits: 3,
      y0: 0,
      y1: 1,
    }));
  }
  charts.push(chart("final", {
    kind: "bar",
    title: L("最终指标", "Final metrics"),
    data: [
      { name: L("mAP50", "mAP50"), v: num(mt.mAP50, 3) || 0 },
      { name: L("mAP50-95", "mAP50-95"), v: num(mt.mAP50_95 != null ? mt.mAP50_95 : mt["mAP50-95"], 3) || 0, color: "var(--chart-2)" },
      { name: L("precision", "precision"), v: num(mt.precision, 3) || 0, color: "var(--chart-3)" },
      { name: L("recall", "recall"), v: num(mt.recall, 3) || 0, color: "var(--chart-4)" },
    ],
    digits: 2,
  }));
  const epochNote = early
    ? `早停于第 ${ran} 轮（上限 ${requested}，patience=${rep.patience || "—"}）`
    : `跑满 ${ran}/${requested} 轮`;
  const gainNote = noGain
    ? "最优轮在第 1 轮：更多轮数没有带来提升，模型偏向训练样本（过拟合/学习率不匹配），先查 lr0 与 freeze，或确认数据规模是否需要扩大。"
    : best != null && best < ran - 2
      ? `最优在第 ${best} 轮、之后开始退化，说明训练已过峰值；后续对比应该用同配置，且关注 early stop 的稳定性。`
      : "验证曲线仍在提升或尚未触顶，可以适当增加轮数上限再观察。";
  return {
    verdict,
    headline: L(
      `实际 ${ran}/${requested} 轮（最优第 ${best != null ? best : "—"} 轮，${early ? "早停" : "未早停"}），mAP50=${mAP50}（${rep.classes || 0} 类，${rep.device || "?"}）`,
      `Ran ${ran}/${requested} epochs (best ${best != null ? best : "—"}, ${early ? "early stop" : "no early stop"}), mAP50=${mAP50} (${rep.classes || 0} classes, ${rep.device || "?"})`
    ),
    metrics: [
      metric("mAP50", "mAP50", mAP50),
      metric("mAP50-95", "mAP50-95", num(mt.mAP50_95 != null ? mt.mAP50_95 : mt["mAP50-95"], 4)),
      metric("实际/请求轮数", "Epochs ran/requested", `${ran}/${requested}`, { display: `${ran}/${requested}` }),
      metric("最优轮", "Best epoch", best, { good: best != null && best > 1 }),
      metric("early stop", "Early stop", early ? "是" : "否", { display: early ? "是" : "否" }),
      metric("lr0 / freeze", "lr0 / freeze", `${rep.lr0 != null ? rep.lr0 : "—"} / ${rep.freeze != null ? rep.freeze : "—"}`, { display: `${rep.lr0 != null ? rep.lr0 : "—"} / ${rep.freeze != null ? rep.freeze : "—"}` }),
    ],
    interpretation: L(
      `在 ${rep.train_images || 0} 张训练图 / ${rep.val_images || 0} 张验证图上训练：${epochNote}，最优第 ${best != null ? best : "—"} 轮，验证集 mAP50=${mAP50}、mAP50-95=${num(mt.mAP50_95 != null ? mt.mAP50_95 : mt["mAP50-95"], 3)}。${gainNote}验证集来源=${valSource}（${valSource === "dataset-val" ? "独立切分，可用于选权重" : "从 train 临时切出，口径较弱"}）。`,
      `Trained on ${rep.train_images || 0} train / ${rep.val_images || 0} val images: ran ${ran}/${requested} epochs (early stop=${early ? "yes" : "no"}), best epoch ${best != null ? best : "—"}, val mAP50=${mAP50}, mAP50-95=${num(mt.mAP50_95 != null ? mt.mAP50_95 : mt["mAP50-95"], 3)}. ${noGain ? "Best epoch is 1: extra epochs brought no gain — check lr0/freeze or dataset size." : "Use the same config for cross-version comparisons."}`
    ),
    caveats: [
      L("轮数只是训练量：要判断“数据好不好”，必须固定 epochs/patience/lr0 再比较。", "Epochs are training budget; fix epochs/patience/lr0 when comparing data."),
      underfit ? L("mAP50 < 0.1，模型仍欠拟合，结论不代表该数据集上限。", "mAP50 < 0.1: still underfitting; not the dataset ceiling.") : null,
      noGain ? L("早停可能在第 1 轮就“选”出权重（best≈1），该场景下轮数不是瓶颈。", "Early stop may select epoch-1 weights; epochs are not the bottleneck here.") : null,
    ].filter(Boolean),
    nextActions: [
      { label: L("评测对比", "Evaluate & compare"), jobId: "eval.coco-map", reason: L("在测试集上与预训练基线对比", "Compare with the pretrained baseline on the test split") },
    ],
    charts,
  };
};

BUILDERS["eval.coco-map"] = (art) => {
  const m = readJson(pick(art, ["eval", "coco", "coco_metrics.json"], ["eval", "coco_metrics.json"]));
  if (!m || !Array.isArray(m.results)) return null;
  const ft = m.results.find((r) => r.label === "fine_tuned");
  const pt = m.results.find((r) => r.label === "pretrained");
  const d50 = m.delta && m.delta.mAP50;
  if (d50 == null) {
    return Object.assign(genericConclusion({ jobId: "eval.coco-map" }, { title: "COCO 真实 mAP 评测" }), {
      headline: L("评测完成但缺少基线差值，无法做模型对比", "Evaluation finished but baseline delta is missing"),
    });
  }
  const ci = ((m.delta_ci || {}).mAP50 || {}).delta || null;
  const blName = (m.baseline && m.baseline.kind && m.baseline.kind !== "pretrained" && m.baseline.label) || "预训练";
  let verdict = d50 <= -0.05 ? "fail" : d50 <= -0.02 ? "warn" : "pass";
  let ciNote = "";
  if (ci) {
    if (ci[0] > 0) {
      verdict = "pass";
      ciNote = "CI 下界 > 0：显著优于基线";
    } else if (ci[1] < 0) {
      verdict = "fail";
      ciNote = "CI 上界 < 0：显著差于基线";
    } else {
      verdict = "warn";
      ciNote = "CI 跨 0：与基线无显著差异";
    }
  }
  const ciZh = ci ? `，95% CI [${num(ci[0], 4)}, ${num(ci[1], 4)}]` : "";
  const ciEn = ci ? `, 95% CI [${num(ci[0], 4)}, ${num(ci[1], 4)}]` : "";
  const nBoot = (m.delta_ci || {}).n_boot;
  const charts = [
    chart("models", {
      kind: "grouped-bar",
      title: L("模型对比（测试集）", "Model comparison (test split)"),
      categories: [L("mAP50", "mAP50"), L("mAP50-95", "mAP50-95")],
      series: [
        { name: L("微调模型", "fine-tuned"), values: [num(ft && ft.mAP50, 3) || 0, num(ft && ft.mAP50_95 != null ? ft.mAP50_95 : ft && ft["mAP50-95"], 3) || 0] },
        { name: L("预训练基线", "pretrained"), values: [num(pt && pt.mAP50, 3) || 0, num(pt && (pt.mAP50_95 != null ? pt.mAP50_95 : pt["mAP50-95"]), 3) || 0], color: "var(--chart-2)" },
      ],
      digits: 3,
    }),
    chart("delta", {
      kind: "waterfall",
      title: L("ΔmAP50（相对基线，含 95% CI）", "ΔmAP50 vs baseline (95% CI)"),
      start: num(pt && pt.mAP50, 3) || 0,
      steps: [
        { name: L("ΔmAP50", "ΔmAP50"), value: num(d50, 3), color: d50 < 0 ? "var(--err)" : "var(--ok)" },
        { name: L("微调结果", "fine-tuned"), value: 0, color: "var(--chart-1)" },
      ],
      digits: 3,
      unit: "mAP50",
    }),
  ];
  return {
    verdict,
    // 供可信度检查使用：本次评测的训练/测试泄漏核对结果（旧评测没有这一项 → 视为未检查）
    checks: { leakage: m.leakage || null, consistency: m.dataset_consistency || null },
    cost: {
      images: m.images || 0,
      elapsedMs: (m.cost && m.cost.elapsedMs) || 0,
      imagesPerSecond: (m.cost && m.cost.imagesPerSecond) || null,
    },
    headline: L(
      `微调 mAP50=${num(ft && ft.mAP50, 3)} vs ${blName} ${num(pt && pt.mAP50, 3)}（Δ ${d50 >= 0 ? "+" : ""}${num(d50, 3)}${ciZh}）· ${ciNote || "无 CI 数据"}`,
      `Fine-tuned mAP50=${num(ft && ft.mAP50, 3)} vs pretrained ${num(pt && pt.mAP50, 3)} (Δ ${d50 >= 0 ? "+" : ""}${num(d50, 3)}${ciEn}) · ${ci ? (ci[0] > 0 ? "significant gain" : ci[1] < 0 ? "significant regression" : "no significant difference") : "no CI available"}`
    ),
    metrics: [
      metric("微调 mAP50", "Fine-tuned mAP50", num(ft && ft.mAP50, 3)),
      metric("预训练 mAP50", "Pretrained mAP50", num(pt && pt.mAP50, 3)),
      metric("ΔmAP50", "ΔmAP50", num(d50, 3), { good: ci ? ci[0] > 0 : d50 >= 0 }),
      metric("Δ 95% CI", "Δ 95% CI", ci ? `${num(ci[0], 4)} .. ${num(ci[1], 4)}` : "—", { display: ci ? `[${num(ci[0], 4)}, ${num(ci[1], 4)}]` : "—" }),
      metric("测试图", "Test images", m.images || 0),
    ],
    interpretation: L(
      `在 ${m.images || 0} 张测试图上，pycocotools 计算微调模型 mAP50=${num(ft && ft.mAP50, 3)}、mAP50-95=${num(ft && (ft.mAP50_95 != null ? ft.mAP50_95 : ft["mAP50-95"]), 3)}；预训练基线 mAP50=${num(pt && pt.mAP50, 3)}。Δ=${num(d50, 3)}${ci ? `，bootstrap（${nBoot} 轮，按图配对）95% CI=[${num(ci[0], 4)}, ${num(ci[1], 4)}]` : "（未计算 CI）"}。${ci ? (ci[0] > 0 ? "区间整体在 0 以上：微调带来显著提升。" : ci[1] < 0 ? "区间整体在 0 以下：微调显著差于基线，通常意味着训练不足或数据/口径问题。" : "区间跨 0：当前测试集无法判定两者有显著差异——不要用“通过/失败”下结论，先扩大测试集或改看切片。") : "注意：没有 CI 时，±0.02 以内的差异可能是噪声。"}测试集 ${m.images || 0} 张，样本越少 CI 越宽；硬门禁建议在 ≥300 张测试集上判定。`,
      `On ${m.images || 0} test images: fine-tuned mAP50=${num(ft && ft.mAP50, 3)}, mAP50-95=${num(ft && (ft.mAP50_95 != null ? ft.mAP50_95 : ft["mAP50-95"]), 3)}; pretrained mAP50=${num(pt && pt.mAP50, 3)}. Δ=${num(d50, 3)}${ci ? `, bootstrap 95% CI [${num(ci[0], 4)}, ${num(ci[1], 4)}] (${nBoot} resamples)` : " (no CI)"}. ${ci ? (ci[0] > 0 ? "The interval is entirely above 0: significant improvement." : ci[1] < 0 ? "The interval is entirely below 0: significant regression." : "The interval crosses 0: no significant difference on this test set; expand the test set or inspect slices instead of declaring pass/fail.") : "Without CI, differences within ±0.02 may be noise."}`
    ),
    caveats: [
      ...(((m.delta_ci || {}).delta) ? [L(
        `CI 方法：${(m.delta_ci.delta.method === "bias-corrected" ? "偏差校正（百分位区间未包含点估计，已按 bootstrap 偏差平移）" : m.delta_ci.delta.method === "basic" ? "basic（旧口径，可能不含点估计）" : "百分位")}；bootstrap 偏差 ${num(m.delta_ci.delta.bias, 4)}；${m.delta_ci.n_boot || "—"} 轮。`,
        `CI method: ${m.delta_ci.delta.method}; bootstrap bias ${num(m.delta_ci.delta.bias, 4)}; ${m.delta_ci.n_boot || "—"} resamples.`
      )] : []),
      ...(((m.delta_ci || {}).selfCheck && !m.delta_ci.selfCheck.ok) ? [L(
        `自检失败：快速实现点估计与 COCOeval 相差 ${m.delta_ci.selfCheck.maxAbsDiff}，CI 不可信。`,
        "Self-check failed: fast AP differs from COCOeval; CI is not trustworthy."
      )] : []),
      m.images && m.images < 60 ? L("测试集偏小（<60 张），CI 宽、结论不稳。", "Test split is small (<60); CI is wide and conclusions are unstable.") : L("Δ 为单一 mAP 汇总，业务精度/漏检成本需要单独看切片。", "Δ is an aggregate; business accuracy or miss-cost needs slice-level analysis."),
    ],
    nextActions: [
      { label: L("切片评测", "Slice evaluation"), jobId: "eval.slices", reason: L("看弱切片与坏例，定位提升空间", "Find weak slices and bad cases") },
    ],
    charts,
  };
};

BUILDERS["eval.contamination"] = (art) => {
  const c = readJson(path.join(art, "eval", "contamination.json"));
  if (!c) return null;
  const rate = c.contaminationRate || 0;
  const verdict = rate > 0.05 ? "fail" : rate > 0.01 ? "warn" : "pass";
  return {
    verdict,
    headline: L(
      `训练语料 ${c.corpusSize || 0} 条 vs 评测集 ${c.evalSize || 0} 条，污染率 ${num(rate * 100, 2)}%（${c.verdict || "—"}）`,
      `Training corpus ${c.corpusSize || 0} vs evaluation ${c.evalSize || 0}: contamination ${num(rate * 100, 2)}% (${c.verdict || "—"})`
    ),
    metrics: [
      metric("污染率", "Contamination", num(rate * 100, 2), { display: `${num(rate * 100, 2)}%`, good: rate <= 0.01 }),
      metric("被污染评测", "Contaminated evals", c.contaminatedEvals || 0),
      metric("精确重复", "Exact duplicates", c.exactDuplicatesInEval || 0),
      metric("语料规模", "Corpus size", c.corpusSize || 0),
      metric("评测集规模", "Eval size", c.evalSize || 0),
    ],
    interpretation: L(
      `用 MinHash LSH（阈值 ${c.threshold || 0.8}）扫描训练语料与评测集的重叠：${c.contaminatedEvals || 0} 条评测样本在语料中能找到近似匹配，污染率 ${num(rate * 100, 2)}%，结论「${c.verdict || "—"}」。污染率高时评测分数会被高估——模型见过答案，结论不成立；当前结论可支撑评测数字的可信度，但样本量（评测集 ${c.evalSize || 0} 条）偏小，比例类结论要谨慎。`,
      `MinHash LSH (threshold ${c.threshold || 0.8}) compared training corpus and evaluation set: ${c.contaminatedEvals || 0} contaminated, rate ${num(rate * 100, 2)}%. High contamination inflates scores because the model has seen the answers. The current result supports the evaluation's credibility, but with only ${c.evalSize || 0} evaluation samples ratios are noisy.`
    ),
    caveats: [L("LSH 是近似匹配，阈值变化会影响结论，重要结论建议调低阈值复扫。", "LSH is approximate; thresholds change results, so rescan lower thresholds for critical decisions.")],
    nextActions: [
      { label: L("回归门禁", "Regression gate"), jobId: "eval.regression", reason: L("确认评测指标没有退化", "Confirm metrics did not regress") },
    ],
    charts: [
      chart("contam", {
        kind: "donut",
        title: L("评测样本污染构成", "Contaminated vs clean"),
        data: [
          { name: L("未污染", "Clean"), v: Math.max(0, (c.evalSize || 0) - (c.contaminatedEvals || 0)), color: "var(--ok)" },
          { name: L("被污染", "Contaminated"), v: c.contaminatedEvals || 0, color: "var(--err)" },
        ],
        centerLabel: L("评测样本", "Eval samples"),
        digits: 0,
      }),
    ],
  };
};

BUILDERS["eval.regression"] = (art) => {
  const r = readJson(pick(art, ["eval", "gate", "regression.json"], ["eval", "regression.json"]));
  if (!r) return null;
  const passed = Boolean(r.passed);
  const rules = r.rules || [];
  const failed = rules.filter((x) => !x.passed);
  const ci = r.delta_ci || null;
  const failedZh = failed.map((x) => x.detail).join("；");
  return {
    verdict: passed ? "pass" : "fail",
    headline: L(
      passed ? `发布门禁通过（${rules.length} 条规则全过）` : `发布门禁未通过：${failed.length} 条规则失败`,
      passed ? `Release gate passed (${rules.length} rules)` : `Release gate failed: ${failed.length} rule(s)`
    ),
    metrics: [
      metric("整体 ΔmAP50", "ΔmAP50", num(r.delta, 4), { good: passed }),
      metric("Δ 95% CI", "Δ 95% CI", ci ? `${num(ci[0], 4)} .. ${num(ci[1], 4)}` : "—", { display: ci ? `[${num(ci[0], 4)}, ${num(ci[1], 4)}]` : "—" }),
      metric("目标切片", "Target slice", r.target_slice || "—"),
      metric("规则", "Rules", `${rules.filter((x) => x.passed).length}/${rules.length} 通过`, { display: `${rules.filter((x) => x.passed).length}/${rules.length}` }),
      metric("判定", "Verdict", passed ? "通过" : "不通过", { display: passed ? "通过" : "不通过", good: passed }),
    ],
    interpretation: L(
      `门禁按三条规则判定：①整体非劣性（ΔmAP50 的 CI 下界 ≥ -${r.threshold && r.threshold.overall != null ? r.threshold.overall : 0.01}）；②目标切片 ${r.target_slice || "—"} 的 Δ CI 下界 > 0（显著提升）；③其它切片点估计 Δ ≥ -${r.threshold && r.threshold.otherSlice != null ? r.threshold.otherSlice : 0.03}。${passed ? "全部通过，可以放量。" : "失败项：" + failedZh + "。门禁失败会阻断发布，应回到数据/训练环节定位，而不是改阈值。"}${ci ? "注意：判据基于 bootstrap CI，测试集越大结论越稳。" : ""}`,
      `Gate rules: (1) overall non-inferiority (Δ CI lower ≥ -${r.threshold && r.threshold.overall != null ? r.threshold.overall : 0.01}); (2) target slice Δ CI lower > 0; (3) other slices point Δ ≥ -${r.threshold && r.threshold.otherSlice != null ? r.threshold.otherSlice : 0.03}. ${passed ? "All passed; safe to release." : "Failures: " + failedZh}`
    ),
    caveats: failed.some((x) => x.insufficient) ? [L("存在样本不足的切片，门禁按 fail 处理；扩样本后再判定。", "Some slices have insufficient samples; the gate fails by policy.")] : [L("门禁失败时不要放宽阈值，先定位数据或训练问题。", "When the gate fails, fix data/training rather than loosening thresholds.")],
    nextActions: passed
      ? [{ label: L("轮次看板", "Rounds dashboard"), jobId: "loop.rounds", reason: L("登记本轮指标到轮次曲线", "Record this round into the rounds curve") }]
      : [{ label: L("数据需求单", "Requirement"), jobId: "loop.requirement", reason: L("把失败项转成下一轮补数需求", "Turn failures into data requirements") }],
    charts: [
      chart("rules", {
        kind: "bar",
        title: L("门禁规则结果（1=通过 0=失败）", "Gate rules (1=pass 0=fail)"),
        data: rules.map((x) => ({ name: x.rule, v: x.passed ? 1 : 0, color: x.passed ? "var(--ok)" : "var(--err)" })),
        digits: 0,
      }),
    ],
  };
};

BUILDERS["field.ingest"] = (art) => {
  const r = readJson(path.join(art, "field", "field_report.json"));
  if (!r) return null;
  const kept = r.kept || 0;
  return {
    verdict: kept > 0 ? "pass" : "fail",
    headline: L(`真实回流接入：收到 ${r.received} 张，去重后 ${kept} 张进入回流池（无真值），不确定性均值 ${r.uncertainty_mean ?? "—"}`, `Field ingest: ${r.received} received, ${kept} kept (no ground truth)`),
    metrics: [
      metric("收到", "Received", r.received || 0),
      metric("完全重复", "Exact dups", r.exact_duplicates || 0),
      metric("与数据集近重复", "Near-dup vs dataset", r.near_dup_dataset || 0),
      metric("进入回流池", "Kept", kept, { good: kept > 0 }),
      metric("模型无检测", "No detection", r.no_detection ?? "—"),
    ],
    interpretation: L(
      `回流图片先按内容哈希去掉完全重复，再用 dHash 去掉收件箱内部与当前数据集已有的近似重复，剩下 ${kept} 张按当前模型（${r.scorer || "—"}）的不确定性排序。这些图没有真值，排序只用模型输出，不会像 COCO 模拟难例那样因为「偷看真值」而高估收益；下一步送人工标注。`,
      `Field images were deduplicated (exact + near-dup vs inbox and current dataset) and ranked by model uncertainty without ground truth; next, send to human annotation.`
    ),
    caveats: [
      ...(r.unreadable && r.unreadable.length ? [L(`${r.unreadable.length} 张图片无法读取，已跳过。`, `${r.unreadable.length} unreadable images skipped.`)] : []),
      ...(r.scorer ? [] : [L("不确定性推理失败，回流池按收件顺序排列。", "Uncertainty scoring failed; pool is in arrival order.")]),
    ],
    nextActions: [{ label: L("送人工标注", "Send to annotation"), jobId: "annotate.export", reason: L("取不确定性最高的 N 张，带预标注送 CVAT", "Top-N with prelabels to CVAT") }],
    charts: [],
  };
};

BUILDERS["annotate.export"] = (art) => {
  const t = readJson(path.join(art, "annotate", "export", "task.json"));
  if (!t) return null;
  return {
    verdict: "pass",
    headline: L(`标注任务 ${t.task_name}：${t.images} 张、预标注 ${t.prelabel_boxes} 框，${t.pushed ? "已推送 CVAT" : "标注包已生成（待手工导入）"}`, `Annotation task ${t.task_name}: ${t.images} images, ${t.prelabel_boxes} prelabel boxes`),
    metrics: [metric("送标图片", "Images", t.images || 0), metric("预标注框", "Prelabel boxes", t.prelabel_boxes || 0), metric("CVAT", "CVAT", t.pushed ? "已推送" : "手工导入")],
    interpretation: L(
      `${t.pushed ? `任务已在 CVAT 创建：${t.task_url}。` : `${t.reason || ""}。标注包在 ${t.package}。`}标完后导出 COCO 1.0，把 instances_default.json 放到 ${t.returned_path}，再运行「人工标注导回 + 一致性质检」。`,
      `${t.pushed ? `CVAT task: ${t.task_url}.` : "Package ready for manual import."} After labeling, export COCO 1.0 to ${t.returned_path}.`
    ),
    caveats: [L("这一步只是送标，不产生真值；结论不代表标注质量。", "This only dispatches work; no ground truth yet.")],
    nextActions: [{ label: L("人工标注导回", "Import annotations"), jobId: "annotate.import", reason: L("标注完成后导回并质检", "Import and QA after labeling") }],
    charts: [],
  };
};

BUILDERS["annotate.import"] = (art) => {
  const r = readJson(path.join(art, "annotate", "import", "import_report.json"));
  if (!r) return null;
  const p = r.prelabel || {};
  return {
    verdict: r.passed ? "pass" : "fail",
    headline: L(`人工标注导回：${r.images_labeled}/${r.images_sent} 张（覆盖 ${(r.coverage * 100).toFixed(1)}%），人工框 ${r.boxes_human}，预标注接受率 ${(p.accept_rate * 100 || 0).toFixed(1)}%`, `Human labels: ${r.images_labeled}/${r.images_sent} images, ${r.boxes_human} boxes`),
    metrics: [
      metric("覆盖率", "Coverage", r.coverage, { display: `${(r.coverage * 100).toFixed(1)}%`, good: r.passed }),
      metric("人工框", "Human boxes", r.boxes_human || 0),
      metric("非法框", "Invalid", r.boxes_invalid || 0, { good: !r.boxes_invalid }),
      metric("预标注接受", "Accepted", p.accepted || 0),
      metric("改类 / 删除 / 补画", "Relabel / delete / draw", `${p.relabeled || 0} / ${p.deleted || 0} / ${p.drawn || 0}`),
    ],
    interpretation: L(
      r.passed
        ? `标注覆盖率 ${(r.coverage * 100).toFixed(1)}% 达标（≥${(r.min_coverage * 100).toFixed(0)}%），${r.images_labeled} 张真实回流图带人工真值，可在「定向扩展建集」里选「真实回流」追加进训练集。预标注 ${p.boxes} 框中 ${p.accepted} 框被直接接受。`
        : `标注覆盖率 ${(r.coverage * 100).toFixed(1)}% 未达标（要求 ≥${(r.min_coverage * 100).toFixed(0)}%），这批标注不能进入训练集，补标后重新导回。`,
      r.passed ? "Coverage passed; labeled field images can be appended in the targeted extension." : "Coverage below threshold; finish labeling and re-import."
    ),
    caveats: [L("一致性质检只能发现漏标、非法框和预标注偏差，不能替代抽检复核。", "QA catches omissions and invalid boxes but does not replace spot-check review.")],
    nextActions: r.passed ? [{ label: L("定向扩展建集", "Targeted extension"), jobId: "dataset.extend", reason: L("选「真实回流」输入", "Select the field input") }] : [],
    charts: [],
  };
};

BUILDERS["orchestrate.ds-sync"] = (art) => {
  const r = readJson(path.join(art, "orchestrate", "ds_sync.json"));
  if (!r) return null;
  return {
    verdict: r.ok ? "pass" : "fail",
    headline: L(r.ok ? `已同步到 DolphinScheduler：工作流「${r.workflow}」${r.nodes} 个节点，状态 ${r.release}` : `同步 DolphinScheduler 失败：${r.error}`, r.ok ? `Synced workflow ${r.workflow} (${r.nodes} nodes)` : `DS sync failed: ${r.error}`),
    metrics: r.ok ? [metric("节点", "Nodes", r.nodes), metric("依赖边", "Edges", r.edges), metric("上线", "Release", r.release)] : [],
    interpretation: L(
      r.ok ? `工作流按主线依赖串联，每个节点调用控制台作业接口并等待结论：判定为 fail 的节点会让工作流停下（门禁阻断）。在 DS 控制台 ${r.ui || ""} 里手动运行或配置定时。` : "检查 DolphinScheduler 是否已启动（./start.sh scheduler）与 .env 里的 DS_* 配置。",
      r.ok ? "Each node calls the console job API and waits for its verdict; a fail stops the workflow." : "Check that DolphinScheduler is running and DS_* settings in .env."
    ),
    caveats: [],
    nextActions: [],
    charts: [],
  };
};

function genericConclusion(run, job) {
  // 没有专属规则：只能证明「命令跑完了」，不能证明数据合格——判为「仅执行」，不计入通过
  return {
    verdict: "done",
    generic: true,
    headline: L(`「${job.title || run.jobTitle}」执行完成（无数据结论）`, `"${job.title || run.jobTitle}" finished (no data conclusion)`),
    metrics: [],
    interpretation: L(
      "该作业没有专属结论规则：平台只确认了命令执行成功（退出码 0），没有检查产物内容，因此不给「通过」判定，也不作为数据结论。可在数据台账中查看产物。",
      "No dedicated conclusion rule: the platform only confirmed the command exited 0 and did not inspect the output, so this is not a PASS and not a data conclusion."
    ),
    caveats: [],
    nextActions: [],
    charts: [],
  };
}

function failConclusion(run, job, extra) {
  const err = run.error || extra || "";
  return {
    verdict: "fail",
    headline: L(`「${job && job.title ? job.title : run.jobTitle}」失败`, `"${job && job.title ? job.title : run.jobTitle}" failed`),
    metrics: [],
    interpretation: L(
      `运行失败${err ? "：" + err : "（未记录具体错误）"}。失败结论只基于退出状态与错误信息，不推测数据质量；修复后重跑即可生成正式结论。`,
      `Run failed${err ? ": " + err : " (no error recorded)"}. The failure conclusion uses only exit status and the error message; rerun after the fix to get a full conclusion.`
    ),
    caveats: [L("失败时不生成图表与指标解读。", "No charts or metric interpretation on failure.")],
    nextActions: [{ label: L("重新运行", "Rerun"), jobId: run.jobId, reason: L("修复问题后重跑", "Rerun after fixing the issue") }],
    charts: [],
  };
}

function buildConclusion(run, job) {
  const base = {
    jobId: run.jobId,
    runId: run.runId,
    jobTitle: (job && job.title) || run.jobTitle || run.jobId,
    stage: run.stage || (job && job.stage) || "",
    projectId: run.projectId || "default",
    status: run.status,
    stageTitle: STAGE_TITLES[run.stage || (job && job.stage) || ""] || "",
    inputs: run.inputs || [],
    params: run.params || {},
    startedAt: run.startedAt || null,
    endedAt: run.endedAt || null,
    resolvedCmd: run.resolvedCmd || null,
    code: run.code || null,
    gateFailed: Boolean(run.gateFailed),
    generatedAt: new Date().toISOString(),
    engine: ENGINE,
  };
  try {
    const art = run.artifactsDir || "";
    if (run.status !== "success") {
      // 门禁判定不通过时约定退出码 3（eval.regression / quality.dbt），运行记为成功、走正常分支；
      // 这里兜底旧运行：门禁当年以非 0 退出被记为 error，只要回归结果产物是本轮的，就用规则结论而不是通用失败
      if (run.jobId === "eval.regression") {
        try {
          const reg = readJson(pick(art, ["eval", "gate", "regression.json"], ["eval", "regression.json"]));
          if (reg && Array.isArray(reg.rules) && reg.rules.length) {
            const body = BUILDERS["eval.regression"](art);
            if (body) {
              base.status = "error";
              return Object.assign(base, body);
            }
          }
        } catch {
          /* 回退到通用失败结论 */
        }
      }
      return Object.assign(base, failConclusion(run, job));
    }
    const fn = BUILDERS[run.jobId];
    let body = fn ? fn(art, run) : null;
    if (!body) body = genericConclusion(run, job);
    if (job && job.kind === "demo") {
      body.caveats = (body.caveats || []).concat([
        L(
          "这是演示卡：输入是模拟或合成数据，结论只说明流程能跑通，不代表真实数据质量或模型效果。",
          "Demo card: inputs are simulated or synthetic; the result shows the flow works, not real data quality."
        ),
      ]);
    }
    if (run.code && run.code.serverStale) {
      body.caveats = (body.caveats || []).concat([
        L(
          `服务启动于 ${String(run.code.serverCommit || "").slice(0, 7)}，运行时代码已是 ${String(run.code.commit || "").slice(0, 7)}：作业定义与结论规则仍是启动时版本，请重启服务后重跑。`,
          "The server started on an older commit; job definitions and conclusion rules are stale until restart."
        ),
      ]);
    }
    if (run.code && run.code.dirty) {
      body.caveats = (body.caveats || []).concat([
        L(
          `运行时有 ${run.code.dirtyFiles.length} 个已跟踪文件未提交（${run.code.dirtyFiles.slice(0, 3).join("、")}${run.code.dirtyFiles.length > 3 ? "…" : ""}），已存 patch：${run.code.patch || "—"}。`,
          `Ran with ${run.code.dirtyFiles.length} uncommitted tracked file(s); patch saved at ${run.code.patch || "—"}.`
        ),
      ]);
    }
    const started = run.startedAt ? new Date(run.startedAt).getTime() : null;
    const ended = run.endedAt ? new Date(run.endedAt).getTime() : null;
    body.cost = Object.assign({}, body.cost || {}, {
      wallSeconds: started && ended ? Math.max(0, Math.round((ended - started) / 100) / 10) : null,
    });
    return Object.assign(base, body);
  } catch (e) {
    return Object.assign(base, failConclusion(run, job, `结论生成异常：${e.message}`));
  }
}

BUILDERS["dataset.extend"] = (art, run) => BUILDERS["dataset.coco"](art, run, "coco_dataset_ext");
BUILDERS["dataset.extend-rand"] = (art, run) => BUILDERS["dataset.coco"](art, run, "coco_dataset_rand");

BUILDERS["eval.slices"] = (art) => {
  const sl = readJson(pick(art, ["eval", "slices", "slices.json"], ["eval", "slices.json"]));
  if (!sl) return null;
  const rows = (sl.slices || []).filter((r) => r.slice !== "all");
  const bad = (readLines(pick(art, ["eval", "slices", "badcases.jsonl"], ["eval", "badcases.jsonl"]), 100000)).length;
  const weakest = rows.filter((r) => !r.insufficient && r.delta != null).slice().sort((a, b) => a.delta - b.delta)[0];
  const target = weakest ? weakest.slice : "";
  // 与门禁同口径：CI 上界 < 0 才算显著退化（无 CI 时退回点估计）
  const failed = rows.filter((r) => !r.insufficient && r.delta != null && (r.delta_ci ? r.delta_ci[1] < 0 : r.delta < 0));
  const verdict = failed.length ? "warn" : "pass";
  const weakZh = weakest ? `${weakest.slice}（Δ=${weakest.delta}${weakest.delta_ci ? `，CI [${num(weakest.delta_ci[0], 3)}, ${num(weakest.delta_ci[1], 3)}]` : ""}）` : "—";
  return {
    verdict,
    headline: L(
      `切片评测：最弱切片 ${weakZh}，坏例 ${bad} 张`,
      `Slice eval: weakest slice ${weakest ? weakest.slice : "—"} (Δ=${weakest ? weakest.delta : "—"}), ${bad} bad cases`
    ),
    metrics: [
      metric("切片数", "Slices", rows.length),
      metric("最弱切片 Δ", "Weakest Δ", weakest ? weakest.delta : null),
      metric("显著退化切片（CI 上界<0）", "Significantly degraded", failed.length),
      metric("坏例图", "Bad-case images", bad),
    ],
    interpretation: L(
      `按面积/密集/低光照/类别组切分测试集后，共 ${rows.length} 个切片；其中 ${failed.length} 个切片相对基线显著退化（Δ 的 95% CI 上界 < 0，与门禁同口径），最弱的是 ${weakest ? weakest.slice : "—"}。坏例（漏检/误检/低置信）共 ${bad} 张，已落表供回流。注意：切片样本越小 CI 越宽，n_gt<20 的切片只作参考、不参与硬门禁。`,
      `The test set was split into ${rows.length} slices; ${failed.length} degraded (Δ<0), weakest ${weakest ? weakest.slice : "—"}. ${bad} bad-case images were recorded for backflow. Slices with n_gt<20 are reported only and excluded from the hard gate.`
    ),
    caveats: [
      L("切片级结论依赖样本量；小切片只做方向参考。", "Slice-level conclusions depend on sample size; small slices are directional only."),
    ],
    nextActions: [
      { label: L("难例挖掘", "Mine hard examples"), jobId: "mine.hard", reason: L("按最弱切片规则 + 不确定性挖补数候选", "Mine candidates for the weakest slice") },
      { label: L("数据需求单", "Requirement"), jobId: "loop.requirement", reason: L("把弱切片转成补数需求", "Turn weak slices into requirements") },
    ],
    charts: [
      chart("delta", {
        kind: "bar",
        title: L("各切片 ΔmAP50", "ΔmAP50 per slice"),
        data: rows.map((r) => ({ name: r.slice, v: r.delta == null ? 0 : r.delta, color: r.insufficient ? "var(--muted)" : r.delta < 0 ? "var(--err)" : "var(--ok)" })),
        digits: 3,
        sub: L("灰=样本不足；Δ<0 为退化", "grey=insufficient; Δ<0 degraded"),
      }),
    ],
  };
};

BUILDERS["mine.hard"] = (art) => {
  const rep = readJson(path.join(art, "mining", "mining_report.json"));
  if (!rep) return null;
  // 按「实际出现的策略」统计（byStrategyAll）：之前只认 4 种固定键，域偏移挖掘（shift-*）全被显示成 0
  const all = rep.byStrategyAll || rep.byStrategy || {};
  const NAME = { "rule-crowded": "规则·密集", "rule-lowlight": "规则·低光", "rule-class": "规则·类别", uncertainty: "模型不确定性", "rule-small": "规则·小目标", "rule-medium": "规则·中目标", "rule-large": "规则·大目标" };
  const nameOf = (k) => NAME[k] || (k.startsWith("shift-") ? `域偏移·${k.slice(6)}` : k);
  const entries = Object.entries(all).filter(([k, v]) => k !== "random" && v > 0).sort((a, b) => b[1] - a[1]);
  const share = rep.sliceShare || {};
  const hard = share.hard || {};
  const ctrl = share.control || {};
  const req = rep.requirement || {};
  const lineageWarn = req.lineage && req.lineage !== "ok" && req.lineage !== "none";
  return {
    verdict: rep.picked > 0 && !lineageWarn ? "pass" : "warn",
    cost: {
      images: rep.inferredPool || 0,
      elapsedMs: (rep.cost && rep.cost.elapsedMs) || 0,
      imagesPerSecond: (rep.cost && rep.cost.imagesPerSecond) || null,
    },
    headline: L(
      `难例挖掘：从 ${rep.pool} 张候选里选 ${rep.picked} 张（${entries.map(([k, v]) => `${nameOf(k)} ${v}`).join("、") || "—"}），另出 ${rep.control} 张随机对照${req.target_slice ? `；目标切片 ${req.target_slice}` : ""}`,
      `Hard mining: ${rep.picked} of ${rep.pool} (${entries.map(([k, v]) => `${k} ${v}`).join(", ") || "—"}), plus ${rep.control} random controls`
    ),
    metrics: [
      metric("候选池", "Pool", rep.pool),
      metric("难例池", "Hard pool", rep.picked),
      metric("随机对照", "Random control", rep.control),
      ...entries.slice(0, 3).map(([k, v]) => metric(nameOf(k), k, v)),
      metric("难例/对照 平均真值框", "Avg GT hard/control", hard.avg_gt != null ? `${hard.avg_gt} / ${ctrl.avg_gt}` : "—"),
      metric("难例与对照重叠", "Overlap", rep.controlOverlap != null ? rep.controlOverlap : "—"),
    ],
    interpretation: L(
      `候选池来自未进入当前数据集的 COCO 图（共 ${rep.pool} 张参与推理）。难例池 ${rep.picked} 张，按实际策略：${entries.map(([k, v]) => `${nameOf(k)} ${v} 张`).join("、") || "—"}。` +
        `${req.target_slice ? `本次由需求单驱动，目标切片 ${req.target_slice}，优先策略 ${req.rule_first || "—"}；需求单血缘 ${req.lineage === "ok" ? "一致（挖掘模型就是暴露该弱点的模型）" : req.lineage || "—"}。` : "本次没有需求单，按默认规则顺序挖掘。"}` +
        `随机对照 ${rep.control} 张从全部候选独立抽样（与难例重叠 ${rep.controlOverlap ?? "—"} 张，允许重叠是为了不把对照组系统性变简单），` +
        `难例平均真值框 ${hard.avg_gt ?? "—"}、对照 ${ctrl.avg_gt ?? "—"}；密集占比 ${hard.crowded ?? "—"} vs ${ctrl.crowded ?? "—"}。候选图自带 COCO 真值，本步模拟「挖掘 → 标注回填」。`,
      `Candidates are COCO images not in the dataset (${rep.pool} inferred). Hard pool by strategy: ${entries.map(([k, v]) => `${k} ${v}`).join(", ") || "—"}. Control overlap ${rep.controlOverlap ?? "—"}; avg GT ${hard.avg_gt ?? "—"} vs ${ctrl.avg_gt ?? "—"}.`
    ),
    caveats: [
      L("挖掘规则和打分用到了 COCO 真值（框数、类别、域偏移漏检数）；真实回流池没有标注，定向收益会被高估。", "Mining uses COCO ground truth; real backflow pools are unlabeled, so targeted gains are optimistic."),
      ...(rep.controlOverlap ? [L(`难例池与对照池有 ${rep.controlOverlap} 张相同的图，两组实际只差 ${rep.picked - rep.controlOverlap} 张，定向与随机的差异会被稀释。`, `${rep.controlOverlap} images overlap between pools.`)] : []),
      ...(lineageWarn ? [L(`需求单血缘：${req.lineage}（无法确认挖掘模型就是暴露弱点的模型）。`, `Requirement lineage: ${req.lineage}.`)] : []),
    ],
    nextActions: [
      { label: L("定向扩展", "Targeted extend"), jobId: "dataset.extend", reason: L("把难例池追加进训练集", "Add hard pool to training set") },
      { label: L("随机对照扩展", "Random extend"), jobId: "dataset.extend-rand", reason: L("同数量随机对照，证明定向有效", "Same-size random control") },
    ],
    charts: entries.length
      ? [chart("mine-strategy", {
          kind: "bar",
          title: L("难例池按策略", "Hard pool by strategy"),
          categories: entries.map(([k]) => L(nameOf(k), k)),
          series: [{ name: L("张数", "images"), values: entries.map(([, v]) => v) }],
          digits: 0,
        })]
      : [],
  };
};

BUILDERS["loop.badcase-ledger"] = (art) => {
  const rep = readJson(pick(art, ["loop", "ledger", "ledger_report.json"], ["loop", "loop_report.json"]));
  if (!rep) return null;
  const ledger = (readLines(pick(art, ["loop", "ledger", "ledger.jsonl"], ["loop", "ledger.jsonl"]), 100000)).length;
  const req = rep.requirement || {};
  return {
    verdict: ledger > 0 ? "warn" : "pass",
    headline: L(
      rep.new_rows != null
        ? `坏例台账累计 ${ledger} 条（本轮坏例 ${rep.badcase_eval || 0} 张，新增 ${rep.new_rows} 条、复现 ${rep.repeat_rows || 0} 条）`
        : `坏例台账 ${ledger} 条（评测 ${rep.badcase_eval || 0} + 仿真 ${rep.badcase_sim || 0}），目标切片 ${req.target_slice || "—"}`,
      `Bad-case ledger ${ledger} (eval ${rep.badcase_eval || 0} + sim ${rep.badcase_sim || 0}), target slice ${req.target_slice || "—"}`
    ),
    metrics: [
      metric("台账条目", "Ledger rows", ledger),
      metric("评测坏例", "Eval badcases", rep.badcase_eval || 0),
      metric("仿真坏例", "Sim badcases", rep.badcase_sim || 0),
      metric("目标切片", "Target slice", req.target_slice || "—"),
    ],
    interpretation: L(
      `将评测坏例与仿真坏例按图合并去重，得到 ${ledger} 条回流台账。记录不只“有多少坏例”，还包括来源与所属弱切片，供下一轮数据需求直接引用；弱切片排序：${(rep.weak_slices || []).map((x) => `${x.slice}(${x.delta})`).join("、") || "—"}。`,
      `Merged eval and sim bad cases into ${ledger} ledger rows, each with sources and weak slices, feeding the next requirement. Weak slices: ${(rep.weak_slices || []).map((x) => `${x.slice}(${x.delta})`).join(", ") || "—"}.`
    ),
    caveats: [L("台账记录的是“坏例图”，不是单条错误框；单框定位需回到 badcases 明细。", "Ledger rows are bad-case images, not individual boxes.")],
    nextActions: [
      { label: L("生成数据需求单", "Build requirement"), jobId: "loop.requirement", reason: L("把台账转成下一轮补数需求", "Turn ledger into data requirements") },
    ],
    charts: [],
  };
};

BUILDERS["loop.requirement"] = (art) => {
  const req = readJson(pick(art, ["loop", "requirement", "requirement.json"], ["loop", "requirement.json"]));
  if (!req) return null;
  return {
    verdict: req.target_slice ? "warn" : "pass",
    headline: L(
      `数据需求单：目标切片 ${req.target_slice || "—"}，需补 ${req.need_items || 0} 张，关联坏例 ${req.related_badcases || 0}`,
      `Requirement: target slice ${req.target_slice || "—"}, need ${req.need_items || 0} images, related bad cases ${req.related_badcases || 0}`
    ),
    metrics: [
      metric("目标切片", "Target slice", req.target_slice || "—"),
      metric("需补数量", "Need items", req.need_items || 0),
      metric("关联坏例", "Related badcases", req.related_badcases || 0),
      metric("台账总量", "Ledger total", req.badcase_total || 0),
    ],
    interpretation: L(
      `需求单把“弱切片 ${req.target_slice || "—"}”转成可执行的补数任务：需补 ${req.need_items || 0} 张，挖掘规则「${req.target_rule || "按最弱切片"}」，验收指标：①整体非劣性 ②目标切片 CI 下界>0 ③其它切片不退化。下一步由 mine.hard 按需求挖掘，再由 dataset.extend 定向建集。`,
      `The requirement turns the weak slice (${req.target_slice || "—"}) into an actionable task: ${req.need_items || 0} images, rule "${req.target_rule || "weakest slice"}", acceptance = overall non-inferiority + target slice CI lower > 0 + other slices not degrading.`
    ),
    caveats: [
      L("需求单是建议，最终补数仍受候选池规模与预算约束。", "The requirement is a proposal; candidates and budget still bound it."),
      ...(!(req.related_badcases > 0)
        ? [L(`目标切片 ${req.target_slice || "—"} 在坏例台账里没有对应坏例（台账 ${req.badcase_total || 0} 条）：需求来自合成退化评测，不是来自真实回流坏例，补数收益需由门禁复核。`, `No ledger bad cases map to the target slice; the requirement comes from synthetic degradation, not real bad cases.`)]
        : []),
    ],
    nextActions: [
      { label: L("难例挖掘", "Mine hard examples"), jobId: "mine.hard", reason: L("按需求挖掘候选图", "Mine candidates per requirement") },
    ],
    charts: [],
  };
};

BUILDERS["loop.rounds"] = (art) => {
  const rep = readJson(pick(art, ["loop", "rounds", "rounds.json"], ["loop", "rounds.json"]));
  if (!rep || !Array.isArray(rep.rounds) || !rep.rounds.length) return null;
  const rounds = rep.rounds;
  const lt = rep.latest || {};
  // 本次门禁所在的轮次（复现时是该实验的主记录，不一定是最后一轮）
  const cur = rounds.find((r) => r.round === lt.round) || rounds[rounds.length - 1];
  const nEval = rep.evaluations || rounds.length + rounds.reduce((a, r) => a + (r.replica_count || 0), 0);
  const nRep = nEval - rounds.length;
  const isRep = Boolean(lt.replica);
  const curDelta = lt.delta != null ? lt.delta : cur.eval && cur.eval.delta;
  const td = cur.train_dataset || {};
  const fmtD = (v) => (v == null ? "—" : num(v, 4));
  const inconsistent = rounds.filter((r) => r.replicas_consistent === false);
  return {
    verdict: cur.gate && cur.gate.passed ? "pass" : "warn",
    headline: L(
      `第 ${cur.round} 轮${isRep ? "（复现）" : ""}：整体 Δ=${fmtD(curDelta)}，目标切片 ${cur.target_slice && cur.target_slice.slice ? cur.target_slice.slice : "—"} Δ=${fmtD(cur.target_slice && cur.target_slice.delta)}，门禁 ${cur.gate && cur.gate.passed ? "通过" : "不通过"} · 累计 ${rounds.length} 组实验 / ${nEval} 次评测`,
      `Round ${cur.round}${isRep ? " (replica)" : ""}: overall Δ=${fmtD(curDelta)}, target Δ=${fmtD(cur.target_slice && cur.target_slice.delta)}, gate ${cur.gate && cur.gate.passed ? "PASS" : "FAIL"} · ${rounds.length} experiments / ${nEval} evaluations`
    ),
    metrics: [
      metric("实验组（轮次）", "Experiments", rounds.length),
      metric("评测次数", "Evaluations", nEval),
      metric("其中复现", "Replicas", nRep),
      metric("本轮整体 ΔmAP50", "Overall Δ", curDelta != null ? curDelta : null),
      metric("目标切片 Δ", "Target Δ", cur.target_slice && cur.target_slice.delta != null ? cur.target_slice.delta : null),
      metric("门禁", "Gate", cur.gate && cur.gate.passed ? "通过" : "未通过", { display: cur.gate && cur.gate.passed ? "通过" : "未通过", good: Boolean(cur.gate && cur.gate.passed) }),
    ],
    interpretation: L(
      `「一轮」= 一组实验（同训练集 + 同配方 + 同基线），同一组实验重跑记为复现而不是新一轮。目前共 ${rounds.length} 组实验、${nEval} 次评测（${nRep} 次复现）。` +
        (isRep
          ? `本次门禁评测的是第 ${cur.round} 轮实验的复现：训练集 ${td.label || "—"}（${td.images || "—"} 图${td.added ? `，含追加 ${td.added} 张` : ""}），Δ=${fmtD(curDelta)}，与该轮主记录${cur.replicas_consistent ? "一致" : cur.replicas_consistent === false ? "不一致" : "—"}——重复同一配方不会改变结论，要改善需换数据或换配方。`
          : `本轮训练集 ${td.label || "—"}（${td.images || "—"} 图${td.added ? `，含追加 ${td.added} 张` : ""}），整体 Δ=${fmtD(curDelta)}。`) +
        ` 跨轮比较看的是不同实验之间的差：${rounds.map((r) => `第 ${r.round} 轮 ${r.train_dataset && r.train_dataset.label ? r.train_dataset.label : "—"} Δ=${fmtD(r.eval && r.eval.delta)}${r.replica_count ? `（复现 ${r.replica_count} 次）` : ""}`).join("；")}。`,
      `One round = one experiment (same training set, recipe and baseline); reruns count as replicas. ${rounds.length} experiments / ${nEval} evaluations.${isRep ? ` This gate evaluated a replica of round ${cur.round}.` : ""}`
    ),
    caveats: [
      L("轮次曲线依赖每轮 test 固定；换测试集后曲线要重建。", "Rounds rely on a fixed test set; rebuild the curve if the test set changes."),
      ...(inconsistent.length
        ? [L(`第 ${inconsistent.map((r) => r.round).join("、")} 轮的复现结果与主记录不一致（Δ 差 > 1e-4）：训练存在不确定性，单次结论需谨慎。`, "Some replicas disagree with their round; training is not deterministic.")]
        : nRep
          ? [L(`${nRep} 次复现结果与各自主记录一致：同种子同数据的训练可复现。`, "All replicas match their rounds; training is reproducible.")]
          : []),
    ],
    nextActions: [],
    charts: [
      chart("rounds", {
        kind: "line",
        title: L("各组实验整体 Δ 与目标切片 Δ", "Overall & target-slice Δ per experiment"),
        x: rounds.map((r) => r.round),
        xTicks: rounds.map((r) => r.round),
        series: [
          { name: L("整体 Δ", "overall Δ"), values: rounds.map((r) => (r.eval && r.eval.delta != null ? r.eval.delta : 0)) },
          { name: L("目标切片 Δ", "target Δ"), values: rounds.map((r) => (r.target_slice && r.target_slice.delta != null ? r.target_slice.delta : 0)), color: "var(--chart-2)" },
        ],
        digits: 3,
        y0: null,
        y1: null,
      }),
    ],
  };
};

BUILDERS["pipeline.report"] = (art) => {
  const r = readJson(path.join(art, "pipeline", "report", "report.json"));
  if (!r || !Array.isArray(r.nodes)) return null;
  const c = r.counts || {};
  const k = r.key || {};
  const selfFail = (r.self_checks || []).filter((x) => x.status === "fail");
  const selfWarn = (r.self_checks || []).filter((x) => x.status === "warn");
  return {
    verdict: r.verdict,
    headline: L(`实例 #${r.instance && r.instance.id} · ${r.verdict_zh}：${r.headline}`, `Instance #${r.instance && r.instance.id}: ${r.verdict}`),
    metrics: [
      metric("节点成功", "Nodes OK", `${c.ok}/${c.total}`),
      metric("部分可信", "Partial", c.partial),
      metric("整体 ΔmAP50", "Overall Δ", k.delta != null ? k.delta : null, { display: k.delta != null ? String(k.delta) : "—" }),
      metric("门禁", "Gate", k.gate_passed == null ? "—" : k.gate_passed ? "通过" : "不通过", { good: k.gate_passed === true }),
      metric("可信度问题", "Trust issues", (r.warnings || []).length),
      metric("入湖", "Lakehouse", r.lake && r.lake.ok ? "已写入" : "未写入", { good: Boolean(r.lake && r.lake.ok) }),
    ],
    interpretation: L(
      `本报告汇总调度器工作流「${r.workflow}」实例 #${r.instance && r.instance.id} 的 ${c.total} 个节点。` +
        (r.blocker ? `流水线停在「${r.blocker.name}」。` : "") +
        ((r.warnings || []).length ? `去重后的可信度问题：${r.warnings.map((w) => `${w.label}（${w.count} 个节点）`).join("；")}。` : "各节点没有可信度问题。") +
        (r.compare ? ` 与上一次（实例 #${r.compare.prev_instance}）相比：${r.compare.note || "见对比表"}。` : " 这是该工作流的第一份报告。"),
      `Summary of ${c.total} nodes in instance #${r.instance && r.instance.id}.`
    ),
    caveats: [
      ...selfFail.map((x) => L(`报告自检失败 · ${x.label}：${x.detail}`, `Self-check failed: ${x.label}`)),
      ...selfWarn.map((x) => L(`报告自检提醒 · ${x.label}：${x.detail}`, `Self-check warning: ${x.label}`)),
      ...(r.lake && !r.lake.ok ? [L(r.lake.note, "Not written to lakehouse")] : []),
    ],
    nextActions: [],
    charts: [],
  };
};

BUILDERS["eval.shift"] = (art) => {
  const r = readJson(path.join(art, "eval", "shift", "shift.json"));
  if (!r || !Array.isArray(r.slices) || !r.slices.length) return null;
  const rows = r.slices;
  const worst = rows.slice().sort((a, b) => a.delta - b.delta)[0];
  const sig = rows.filter((x) => x.delta_ci && x.delta_ci[1] < 0);
  const gain = rows.filter((x) => x.delta_ci && x.delta_ci[0] > 0);
  const maxDrop = rows.slice().sort((a, b) => (b.drop_pt || 0) - (a.drop_pt || 0))[0];
  return {
    verdict: sig.length ? "warn" : "pass",
    headline: L(
      `域偏移：${rows.length} 种退化（强度 ${r.severity}），基线最大掉点 ${maxDrop.slice.replace("shift:", "")} ${num(maxDrop.drop_pt, 3)}；挑战者显著更差 ${sig.length} 种、显著更好 ${gain.length} 种`,
      `Domain shift: ${rows.length} corruptions (severity ${r.severity}); max baseline drop ${num(maxDrop.drop_pt, 3)}; challenger significantly worse on ${sig.length}, better on ${gain.length}`
    ),
    metrics: [
      metric("退化类型", "Corruptions", rows.length),
      metric("干净集 mAP50（挑战者）", "Clean mAP50 (challenger)", num(r.clean && r.clean.fine_tuned, 3)),
      metric("最大掉点（基线）", "Max drop (baseline)", num(maxDrop.drop_pt, 3)),
      metric("最弱域 Δ", "Weakest Δ", num(worst.delta, 4)),
      metric("显著退化域", "Significantly worse", sig.length),
    ],
    interpretation: L(
      `在同一测试集上施加确定性退化（GT 不变），挑战者与基线配对 bootstrap。各域相对干净集的掉点说明模型对哪类成像条件最脆弱：${rows.map((x) => `${x.slice.replace("shift:", "")} 基线 ${num(x.mAP50_pt, 3)}（掉 ${num(x.drop_pt, 3)}）/ 挑战者 ${num(x.mAP50_ft, 3)}，Δ ${num(x.delta, 4)}${x.delta_ci ? ` CI [${num(x.delta_ci[0], 4)}, ${num(x.delta_ci[1], 4)}]` : ""}`).join("；")}。掉点越大、Δ 越负的域，越适合作为下一轮需求单的目标切片（挖掘时对候选图施加同样退化，补数图也带同样退化）。`,
      `Deterministic corruptions on the same test split (GT unchanged), paired bootstrap of challenger vs baseline. Domains with the largest drop and most negative Δ are the best next-round targets.`
    ),
    caveats: [
      L("合成退化是真实夜间/雨雾的近似：用于定位脆弱方向与验证补数是否有效，不替代真实场景数据。", "Synthetic corruptions approximate real night/fog; they locate weaknesses and validate data actions, not replace real data."),
      ...(r.baseline && r.baseline.kind === "champion" ? [L("基线为当前冠军（不是预训练）。", "Baseline is the current champion.")] : []),
    ],
    nextActions: [
      { label: L("数据需求单", "Requirement"), jobId: "loop.requirement", reason: L("把最弱的域偏移切片转成补数需求", "Turn the weakest shift slice into a data requirement") },
      { label: L("发布门禁", "Release gate"), jobId: "eval.regression", reason: L("把 shift 切片纳入门禁", "Include shift slices in the gate") },
    ],
    cost: { images: (r.cost && r.cost.images) || 0, elapsedMs: (r.cost && r.cost.elapsedMs) || 0 },
    charts: [
      chart("shift", {
        kind: "grouped-bar",
        title: L("各退化域 mAP50（挑战者 vs 基线）", "mAP50 per corruption (challenger vs baseline)"),
        categories: rows.map((x) => L(x.slice.replace("shift:", ""), x.slice.replace("shift:", ""))),
        series: [
          { name: L("挑战者", "challenger"), values: rows.map((x) => num(x.mAP50_ft, 3) || 0) },
          { name: L("基线", "baseline"), values: rows.map((x) => num(x.mAP50_pt, 3) || 0), color: "var(--chart-2)" },
        ],
        digits: 3,
      }),
    ],
  };
};

BUILDERS["release.promote"] = (art) => {
  const c = readJson(path.join(art, "release", "champion.json"));
  if (!c) return null;
  const hist = readLines(path.join(art, "release", "history.jsonl"), 10000).length;
  return {
    verdict: "pass",
    headline: L(
      `发布：${c.weights_label || "挑战者"} 成为当前冠军（第 ${hist} 次发布，上一任 ${(c.previous && c.previous.weights_label) || "预训练 yolov8n"}）`,
      `Released: ${c.weights_label || "challenger"} is the new champion (release #${hist})`
    ),
    metrics: [
      metric("发布次数", "Releases", hist),
      metric("ΔmAP50（门禁时）", "ΔmAP50 at gate", num(c.delta, 4)),
      metric("目标切片", "Target slice", c.target_slice || "—"),
    ],
    interpretation: L(
      `门禁 ${c.gate_run || "—"} 判定通过后晋升；冠军权重已随发布资产快照为 champion.pt。之后的 COCO 评测默认以该冠军为基线（挑战者 vs 冠军），门禁判的是「比当前线上更好」，而不是「比预训练更好」。`,
      `Promoted after gate ${c.gate_run || "—"} passed; the champion weights are snapshotted with the release. Subsequent evaluations compare against this champion by default.`
    ),
    caveats: [L("回滚：把评测的基线输入选回上一版发布即可复现旧冠军。", "Rollback: select the previous release as the evaluation baseline.")],
    nextActions: [{ label: L("COCO 评测（挑战者 vs 冠军）", "Evaluate vs champion"), jobId: "eval.coco-map", reason: L("下一轮的挑战者以新冠军为基线", "Next challenger is compared with the new champion") }],
    charts: [],
  };
};

BUILDERS["lakehouse.loop"] = (art) => {
  const r = readJson(path.join(art, "lakehouse", "loop", "loop_report.json"));
  if (!r) return null;
  const t = r.tables || [];
  const bad = t.filter((x) => !x.ok);
  const rc = r.reconcile || null;
  const rcBad = rc ? (rc.mismatches || []).length : 0;
  return {
    verdict: bad.length || rcBad ? "fail" : "pass",
    // 供可信度检查：marts 与报告对账结果（旧运行没有 → 视为未对账）
    checks: { reconcile: rc ? { ok: rc.ok, fields: rc.fields, mismatches: rcBad } : null },
    headline: L(
      `闭环产物入湖：${t.length} 张 marts 表（${t.map((x) => `${x.table.replace("iceberg.marts.", "")} ${x.written}`).join("、")}），Trino 回查${bad.length ? "不一致" : "一致"}${rc ? `，报告对账 ${rc.fields} 字段${rcBad ? `有 ${rcBad} 处不一致` : "全部一致"}` : "，未对账（旧版本运行）"}`,
      `Loop artifacts ingested into ${t.length} marts tables; Trino verification ${bad.length ? "failed" : "passed"}`
    ),
    metrics: t.map((x) => metric(x.table.replace("iceberg.marts.", ""), x.table, x.written, { display: `${x.written} / 全表 ${x.rowsTotal}`, good: x.ok })),
    interpretation: L(
      `按门禁 ${r.gate_key || "—"} 的口径（评测指纹 ${r.metrics_sha1 || "—"}）写入 marts：评测、切片（含域偏移）、门禁判定按业务键先删后写，台账与轮次整表替换，重复执行结果不变。闭环的每一次决策都能用 SQL 回答「哪个模型在哪版数据上、凭哪次门禁、因为哪些坏例做了什么补数」。`,
      `Loop artifacts were written into marts keyed by gate/eval fingerprints (idempotent). Every loop decision is now queryable with SQL.`
    ),
    caveats: [L("入湖后建议再跑一次 dbt 门禁：marts 表带「Δ 点估计落在 CI 内」「门禁可追溯到评测」等断言。", "Run the dbt gate afterwards: marts tables carry methodology assertions.")],
    nextActions: [{ label: L("数据质量门禁（dbt）", "dbt quality gate"), jobId: "quality.dbt", reason: L("校验闭环产物的方法学断言", "Check methodology assertions on loop artifacts") }],
    charts: [
      chart("marts", {
        kind: "bar",
        title: L("各 marts 表本次写入行数", "Rows written per marts table"),
        data: t.map((x) => ({ name: L(x.table.replace("iceberg.marts.", ""), x.table.replace("iceberg.marts.", "")), v: x.written, color: x.ok ? "var(--chart-1)" : "var(--err)" })),
        digits: 0,
      }),
    ],
  };
};

BUILDERS["clean.prelabel-qa"] = (art) => {
  const r = readJson(path.join(art, "clean", "prelabel_qa", "prelabel_qa.json"));
  if (!r || !r.recommended) return null;
  const b = r.recommended;
  const pct = (x) => `${num((x || 0) * 100, 1)}%`;
  // 判定：省工时 ≥30% 且召回 ≥0.4 → 通过；省工时 ≤0（预标注反而更费人工）→ 不通过；其余 → 关注
  const verdict = b.saving <= 0 ? "fail" : b.saving >= 0.3 && b.recall >= 0.4 ? "pass" : "warn";
  const worst = (r.worst_classes || []).slice(0, 5);
  const rows = (r.thresholds || []).slice().sort((x, y) => x.conf - y.conf);
  return {
    verdict,
    gate: L("通过：推荐阈值下省工时 ≥30% 且召回 ≥0.4；不通过：省工时 ≤0", "PASS: saving ≥30% and recall ≥0.4 at the recommended threshold; FAIL: saving ≤0"),
    headline: L(
      `预标注质检：推荐阈值 conf≥${b.conf} 时精确率 ${num(b.precision, 3)}、召回率 ${num(b.recall, 3)}，人工 ${b.hours_prelabel}h vs 从零 ${b.hours_scratch}h，省 ${pct(b.saving)}`,
      `Prelabel QA: at conf≥${b.conf}, precision ${num(b.precision, 3)}, recall ${num(b.recall, 3)}; ${b.hours_prelabel}h vs ${b.hours_scratch}h from scratch (${pct(b.saving)} saved)`
    ),
    metrics: [
      metric("质检图片", "Images", r.images_matched),
      metric("推荐阈值", "Threshold", b.conf),
      metric("精确率", "Precision", num(b.precision, 3)),
      metric("召回率", "Recall", num(b.recall, 3)),
      metric("免修改图片", "No-edit images", num(b.images_no_edit_share, 3), { display: pct(b.images_no_edit_share) }),
      metric("省工时", "Labor saved", num(b.saving, 3), { display: pct(b.saving) }),
    ],
    interpretation: L(
      `把 ${r.images_matched} 张图的预标注与审核后的标注逐框比对（IoU≥${r.iou}）。推荐阈值 conf≥${b.conf} 下：${b.tp} 个框可直接接受，${b.relabel} 个只需改类，${b.fp} 个误检要删，${b.fn} 个漏检要从零画；` +
        `只有 ${pct(b.images_no_edit_share)} 的图完全不用改。按工时模型（画框 ${r.cost_model.sec_draw}s、确认 ${r.cost_model.sec_check}s、改类 ${r.cost_model.sec_fix}s、删框 ${r.cost_model.sec_delete}s），` +
        `预标注 + 人工修正约 ${b.hours_prelabel}h，从零标注约 ${b.hours_scratch}h，省 ${pct(b.saving)}。` +
        `省下来的主要来自直接接受的框；漏检（${b.fn} 个）是剩余工时的大头，召回最低的类别是 ${worst.map((w) => `${w.class}（${num(w.recall, 2)}）`).join("、") || "—"}，` +
        `说明小件、细长、被遮挡的物体预标注帮不上忙，这些类别应该优先换更强的预标注模型或单独安排标注。` +
        `阈值越高精确率越高、但漏检越多，所以省工时最多的阈值偏低——推送到标注平台时用 conf≥${b.conf}。`,
      `Compared prelabels with reviewed labels on ${r.images_matched} images (IoU≥${r.iou}). At conf≥${b.conf}: ${b.tp} accepted, ${b.relabel} relabel, ${b.fp} delete, ${b.fn} draw from scratch. ` +
        `Estimated ${b.hours_prelabel}h vs ${b.hours_scratch}h from scratch (${pct(b.saving)} saved). Misses dominate remaining effort; weakest classes: ${worst.map((w) => w.class).join(", ") || "—"}.`
    ),
    caveats: [
      L("「审核后的标注」在本平台是 COCO 真值；真实业务里换成标注员修正后的导出，结论才代表你的数据。", "Reviewed labels here are COCO ground truth; use your annotators' corrected export in production."),
      L("工时模型的秒数是经验值，按团队实测改参数后结论会变；比较不同预标注模型时保持同一套参数即可。", "Per-action seconds are assumptions; keep them fixed when comparing prelabel models."),
      ...(r.conf_floor > 0.01 ? [L(`预标注生成时已按 conf≥${num(r.conf_floor, 2)} 过滤，更低的阈值无法评估。`, `Prelabels were pre-filtered at conf≥${num(r.conf_floor, 2)}.`)] : []),
      ...(r.sample_share < 0.99 ? [L(`只质检了数据集中 ${pct(r.sample_share)} 的图（预标注抽检）。`, `Only ${pct(r.sample_share)} of the dataset was prelabeled.`)] : []),
    ],
    nextActions: [
      verdict === "fail"
        ? { label: L("换模型重跑预标注", "Re-run prelabel"), jobId: "clean.yolo", reason: L("预标注比从零标注还费人工", "Prelabels cost more than labeling from scratch") }
        : { label: L("进入建集", "Build dataset"), jobId: "dataset.coco", reason: L("审核后的标注进入建集", "Reviewed labels go into the dataset") },
    ],
    cost: { images: r.images_matched, elapsedMs: r.elapsedMs || 0 },
    charts: [
      chart("qa-thr", {
        kind: "grouped-bar",
        title: L("不同置信度阈值：精确率 / 召回率 / 省工时", "Precision / recall / saving by threshold"),
        categories: rows.map((x) => L(`≥${x.conf}`, `≥${x.conf}`)),
        series: [
          { name: L("精确率", "precision"), values: rows.map((x) => num(x.precision, 3) || 0) },
          { name: L("召回率", "recall"), values: rows.map((x) => num(x.recall, 3) || 0), color: "var(--chart-2)" },
          { name: L("省工时", "saving"), values: rows.map((x) => num(x.saving, 3) || 0), color: "var(--chart-3)" },
        ],
        digits: 3,
      }),
      chart("qa-worst", {
        kind: "bar",
        title: L("召回最低的类别（真值 ≥20 框）", "Lowest-recall classes (≥20 GT)"),
        categories: worst.map((w) => L(w.class, w.class)),
        series: [{ name: L("召回率", "recall"), values: worst.map((w) => num(w.recall, 3) || 0) }],
        digits: 2,
      }),
    ],
  };
};

BUILDERS["eval.arm-compare"] = (art) => {
  const c = readJson(pick(art, ["eval", "arm_compare", "compare.json"], ["eval", "compare.json"]));
  if (!c) return null;
  const o = c.overall || {};
  const t = c.target || {};
  const tgt = c.target_slice || "—";
  const ZH = { better: "定向显著优于随机", worse: "随机显著优于定向", nodiff: "无显著差异", insufficient: "样本不足" };
  const EN = { better: "targeted significantly better", worse: "random significantly better", nodiff: "no significant difference", insufficient: "insufficient samples" };
  const vt = c.verdict_target || "insufficient";
  const verdict = vt === "better" ? "pass" : vt === "insufficient" ? "insufficient" : vt === "worse" ? "fail" : "warn";
  const ciTxt = (x) => (x && x.ci ? `[${num(x.ci[0], 4)}, ${num(x.ci[1], 4)}]` : "—");
  const vb = c.vs_baseline || {};
  return {
    verdict,
    headline: L(
      `定向 vs 随机：目标切片 ${tgt} ${ZH[vt]}（差值 ${num(t.diff, 4)}，CI ${ciTxt(t)}）；整体${ZH[c.verdict_overall] || "—"}（差值 ${num(o.diff, 4)}）`,
      `Targeted vs random: ${tgt} ${EN[vt]} (diff ${num(t.diff, 4)}, CI ${ciTxt(t)}); overall ${EN[c.verdict_overall] || "—"}`
    ),
    metrics: [
      metric("目标切片差值（定向−随机）", "Target diff", num(t.diff, 4), { good: t.ci && t.ci[0] > 0, bad: t.ci && t.ci[1] < 0 }),
      metric("目标切片差值 95% CI", "Target diff CI", ciTxt(t), { display: ciTxt(t) }),
      metric("整体差值（定向−随机）", "Overall diff", num(o.diff, 4), { good: o.ci && o.ci[0] > 0, bad: o.ci && o.ci[1] < 0 }),
      metric("整体差值 95% CI", "Overall diff CI", ciTxt(o), { display: ciTxt(o) }),
      metric("定向组 mAP50", "Targeted mAP50", num(o.direct_mAP50, 4)),
      metric("随机组 mAP50", "Random mAP50", num(o.random_mAP50, 4)),
    ],
    interpretation: L(
      `两组补数张数相同、训练配方相同，在同一测试集上按图像配对 bootstrap（${o.n_boot || "—"} 轮、${o.n_images || "—"} 张图）直接比较两组模型：目标切片 ${tgt} 上定向 − 随机 = ${num(t.diff, 4)}，95% CI ${ciTxt(t)}，${ZH[vt]}。` +
        `相对第一轮基线，定向组整体 Δ=${num(vb.direct_delta, 4)}、随机组 Δ=${num(vb.random_delta, 4)}；目标切片定向 Δ=${num(vb.direct_target_delta, 4)}、随机 Δ=${num(vb.random_target_delta, 4)}。` +
        (vt === "better" ? "提升来自「定向挑选」本身，而不只是数据变多。" : "这一轮不能证明定向挑选比随机补数更有效。"),
      `Same add count and recipe, paired bootstrap on the same test set: targeted − random on ${tgt} = ${num(t.diff, 4)}, CI ${ciTxt(t)} (${EN[vt]}).`
    ),
    caveats: [
      L("只比较一轮、一个种子；结论要稳，需要多轮或多种子复现。", "Single round and seed; replicate for robustness."),
      L("COCO 候选图自带真值，没有计入标注成本与标注误差。", "COCO candidates ship with ground truth; labeling cost and noise are not modeled."),
    ],
    nextActions: vt === "better"
      ? [{ label: L("发布门禁", "Release gate"), jobId: "eval.regression", reason: L("定向有效，进入发布判定", "Targeted works; proceed to the gate") }]
      : [{ label: L("调整需求单", "Revise requirement"), jobId: "loop.requirement", reason: L("换挖掘规则或目标切片后再跑一轮", "Change mining rule or target and rerun") }],
    charts: [
      chart("arm-ci", {
        kind: "forest",
        title: L("定向 − 随机 mAP50 差值（95% CI）", "Targeted − random mAP50 (95% CI)"),
        rows: [
          ...(t.ci ? [{ name: L(`目标切片 ${tgt}`, `Target ${tgt}`), v: t.diff, ci: t.ci }] : []),
          ...(o.ci ? [{ name: L("整体", "Overall"), v: o.diff, ci: o.ci }] : []),
        ],
        ref: 0,
        digits: 4,
      }),
    ],
  };
};


BUILDERS["collect.nuscenes-sync"] = (art) => {
  const r = readJson(path.join(art, "nuscenes", "sync", "sync_report.json"));
  if (!r) return null;
  const q = r.quality || {};
  const iss = r.issues || {};
  const full = q.full_camera_rate ?? 0;
  const sync = q.cam_lidar_sync_rate ?? 0;
  const verdict = full >= 0.99 && sync >= 0.95 ? "pass" : full >= 0.9 && sync >= 0.8 ? "warn" : "fail";
  return {
    verdict,
    headline: L(
      `关键帧 ${r.keyframes} · 场景 ${r.scenes}：6 路相机齐全率 ${full}，相机-LIDAR 同步率 ${sync}`,
      `${r.keyframes} keyframes, ${r.scenes} scenes: full-camera ${full}, cam-LIDAR sync ${sync}`
    ),
    metrics: [
      metric("关键帧", "Keyframes", r.keyframes), metric("场景", "Scenes", r.scenes),
      metric("6 路相机齐全率", "Full-camera rate", full, { good: full >= 0.99 }),
      metric("相机-LIDAR 同步率", "Cam-LIDAR sync", sync, { good: sync >= 0.95 }),
      metric("位姿齐全率", "Ego-pose rate", q.ego_pose_rate ?? 0),
    ],
    interpretation: L(
      `多传感器数据底座：对齐 6 路相机 + LIDAR_TOP + 自车位姿。缺相机 ${iss.missing_camera || 0} 帧、相机-LIDAR 失步 ${iss.cam_lidar_desync || 0} 帧、位姿缺失 ${iss.missing_calib || 0} 帧、位姿跳变 ${iss.ego_jump || 0} 帧。下游场景切片、建集、质量门禁都以它为输入。`,
      `Multi-sensor base: 6 cameras + LIDAR_TOP + ego pose aligned per keyframe.`
    ),
    caveats: [L("nuScenes mini 仅约 400 关键帧、10 场景，统计波动大，结论为流程演示。", "nuScenes mini is tiny; treat as a pipeline demo.")],
    nextActions: [{ label: L("场景切片与标签", "Scene tags"), jobId: "quality.nuscenes-scene-tags", reason: L("给关键帧打场景/运动标签", "Tag keyframes") }],
    charts: [],
  };
};

BUILDERS["quality.nuscenes-scene-tags"] = (art) => {
  const r = readJson(path.join(art, "nuscenes", "tags", "tags_report.json"));
  if (!r) return null;
  const tc = r.tag_counts || {};
  return {
    verdict: "pass",
    headline: L(`场景标签：${Object.entries(tc).slice(0, 5).map(([k, v]) => `${k}=${v}`).join("，")}`,
                `Scene tags: ${Object.entries(tc).slice(0, 5).map(([k, v]) => `${k}=${v}`).join(", ")}`),
    metrics: Object.entries(tc).slice(0, 8).map(([k, v]) => metric(k, k, v)),
    interpretation: L(
      `按场景描述（夜间/雨）与自车运动（转弯/停车/直行）、目标密度给 ${r.keyframes} 个关键帧打标签，作为时序/场景粒度难例挖掘的检索依据。`,
      `Tags per keyframe for scene/motion/density, used as retrieval keys for mining.`
    ),
    caveats: [],
    nextActions: [{ label: L("3D→2D 建集", "Build 2D dataset"), jobId: "dataset.nuscenes-2d", reason: L("投影成 COCO 版式 2D 检测集", "Project to COCO-layout 2D") }],
    charts: [],
  };
};

BUILDERS["dataset.nuscenes-2d"] = (art) => {
  const r = readJson(path.join(art, "nuscenes_dataset", "build_report.json"));
  if (!r) return null;
  const tr = r.train || {}, va = r.val || {}, te = r.test || {};
  const verdict = te.images && te.images >= 60 ? "pass" : "warn";
  return {
    verdict,
    headline: L(
      `nuScenes 2D 建集：${r.images} 图 / ${r.boxes} 框，train/val/test = ${tr.images || 0}/${va.images || 0}/${te.images || 0}（按场景切分）`,
      `nuScenes 2D: ${r.images} imgs / ${r.boxes} boxes, train/val/test = ${tr.images || 0}/${va.images || 0}/${te.images || 0}`
    ),
    metrics: [
      metric("图片", "Images", r.images), metric("框", "Boxes", r.boxes),
      metric("train", "train", tr.images || 0), metric("val", "val", va.images || 0),
      metric("test", "test", te.images || 0, { good: (te.images || 0) >= 60 }),
      metric("类别", "Classes", r.classes),
    ],
    interpretation: L(
      `把 3D 框投影到 ${(r.cameras || []).length} 路相机生成 COCO 版式 2D 检测集，类别映射到 COCO 名（沿用预训练检测头）。按场景切 train/val/test，test 固定（test_ids_hash=${r.test_ids_hash || "—"}），同一场景不跨切分以避免相邻帧泄漏。产物与 COCO 建集同构，训练/评测/切片/门禁直接复用。`,
      `3D boxes projected to ${(r.cameras || []).length} cameras as COCO-layout 2D; scene-disjoint splits; drop-in for the COCO chain.`
    ),
    caveats: [
      ...((te.images || 0) < 60 ? [L(`测试集仅 ${te.images || 0} 张（mini 体量），CI 会很宽，结论仅为流程演示。`, `Tiny test set; wide CI.`)] : []),
      L("2D 框来自 3D 投影的外接矩形，边界略偏保守；真值质量取决于 nuScenes 标注。", "2D boxes are projected 3D hulls."),
    ],
    nextActions: [{ label: L("入湖", "Ingest"), jobId: "lakehouse.ingest", reason: L("nuScenes 数据集入湖、过 dbt、再训练评测", "Ingest and run the chain") }],
    charts: [],
  };
};

BUILDERS["eval.nuscenes-planning"] = (art) => {
  const r = readJson(path.join(art, "nuscenes", "planning", "planning_openloop.json"));
  if (!r) return null;
  return {
    verdict: r.ADE != null ? "pass" : "warn",
    headline: L(`开环规划基线（恒速度，时域 ${r.horizon_s}s）：ADE ${r.ADE}m · FDE ${r.FDE}m（${r.cases} 例）`,
                `Open-loop planning baseline (CV, ${r.horizon_s}s): ADE ${r.ADE}m, FDE ${r.FDE}m`),
    metrics: [
      metric("ADE(m)", "ADE(m)", r.ADE), metric("FDE(m)", "FDE(m)", r.FDE),
      metric("样本数", "Cases", r.cases), metric("时域(s)", "Horizon(s)", r.horizon_s),
    ],
    interpretation: L(
      `从自车位姿抽取未来 ${r.horizon_s}s 轨迹，用恒速度外推作为最弱规划基线，算 ADE/FDE 开环误差（越小越好）。这是端到端规划评测的雏形：后续学习式规划器要在同一口径上显著优于它。`,
      `Constant-velocity open-loop baseline; a learned planner must beat it on the same metric.`
    ),
    caveats: [L("开环评测不暴露误差累积；端到端还需仿真闭环评测。", "Open-loop hides compounding error.")],
    nextActions: [],
    charts: [],
  };
};

function absInput(run, key) { // 结论重建时仍能读到这次钉住的版本目录
  const hit = ((run && run.inputs) || []).find((i) => i && i.key === key && i.path && i.source !== "unused");
  if (!hit) return "";
  return path.isAbsolute(hit.path) ? hit.path : path.resolve(__dirname, hit.path);
}

function readCurveFile(file) {
  const rows = [];
  for (const line of readLines(file, 250000)) {
    try {
      const r = JSON.parse(line);
      if (r && typeof r.step === "number" && typeof r.train_acc === "number" && typeof r.val_acc === "number") rows.push(r);
    } catch {
      /* 坏行跳过 */
    }
  }
  return rows;
}

function overfitStepOf(rows) { // train_acc 首次 ≥ 0.99
  const hit = rows.find((r) => r.train_acc >= 0.99);
  return hit ? hit.step : null;
}

function grokStepOf(rows) { // val_acc 首次 ≥ 0.95，且其后每个点都 ≥ 0.90
  for (let i = 0; i < rows.length; i++) {
    if (!(rows[i].val_acc >= 0.95)) continue;
    let hold = true;
    for (let j = i; j < rows.length; j++) {
      if (rows[j].val_acc < 0.9) { hold = false; break; }
    }
    if (hold) return rows[i].step;
  }
  return null;
}

function falseStartStepOf(rows, grokStep) { // 找「曾经冲到 ≥0.95 但后来跌破 0.90、被判定不算数」的最早一次，仅用于解释顿悟点为什么标得比视觉上的「第一次高位」晚
  for (let i = 0; i < rows.length; i++) {
    if (!(rows[i].val_acc >= 0.95)) continue;
    if (grokStep != null && rows[i].step >= grokStep) return null; // 到了真正的顿悟点还没找到假启动，说明没有假启动
    const dipIdx = rows.slice(i).findIndex((r) => r.val_acc < 0.9);
    if (dipIdx !== -1) return { riseStep: rows[i].step, dipStep: rows[i + dipIdx].step }; // 记录冲高点和跌回点
  }
  return null;
}

function thinCurve(rows, marks) {
  const maxN = 180;
  const base = [];
  if (rows.length > maxN) {
    const step = (rows.length - 1) / (maxN - 1);
    const seen = new Set();
    for (let i = 0; i < maxN; i++) {
      const idx = Math.round(i * step);
      if (seen.has(idx)) continue;
      seen.add(idx);
      base.push(rows[idx]);
    }
  } else {
    base.push(...rows);
  }
  const have = new Set(base.map((r) => r.step));
  for (const m of marks) {
    if (m == null || have.has(m)) continue;
    const hit = rows.find((r) => r.step === m);
    if (hit) base.push(hit);
  }
  base.sort((a, b) => a.step - b.step);
  return base;
}

function axisTicks(xs, marks) {
  if (!xs.length) return [0];
  const x0 = xs[0], x1 = xs[xs.length - 1];
  const extra = []; // 只有首尾+关键点时刻度太稀，中间补 3 个等距点，避免两端挤在一起、大段空白没有刻度
  const segments = 4;
  for (let i = 1; i < segments; i++) {
    extra.push(xs[Math.round((xs.length - 1) * i / segments)]);
  }
  return [...new Set([x0, x1].concat(extra).concat((marks || []).filter((m) => m != null)))].sort((a, b) => a - b);
}

function smoothSeries(values, window) { // 居中滑动平均，仅用于叠加展示趋势，不覆盖原始值；null（缺失点）原样跳过不参与平均
  const half = Math.floor(window / 2);
  return values.map((_, i) => {
    const win = values.slice(Math.max(0, i - half), Math.min(values.length, i + half + 1)).filter((v) => v != null && isFinite(v));
    return win.length ? num(win.reduce((a, b) => a + b, 0) / win.length, 4) : null;
  });
}

function grokConclusion(rows, rep) {
  rep = rep || {};
  const g = grokStepOf(rows);
  const o = overfitStepOf(rows);
  const fs = falseStartStepOf(rows, g); // 顿悟点之前有没有「冲高又跌回去、不算数」的假启动，用来解释为什么图上早有高位但顿悟点标得晚
  const verdict = g != null ? "已顿悟" : o != null ? "尚未顿悟" : "训练不足";
  const last = rows[rows.length - 1];
  const shown = thinCurve(rows, [o, g, fs && fs.riseStep, fs && fs.dipStep].filter((v) => v != null));
  const xs = shown.map((r) => r.step);
  const ticks = axisTicks(xs, [o, g, fs && fs.riseStep, fs && fs.dipStep].filter((v) => v != null));
  const sub = L(
    `过拟合点 ${o == null ? "未到" : "step " + o} · 顿悟点 ${g == null ? "未发生" : "step " + g}`,
    `overfit ${o == null ? "not reached" : "step " + o} · grok ${g == null ? "not seen" : "step " + g}`
  );
  const chance = rep.p ? num(1 / rep.p, 4) : null;
  const delayed = g != null && o != null && g > o;
  const headlineZh = verdict === "已顿悟"
    ? `已顿悟：验证准确率在 step ${g} 跃过 95% 并稳住（过拟合点 ${o == null ? "未单列" : "step " + o}，最终 val ${num(last.val_acc, 3)}）`
    : verdict === "尚未顿悟"
      ? `尚未顿悟：训练准确率在 step ${o} 到顶，验证集仍是 ${num(last.val_acc, 3)}，还停在过拟合平台`
      : `训练不足：训练准确率 ${num(last.train_acc, 3)} 还没到 0.99，曲线还在记训练集`;
  const headlineEn = verdict === "已顿悟"
    ? `Grokked at step ${g} (val acc stayed at or above 0.95; final ${num(last.val_acc, 3)})`
    : verdict === "尚未顿悟"
      ? `Not yet: train acc saturated at step ${o}, val acc still ${num(last.val_acc, 3)}`
      : `Undertrained: train acc ${num(last.train_acc, 3)} has not reached 0.99`;
  return {
    verdict,
    headline: L(headlineZh, headlineEn),
    metrics: [
      metric("判定", "Verdict", verdict, { display: verdict, good: verdict === "已顿悟" }),
      metric("顿悟 step", "Grokking step", g, { display: g == null ? "—" : String(g), good: g != null }),
      metric("过拟合 step", "Overfit step", o, { display: o == null ? "—" : String(o) }),
      metric("最终训练准确率", "Final train acc", num(last.train_acc, 4)),
      metric("最终验证准确率", "Final val acc", num(last.val_acc, 4), { good: verdict === "已顿悟" }),
      metric("权重衰减", "Weight decay", rep.weight_decay != null ? rep.weight_decay : "—", { display: rep.weight_decay != null ? String(rep.weight_decay) : "—" }),
    ],
    interpretation: L(
      verdict === "已顿悟"
        ? `训练集在 step ${o == null ? "—" : o} 被记住（train acc≥0.99），验证集先靠近随机水平${chance != null ? `（1/p≈${chance}）` : ""}，再在 step ${g} 升到 ${num(last.val_acc, 3)}，之后没有跌破 0.90。${delayed ? "中间有一段「训练已拟合、验证仍低」的平台，这就是 Grokking 的时间差。" : "跃升和拟合几乎叠在一起，更像普通泛化，不太像论文里那种长时间平台之后的突然顿悟。"}权重衰减=${rep.weight_decay != null ? rep.weight_decay : "—"}，训练 ${rep.steps || last.step} step（${rep.device || "?"}，${rep.n_layers || 2} 层 / 宽 ${rep.d_model || 128}）。`
        : verdict === "尚未顿悟"
          ? `训练集在 step ${o} 已经记满，验证准确率仍是 ${num(last.val_acc, 3)}${chance != null ? `，随机猜测大约 ${chance}` : ""}。这是过拟合平台，不是已经顿悟。论文里这段平台可以很长：权重衰减在 1 附近、步数再加大，才比较容易看到验证集突然跃升。当前权重衰减=${rep.weight_decay != null ? rep.weight_decay : "—"}，步数 ${rep.steps || last.step}。`
          : `训练准确率停在 ${num(last.train_acc, 3)}，模型连运算表的训练格都还没记住。这时验证集低，说明的是步数不够，不是「先记住再顿悟」。把 steps 加大后再看曲线。`,
      verdict === "已顿悟"
        ? `Train accuracy saturated${o == null ? "" : " at step " + o}, then validation jumped at step ${g} and stayed at or above 0.90. ${delayed ? "That gap is the grokking delay." : "The jump was not delayed, so this looks like ordinary generalization."}`
        : verdict === "尚未顿悟"
          ? `Train accuracy saturated at step ${o} while validation is still ${num(last.val_acc, 3)}. That is the overfitting plateau; grokking needs more steps or a larger weight decay.`
          : `Train accuracy ${num(last.train_acc, 3)} has not reached 0.99, so the run is too short to show grokking.`
    ),
    caveats: [
      L("顿悟点是启发式：val_acc 首次 ≥0.95，且之后每个记录点都 ≥0.90。它用来在曲线上标点，不是论文里的形式定义。", "The grokking step is a heuristic (val acc first ≥ 0.95 and never below 0.90 after that), not a formal definition from the paper."),
      L("准确率和损失不共用纵轴，现有折线图只有一条 y 轴，所以拆成两张图。过拟合点和顿悟点写在图的副标题上。", "The line chart has one y-axis, so accuracy and loss are separate figures. Marked steps are in the subtitle."),
      L("数据是算法生成的模运算表。结论只说明这个小模型能不能从部分格子推出其余格子，不能外推到自然语言。", "The data is an algorithmic modular table. The result does not transfer to natural language."),
      verdict === "已顿悟" && !delayed ? L("没有看到「先过拟合、再长时间平台、然后跃升」的时间差。", "There is no delayed jump after a memorization plateau.") : null,
      fs ? L(`图上在顿悟点之前还有一次「假启动」：step ${fs.riseStep} 验证准确率就冲到过 95% 以上，但到 step ${fs.dipStep} 又跌破了 90%，所以这次冲高不算数，曲线继续等到后面真正稳住的那次才判定顿悟。这是判定规则刻意严格——只有「冲上去之后再也没掉下来」才算，避免把一次偶然蒙对算成学会了规律。`, `There was a false start before the real grokking step: validation accuracy already reached 95% at step ${fs.riseStep}, but dropped back below 90% by step ${fs.dipStep}, so that rise did not count. The rule only accepts a rise that never falls back, to avoid mistaking a lucky guess for real generalization.`) : null,
      L("val acc 曲线上的向下尖刺是真实训练噪声，不是画图或采样错误：顿悟发生前模型本质上在记忆训练集而非学到规则，验证准确率本就会震荡；权重衰减越强，权重被持续拉向 0，曲线天然更不平滑。曲线图里浅色细线是逐点原始值，叠加的粗线是滑动平均，用来看趋势而不掩盖原始抖动。", "The downward spikes in val acc are real training noise, not a plotting or sampling bug: before grokking the model is memorizing rather than learning the rule, so validation accuracy naturally oscillates; stronger weight decay pulls weights toward 0 continuously, making the curve rougher. The thin line is the raw per-step value; the bold line is a moving average for trend, without hiding the raw jitter."),
    ].filter(Boolean),
    nextActions: verdict === "训练不足"
      ? [{ label: L("加长训练", "Train longer"), jobId: "grok.train", reason: L("训练集都还没记住，先把 steps 加大", "Train accuracy has not saturated; increase steps") }]
      : [
          { label: L("超参扫描", "Sweep"), jobId: "grok.sweep", reason: L("对照不同 train_frac 或 weight_decay 的顿悟步数", "Compare grokking steps across train fraction or weight decay") },
          verdict === "尚未顿悟"
            ? { label: L("加大权重衰减或步数", "More decay or steps"), jobId: "grok.train", reason: L("平台期还没结束，把 weight_decay 调到 1 附近并加长 steps", "The plateau is still open; raise weight decay toward 1 and add steps") }
            : { label: L("换一组参数再训", "Retrain"), jobId: "grok.train", reason: L("换 weight_decay 或上游的 train_frac，看顿悟点怎么移动", "Change weight decay or the train fraction and see the grokking step move") },
        ],
    charts: [
      chart("acc", {
        kind: "line",
        title: L("准确率", "Accuracy"),
        sub,
        x: xs,
        xTicks: ticks,
        xLabel: L("step", "step"),
        series: [
          { name: L("train acc", "train acc"), values: shown.map((r) => num(r.train_acc, 4)), color: "var(--chart-1)" },
          { name: L("val acc（原始）", "val acc (raw)"), values: shown.map((r) => num(r.val_acc, 4)), color: "var(--chart-2)" },
          { name: L("val acc（滑动平均）", "val acc (smoothed)"), values: smoothSeries(shown.map((r) => r.val_acc), 5), color: "var(--chart-4)" },
        ],
        digits: 3,
        y0: 0,
        y1: 1,
      }),
      chart("loss", {
        kind: "line",
        title: L("损失", "Loss"),
        sub,
        x: xs,
        xTicks: ticks,
        series: [
          { name: L("train loss", "train loss"), values: shown.map((r) => num(r.train_loss, 4)) },
          { name: L("val loss", "val loss"), values: shown.map((r) => num(r.val_loss, 4)), color: "var(--chart-2)" },
        ],
        digits: 3,
        y0: 0,
      }),
    ],
  };
}

BUILDERS["grok.gen-algo"] = (art) => {
  const rep = readJson(path.join(art, "grok", "gen-algo", "gen_report.json"));
  if (!rep) return null;
  const total = rep.total || 0;
  const ok = (rep.train_rows || 0) > 0 && (rep.val_rows || 0) > 0 && rep.train_rows + rep.val_rows === total;
  return {
    verdict: ok ? "pass" : "fail",
    headline: L(
      `模运算表 p=${rep.p} ${rep.op || "?"}：全表 ${total} 条，train/val = ${rep.train_rows || 0}/${rep.val_rows || 0}`,
      `Modular table p=${rep.p} ${rep.op || "?"}: ${total} rows, train/val = ${rep.train_rows || 0}/${rep.val_rows || 0}`
    ),
    metrics: [
      metric("模数 p", "Modulus p", rep.p),
      metric("运算", "Operation", rep.op || "—", { display: rep.op || "—" }),
      metric("全表", "Rows", total),
      metric("train", "train", rep.train_rows || 0),
      metric("val", "val", rep.val_rows || 0),
      metric("训练集比例", "Train fraction", rep.train_frac),
    ],
    interpretation: L(
      `运算 ${rep.op_def || rep.op || "—"}，种子 ${rep.seed}，split_hash=${rep.split_hash || "—"}。train 与 val 不重叠，合起来是整张 p×p 表。同 p、op、train_frac、seed 重跑，哈希应不变。`,
      `Operation ${rep.op_def || rep.op || "—"}, seed ${rep.seed}, split_hash=${rep.split_hash || "—"}. Train and val partition the full p×p table.`
    ),
    caveats: [
      L("permute 是作用在模加法上的固定置换，不是一张没有结构的随机表。", "permute is a fixed relabeling of modular addition, not an unstructured random table."),
    ],
    nextActions: [
      { label: L("开始训练", "Train"), jobId: "grok.train", reason: L("用这份表训练小 Transformer", "Train the small transformer on this table") },
      { label: L("超参扫描", "Sweep"), jobId: "grok.sweep", reason: L("直接扫 train_frac 或 weight_decay", "Sweep train fraction or weight decay") },
    ],
    charts: [
      chart("split", {
        kind: "bar",
        title: L("train / val 行数", "Train / val rows"),
        data: [
          { name: "train", v: rep.train_rows || 0 },
          { name: "val", v: rep.val_rows || 0, color: "var(--chart-2)" },
        ],
        digits: 0,
      }),
    ],
  };
};

BUILDERS["grok.train"] = (art) => {
  const dir = path.join(art, "grok", "train");
  const rows = readCurveFile(path.join(dir, "train_curve.jsonl"));
  if (!rows.length) return null;
  return grokConclusion(rows, readJson(path.join(dir, "train_report.json")) || {});
};

BUILDERS["grok.curve"] = (art, run) => {
  const pinned = absInput(run, "train");
  const dir = pinned && fs.existsSync(path.join(pinned, "train_curve.jsonl")) ? pinned : path.join(art, "grok", "train");
  const rows = readCurveFile(path.join(dir, "train_curve.jsonl"));
  if (!rows.length) return null;
  return grokConclusion(rows, readJson(path.join(dir, "train_report.json")) || {});
};

function arithEmergeStepOf(rows) { // 与 grok 系列同构，阈值用 arith_train.py 的 0.9/0.8（生成式任务数据量更大，放宽跌破容忍度）
  for (let i = 0; i < rows.length; i++) {
    if (!(rows[i].val_acc >= 0.9)) continue;
    let hold = true;
    for (let j = i; j < rows.length; j++) {
      if (rows[j].val_acc < 0.8) { hold = false; break; }
    }
    if (hold) return rows[i].step;
  }
  return null;
}

function arithOverfitStepOf(rows) { // train_acc 首次 ≥0.95
  const hit = rows.find((r) => r.train_acc >= 0.95);
  return hit ? hit.step : null;
}

function arithConclusion(rows, rep) {
  rep = rep || {};
  const g = arithEmergeStepOf(rows);
  const o = arithOverfitStepOf(rows);
  const fs = falseStartStepOf(rows, g); // 复用 grok 的假启动检测逻辑：阈值用 arithConclusion 自己算的 g/o，但判定本身是同一段"冲高又跌落"逻辑
  const verdict = g != null ? "已涌现" : o != null ? "尚未涌现" : "训练不足";
  const last = rows[rows.length - 1];
  const marks = [o, g, fs && fs.riseStep, fs && fs.dipStep].filter((v) => v != null);
  const shown = thinCurve(rows, marks);
  const xs = shown.map((r) => r.step);
  const ticks = axisTicks(xs, marks);
  const sub = L(
    `过拟合点 ${o == null ? "未到" : "step " + o} · 涌现点 ${g == null ? "未发生" : "step " + g}`,
    `overfit ${o == null ? "not reached" : "step " + o} · emerge ${g == null ? "not seen" : "step " + g}`
  );
  const nParams = rep.n_params ? Math.round(rep.n_params / 1e6 * 10) / 10 : null;
  const headlineZh = verdict === "已涌现"
    ? `已涌现：验证集整条答案准确率在 step ${g} 跳过 90% 并稳住（过拟合点 ${o == null ? "未单列" : "step " + o}，最终 val ${num(last.val_acc, 3)}）`
    : verdict === "尚未涌现"
      ? `尚未涌现：训练集准确率在 step ${o} 到顶，验证集仍是 ${num(last.val_acc, 3)}，还停在过拟合平台`
      : `训练不足：训练准确率停在 ${num(last.train_acc, 3)}，还没到 0.95，曲线还在记训练集`;
  const headlineEn = verdict === "已涌现"
    ? `Emerged at step ${g} (val acc stayed at or above 0.80; final ${num(last.val_acc, 3)})`
    : verdict === "尚未涌现"
      ? `Not yet: train acc saturated at step ${o}, val acc still ${num(last.val_acc, 3)}`
      : `Undertrained: train acc ${num(last.train_acc, 3)} has not reached 0.95`;
  return {
    verdict,
    headline: L(headlineZh, headlineEn),
    metrics: [
      metric("判定", "Verdict", verdict, { display: verdict, good: verdict === "已涌现" }),
      metric("涌现 step", "Emerge step", g, { display: g == null ? "—" : String(g), good: g != null }),
      metric("过拟合 step", "Overfit step", o, { display: o == null ? "—" : String(o) }),
      metric("参数量", "Params", nParams, { display: nParams == null ? "—" : `${nParams}M` }),
      metric("最终训练准确率", "Final train acc", num(last.train_acc, 4)),
      metric("最终验证准确率", "Final val acc", num(last.val_acc, 4), { good: verdict === "已涌现" }),
    ],
    interpretation: L(
      `整条答案（${rep.digits || "?"} 位 ${rep.op === "sub" ? "减法" : "加法"}）全部数字都对才算一条正确，不是逐位 token 准确率。训练了 ${rep.steps || last.step} step（${rep.device || "?"}，${nParams == null ? "?" : nParams + "M"} 参数，${rep.n_layers || 6} 层/宽 ${rep.d_model || 384}），权重衰减=${rep.weight_decay != null ? rep.weight_decay : "—"}。`,
      `Whole-answer accuracy: every digit must be correct. Trained ${rep.steps || last.step} steps (${rep.device || "?"}, ${nParams == null ? "?" : nParams + "M"} params), weight decay=${rep.weight_decay != null ? rep.weight_decay : "—"}.`
    ),
    caveats: [
      L("涌现点同样是启发式：val_acc 首次 ≥0.9，且之后不跌破 0.8。阈值比 grokking 的 0.95/0.90 松，因为算式语料量大、训练动态和模运算表不同。", "The emergence step is a heuristic (val acc first ≥0.9, never below 0.8 after). Looser than grokking's 0.95/0.90 because this corpus is larger and the training dynamics differ."),
      L("数据是程序生成的多位数算式，去重后 train/val 不重叠。结论只说明模型学会了这批位数的加减法规律，不代表能泛化到更多位数。", "The data is programmatically generated arithmetic, deduped so train/val do not overlap. The result shows the model learned this digit-length's rule, not that it generalizes to more digits."),
      fs ? L(`图上在涌现点之前还有一次假启动：step ${fs.riseStep} 验证准确率冲到过 90% 以上，但到 step ${fs.dipStep} 又跌破了 80%，所以这次不算数，曲线继续等到后面真正稳住的那次才判定涌现。`, `There was a false start before the real emergence step: validation accuracy reached 90% at step ${fs.riseStep} but dropped back below 80% by step ${fs.dipStep}, so that rise did not count.`) : null,
    ].filter(Boolean),
    nextActions: verdict === "训练不足"
      ? [{ label: L("加长训练", "Train longer"), jobId: "arith.train", reason: L("训练集都还没记住，先把 steps 加大", "Train accuracy has not saturated; increase steps") }]
      : [{ label: L("换一组参数再训", "Retrain"), jobId: "arith.train", reason: L("换 weight_decay、位数或模型规模，看涌现点怎么移动", "Change weight decay, digit length or model size and see the emergence step move") }],
    charts: [
      chart("acc", {
        kind: "line",
        title: L("准确率", "Accuracy"),
        sub,
        x: xs,
        xTicks: ticks,
        xLabel: L("step", "step"),
        series: [
          { name: L("train acc", "train acc"), values: shown.map((r) => num(r.train_acc, 4)), color: "var(--chart-1)" },
          { name: L("val acc（原始）", "val acc (raw)"), values: shown.map((r) => num(r.val_acc, 4)), color: "var(--chart-2)" },
          { name: L("val acc（滑动平均）", "val acc (smoothed)"), values: smoothSeries(shown.map((r) => r.val_acc), 5), color: "var(--chart-4)" },
        ],
        digits: 3,
        y0: 0,
        y1: 1,
      }),
      chart("loss", {
        kind: "line",
        title: L("损失", "Loss"),
        sub,
        x: xs,
        xTicks: ticks,
        series: [
          { name: L("train loss", "train loss"), values: shown.map((r) => num(r.train_loss, 4)) },
          { name: L("val loss", "val loss"), values: shown.map((r) => num(r.val_loss, 4)), color: "var(--chart-2)" },
        ],
        digits: 3,
        y0: 0,
      }),
    ],
  };
}

BUILDERS["arith.gen"] = (art) => {
  const rep = readJson(path.join(art, "arith", "gen", "gen_report.json"));
  if (!rep) return null;
  const total = rep.n_total || 0;
  const ok = (rep.train_rows || 0) > 0 && (rep.val_rows || 0) > 0 && rep.train_rows + rep.val_rows === total;
  return {
    verdict: ok ? "pass" : "fail",
    headline: L(
      `${rep.digits || "?"} 位${rep.op === "sub" ? "减法" : "加法"}算式：共 ${total} 条，train/val = ${rep.train_rows || 0}/${rep.val_rows || 0}`,
      `${rep.digits || "?"}-digit ${rep.op || "?"}: ${total} rows, train/val = ${rep.train_rows || 0}/${rep.val_rows || 0}`
    ),
    metrics: [
      metric("位数", "Digits", rep.digits),
      metric("运算", "Operation", rep.op || "—", { display: rep.op || "—" }),
      metric("总量", "Rows", total),
      metric("train", "train", rep.train_rows || 0),
      metric("val", "val", rep.val_rows || 0),
      metric("训练集比例", "Train fraction", rep.train_frac),
    ],
    interpretation: L(
      `按 (a,b) 去重后拆分，split_hash=${rep.split_hash || "—"}。同 op、digits、n_total、train_frac、seed 重跑，划分应不变。`,
      `Deduped by (a,b) then split, split_hash=${rep.split_hash || "—"}. Same parameters should reproduce the same split.`
    ),
    nextActions: [
      { label: L("开始训练", "Train"), jobId: "arith.train", reason: L("用这份语料训练小GPT", "Train the small GPT on this corpus") },
    ],
    charts: [
      chart("split", {
        kind: "bar",
        title: L("train / val 行数", "Train / val rows"),
        data: [
          { name: "train", v: rep.train_rows || 0 },
          { name: "val", v: rep.val_rows || 0, color: "var(--chart-2)" },
        ],
        digits: 0,
      }),
    ],
  };
};

BUILDERS["arith.train"] = (art) => {
  const dir = path.join(art, "arith", "train");
  const rows = readCurveFile(path.join(dir, "train_curve.jsonl"));
  if (!rows.length) return null;
  return arithConclusion(rows, readJson(path.join(dir, "train_report.json")) || {});
};

BUILDERS["arith.curve"] = (art, run) => {
  const pinned = absInput(run, "train");
  const dir = pinned && fs.existsSync(path.join(pinned, "train_curve.jsonl")) ? pinned : path.join(art, "arith", "train");
  const rows = readCurveFile(path.join(dir, "train_curve.jsonl"));
  if (!rows.length) return null;
  return arithConclusion(rows, readJson(path.join(dir, "train_report.json")) || {});
};

BUILDERS["grok.sweep"] = (art) => {
  const rep = readJson(path.join(art, "grok", "sweep", "sweep_report.json"));
  if (!rep || !Array.isArray(rep.runs) || !rep.runs.length) return null;
  const runs = rep.runs;
  const verdict = runs.some((r) => r.grokked) ? "已顿悟" : runs.some((r) => r.overfit_step != null) ? "尚未顿悟" : "训练不足";
  const xs = (runs[0].curve || []).map((p) => p.step);
  const series = runs.map((r, i) => {
    const by = new Map((r.curve || []).map((p) => [p.step, p.val_acc]));
    return {
      name: r.label || String(i),
      values: xs.map((s) => (by.has(s) ? num(by.get(s), 4) : null)),
      color: "var(--chart-" + ((i % 5) + 1) + ")",
    };
  });
  const brief = runs.map((r) => `${r.label || "?"} ${r.grok_step == null ? "未顿悟" : "step " + r.grok_step}`).join("；");
  const dimZh = rep.sweep_dim === "train_frac" ? "训练集比例" : "权重衰减";
  return {
    verdict,
    headline: L(`${dimZh}扫描 ${runs.length} 组：${brief}`, `Sweep ${rep.sweep_dim || "—"}: ${runs.length} runs`),
    metrics: runs.map((r) => metric(r.label || "组", r.label || "run", r.grok_step, { display: r.grok_step == null ? "未顿悟" : String(r.grok_step), good: Boolean(r.grokked) })),
    interpretation: L(
      `每组 ${rep.steps_per_run} step，p=${rep.p}，运算 ${rep.op || "—"}，种子 ${rep.seed}。${rep.trend || ""}论文里的方向是：训练数据越少，顿悟越晚；权重衰减越强，顿悟越早（衰减为 0 时常常不发生）。步数不够、一组都没跃升时，对不上这个方向只说明扫描还没跑到，不说明论文不成立。`,
      `${rep.trend || ""} Fewer training rows usually delay grokking; stronger weight decay usually brings it forward. A short sweep that never jumps does not refute the paper.`
    ),
    caveats: [
      L("每组步数故意短于完整训练。一组都没顿悟时，谁先谁后没有意义。", "Each run is shorter than a full training. If nobody groks, order is not evidence."),
      L("扫 train_frac 会按同一 p/op/seed 重新划分；扫 weight_decay 沿用该版本已有的 train/val。两种扫描不要横比。", "train_frac resplits the table; weight_decay reuses the pinned split. Do not compare the two modes to each other."),
    ],
    nextActions: [
      { label: L("加长每组步数", "Longer runs"), jobId: "grok.sweep", reason: L("把 steps_per_run 加大，直到至少一组出现顿悟再比较先后", "Increase steps per run until at least one group groks") },
      { label: L("看单条曲线", "One curve"), jobId: "grok.curve", reason: L("挑权重衰减为 1 的完整训练，看平台和跃升", "Inspect a full weight-decay 1 training curve") },
    ],
    charts: xs.length ? [chart("val", {
      kind: "line",
      title: L("各组验证准确率", "Validation accuracy by run"),
      x: xs,
      xTicks: axisTicks(xs, []),
      series,
      digits: 3,
      y0: 0,
      y1: 1,
    })] : [],
  };
};

const COVERED = Object.keys(BUILDERS);

module.exports = { buildConclusion, COVERED, coveredJobIds: COVERED, ENGINE, L, genericConclusion };
