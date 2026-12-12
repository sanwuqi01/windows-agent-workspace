"use strict";
const $ = (s) => document.querySelector(s),
  app = $("#app"),
  dialog = $("#dialog");
const icons = {
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  cut: "M3 5h18v14H3z M8 5v14M16 5v14M3 10h5m8 4h5",
  layers: "m12 3 10 5-10 5L2 8z M2 12l10 5 10-5 M2 16l10 5 10-5",
  box: "M3 7 12 2l9 5v10l-9 5-9-5z M3 7l9 5 9-5M12 12v10",
  clock: "M3 10a9 9 0 1 1 1 7M3 4v6h6M12 7v5l3 2",
  server: "M3 4h18v6H3z M3 14h18v6H3z M6 7h1m-1 10h1",
  up: "m7 15 5-5 5 5",
  down: "m7 9 5 5 5-5",
  right: "m9 6 6 6-6 6",
  back: "M20 12H4m6 6-6-6 6-6",
  check: "m5 12 5 5L20 7",
  checkCircle: "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9 M8 12l3 3 5-6",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5z M8 12l3 3 5-6",
  play: "M7 4v16l13-8z",
  pause: "M8 5v14M16 5v14",
  next: "M6 5v14l10-7zM18 5v14",
  prev: "M18 5v14L8 12zM6 5v14",
  refresh: "M20 10a8 8 0 1 0-1 7M20 4v6h-6",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  expand: "M4 10V4h6 M14 4h6v6 M20 14v6h-6 M10 20H4v-6",
  film: "M3 5h18v14H3zM7 5v14m10-14v14M3 10h4m10 0h4M3 14h4m10 0h4",
  image: "M3 4h18v16H3zM3 16l5-5 4 4 3-3 6 6M15 8h.1",
  type: "M4 7V4h16v3M12 4v16m-4 0h8",
  person: "M7 8a5 5 0 1 0 10 0 5 5 0 1 0-10 0 M4 21a8 6 0 0 1 16 0",
  cc: "M2 5h20v14H2z M10 10a2.5 2.5 0 1 0 0 4m8-4a2.5 2.5 0 1 0 0 4",
  wave: "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  music: "M9 17V5l11-2v12M9 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0M20 15a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  connect: "M9 14l6-6M7 10l-2 2a5 5 0 0 0 7 7l3-3M17 14l2-2a5 5 0 0 0-7-7L9 8",
  copy: "M9 9h12v12H9zM15 6V3H3v12h3",
  close: "M6 6l12 12M18 6 6 18",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.2",
  folder: "M3 19V5h7l2 3h9v11z",
  screen: "M3 4h18v13H3zM8 21h8m-4-4v4",
  edit: "M4 20l4-1L21 6l-3-3L5 16zM14 7l3 3",
  file: "M5 3h10l4 4v14H5zM14 3v6h5M9 13h6m-6 4h6",
  bars: "M4 6h16M4 12h16M4 18h16",
  sort: "M3 6h18M6 12h12M9 18h6",
  bolt: "M13 2 4 14h7l-1 8 10-13h-8z",
  activity: "M2 12h5l3-8 4 16 3-8h5",
  eye: "M2 12Q12-3 22 12 12 27 2 12M9 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
};
function icon(name, size = 18) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="${name === "play" ? "currentColor" : "none"}" stroke="currentColor" stroke-width="${name === "pause" ? 3 : 1.75}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name] || icons.file}"/></svg>`;
}
function esc(v) {
  return String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
}
const labels = {
  intake: "素材入库",
  audit: "转写检查",
  roughcut: "口播粗剪",
  verify: "语义核验",
  storyboard: "空镜规划",
  shots: "AI 空镜",
  chapter: "章节进度条",
  namebar: "医生人名条",
  kinetic: "文字动效",
  icons: "图标叠加",
  sfx: "动效音效",
  compose: "草稿合成",
  register: "交付登记",
};
const statuses = {
  generated: "已生成 · 待验收",
  inspected: "已预检",
  updated: "版本已更新",
  running: "制作中",
  queued: "排队中",
  waiting: "等待素材",
  failed: "运行失败",
  cancelled: "已取消",
  interrupted: "已中断",
  expired: "排队超时",
  pending: "待执行",
  done: "已完成",
  blocked: "上游阻塞",
};
const verbs = {
  run: "开始制作",
  resume: "继续制作",
  rerun: "局部返工",
  preflight: "运行预检",
  lock: "锁定版本",
  unlock: "解锁版本",
  restore: "切换版本",
  label: "重命名",
};
const nav = [
  ["grid", "项目任务"],
  ["cut", "剪辑工作台"],
  ["layers", "素材库"],
  ["box", "包装模板"],
  ["clock", "版本记录"],
  ["server", "执行节点"],
];
const colors = {
  video: "#a6afff",
  shots: "#65d2cb",
  kinetic: "#d1a5fa",
  namebar: "#f5aa88",
  subtitles: "#a1b0be",
  voice: "#a8dc72",
  audio: "#94d979",
  sfx: "#f4ce6a",
  chapter: "#7abcfa",
  icons: "#ffaa98",
  highlights: "#dbaaff",
};
const glyphs = {
  video: "film",
  shots: "image",
  kinetic: "type",
  namebar: "person",
  subtitles: "cc",
  voice: "wave",
  audio: "wave",
  sfx: "music",
  icons: "box",
  chapter: "layers",
};
const demo = demoProjects();
let tasks = demo,
  active = tasks[0],
  page = 1,
  tab = 0,
  token = "",
  projects = [],
  templates = [],
  themes = [],
  namebars = [],
  selectedTime = 19,
  zoom = 1,
  timer = 0,
  last = 0,
  loading = false,
  pendingAction = null,
  refreshId = 0,
  toastTimer,
  comparing = null;
const historyOf = () => active?.details?.history || {},
  line = () => active?.details?.timeline || active?.details?.preflight?.timeline;
const busy = () => ["queued", "running"].includes(active?.status);
const fmt = (v) => String(v).padStart(2, "0");
const clock = (s) => fmt(Math.floor(s / 60)) + ":" + fmt(Math.floor(s % 60));
const dateTime = (v) =>
  new Date(v).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
const seconds = (v) => (v == null ? "—" : v < 1000 ? Math.round(v) + " ms" : (v / 1000).toFixed(2) + " s");
const size = (v) =>
  v > 2 ** 30
    ? (v / 2 ** 30).toFixed(1) + " GB"
    : v > 2 ** 20
      ? (v / 2 ** 20).toFixed(1) + " MB"
      : Math.ceil(v / 1024) + " KB";
function button(a, title, ic, cls = "", disabled = false) {
  return `<button data-act="${esc(a)}" class="${cls}" ${disabled ? "disabled" : ""}>${ic ? icon(ic, 16) : ""}${esc(title)}</button>`;
}
function small(a, ic, title, disabled = false) {
  return `<button class="icon" data-act="${esc(a)}" aria-label="${esc(title)}" title="${esc(title)}" ${disabled ? "disabled" : ""}>${icon(ic, 16)}</button>`;
}
function badge(status) {
  return `<span class="badge ${esc(status)}"><i></i>${esc(statuses[status] || status || "未开始")}</span>`;
}
function empty(msg) {
  return `<div class="empty">${icon("layers", 24)}${esc(msg)}</div>`;
}
function toast(msg) {
  clearTimeout(toastTimer);
  $("#toast").textContent = msg;
  $("#toast").classList.add("show");
  toastTimer = setTimeout(() => $("#toast").classList.remove("show"), 4000);
}
function modal(title, body, footer = "") {
  pause();
  dialog.innerHTML = `<header><h2>${esc(title)}</h2>${small("close", "close", "关闭")}</header><section>${body}</section>${footer ? `<footer>${footer}</footer>` : ""}`;
  if (!dialog.open) dialog.showModal();
}
function sidebar() {
  const links = nav
    .map(
      ([ic, t], i) =>
        `${i === 2 ? "<p>项目资源</p>" : ""}${i === 5 ? "<p>系统</p>" : ""}<button class="${page === i ? "active" : ""}" data-act="nav:${i}">${icon(ic, 19)}${t}${i === 0 ? `<span>${tasks.length}</span>` : ""}</button>`,
    )
    .join("");
  return `<aside><div class="brand"><svg width="32" height="32" viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="#202421"/><path d="M6 8H14L9 24H5ZM17 8H26L23 15H15ZM14 18H22L20 24H12Z" fill="#c1f56f"/></svg>帧序 <b>STUDIO</b></div>
  <nav><p>工作空间</p>${links}</nav><div class="sidefoot">
  <div class="node"><div>${icon("server")}<strong>${esc(active?.node || "未选择节点")}</strong><i class="${active?.online ? "on" : ""}"></i></div>
  <span>${token ? (active?.online ? "节点在线" : "离线 · 等待连接") : "本地演示"}${active?.recipe?.capabilities?.disk_free_bytes ? " · " + size(active.recipe.capabilities.disk_free_bytes) + " 可用" : ""}</span></div>
  <button data-act="connect">${icon("connect")}${token ? "断开连接" : "连接后台"}${icon("right", 15)}</button></div></aside>`;
}
function render() {
  pause();
  const t = active;
  app.innerHTML = `${sidebar()}<main><div class="top"><div>${small("menu", "bars", "菜单")}${icon("folder", 17)}<button data-act="switch">${esc(t?.project || "项目列表")}${icon("down", 14)}</button> <em>/</em> ${nav[page][1]}</div>
    <div><button class="mode" data-act="connect"><i class="on"></i>${token ? "已连接后台" : "演示模式"}</button>${small("refresh", "refresh", "刷新数据")}<span class="avatar">${token ? "工" : "演"}</span></div></div>
  <div class="wrap">${page !== 1 && busy() ? `<div class="queue">${badge(t.status)} ${esc(verbs[t.jobs?.[0]?.action])} ${t.status === "queued" ? button("cancel", "取消排队", "close", "link") : ""}</div>` : ""}${t && page === 1 ? editor() : subpage()}</div></main>`;
  drawHead();
}
function editor() {
  const t = active,
    d = t.details || {},
    h = historyOf(),
    l = line(),
    latest = t.jobs?.[0],
    lock = h.locked;
  const dims = l?.canvas || {},
    issue =
      latest?.progress?.error || Object.values(latest?.progress?.steps || {}).find((s) => s.error)?.error;
  return `<div class="heading"><div class="title"><div><button class="chooser" data-act="switch" title="切换任务"><h1>${esc(t.name)}</h1>${icon("down", 20)}</button>${badge(t.status === "inspected" && d.preflight && !d.preflight.ok ? "预检需处理" : t.status)}</div>
  <div class="meta">${h.current ? `<button data-act="nav:4">${icon(lock ? "lock" : "clock", 14)}V${fmt(h.current)}</button>` : ""}
  ${dims.width ? `<span>${dims.width} × ${dims.height}</span>` : ""}${l ? `<span>${clock(l.duration_s)}</span>` : ""}
  <span>${esc(t.recipe?.preset?.split("@")[0] || "自定义方案")}</span></div></div>
  <div class="buttons">${button("preflight", "运行预检", "shield", "", busy() || !t.recipe)}${t.status === "queued" ? button("cancel", "取消排队", "close") : button("run", t.status === "running" ? "制作中" : lock ? "版本已锁定" : h.current ? "继续制作" : "开始制作", lock ? "lock" : "play", "primary", busy() || lock || !t.recipe)}</div></div>
  ${issue || d.warning ? `<div class="warn">${icon("info")}${esc(issue || d.warning)}</div>` : ""}
  <div class="work"><section class="timeline">${timelineView(l)}</section>${workflow()}</div>
  <section class="panel bottom">${logs()}</section>`;
}
function wave(seed) {
  let path = "";
  for (let i = 0; i < 420; i++) {
    seed = (seed * 16807) % 2147483647;
    const h =
      1 + Math.abs(Math.sin(i / 11) * Math.sin(i / 31) * 5 + Math.sin(i / 4) * 3) + (seed / 2147483647) * 6;
    path += `M${i * 2} ${14 - h}v${2 * h}`;
  }
  return `<svg class="wave" viewBox="0 0 840 28" preserveAspectRatio="none"><path d="${path}" stroke="currentColor" stroke-width="1.4"/></svg>`;
}
function timelineView(l) {
  if (!l?.duration_s) return empty("暂无可预览的时间轴。运行预检读取母稿，合成后显示全部轨道。");
  const d = l.duration_s,
    tracks = l.tracks.filter((t) => t.ranges.length),
    step =
      [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 1800, 3600].find(
        (n) => n >= d / 9 / zoom,
      ) || Math.ceil(d / 8);
  let marks = "";
  for (let i = 0; i < d - step * 0.3; i += step)
    marks += `<span style="left:${(i / d) * 100}%">${step < 1 ? i.toFixed(2) : clock(i)}</span>`;
  const rows = tracks
    .map((t, i) => {
      const color = colors[t.kind] || "#aec6da";
      return `<div class="rail" style="--ink:${color}">${t.ranges
        .map((r, j) => {
          const w = Math.max(0.1, ((r.end_s - r.start_s) / d) * 100);
          return `<button class="clip ${esc(t.kind)}" data-act="clip:${i}:${j}" title="${esc(r.label)} · ${clock(r.start_s)} – ${clock(r.end_s)}" style="left:${(100 * r.start_s) / d}%;width:calc(${w}% - 2px)">${["voice", "audio", "sfx"].includes(t.kind) ? (token ? icon("wave", 14) : wave(41 + j)) : t.kind === "subtitles" ? "<b></b>" : esc(r.label)}</button>`;
        })
        .join("")}</div>`;
    })
    .join("");
  return `<header><div><h2>时间轴</h2><span class="trackcount">${tracks.length} 轨</span></div>
  <div class="controls">${small("prev", "prev", "上一片段")}<button class="play" data-act="play" aria-label="播放时间轴游标">${icon("play", 16)}</button>${small("next", "next", "下一片段")}</div>
  <div class="zoom">${small("minus", "minus", "缩小", zoom <= 1)}<span>${zoom * 100}%</span>${small("plus", "plus", "放大", zoom >= 4)}<em></em>${small("expand", "expand", "展开时间轴")}</div></header>
  <div class="tracks"><div class="legend"><div class="time">${clock(selectedTime)}.00</div>${tracks.map((t) => `<div>${icon(glyphs[t.kind] || "layers", 15)}<span>${esc(t.label)}</span></div>`).join("")}</div>
  <div class="scroll"><div class="strip" style="width:${zoom * 100}%;--tick:${(100 * step) / d}%"><div class="ruler" title="单击定位">${marks}</div>${rows}<div class="head"></div></div></div></div>
  <footer><span>${icon("activity", 15)} ${active.details?.timeline ? "合成时间轴" : "母稿预检"} ${token ? "" : "· 模拟波形"}</span><span>${icon("clock", 14)} 总时长 ${clock(d)}</span></footer>`;
}
function nowSteps() {
  const j = active.jobs?.[0];
  return j &&
    Object.keys(j.progress?.steps || {}).length &&
    ["running", "waiting", "failed", "generated"].includes(j.status)
    ? j.progress.steps
    : active.details?.current_steps || {};
}
function workflow() {
  const steps = nowSteps(),
    order = active.recipe?.order || Object.keys(steps),
    done = order.filter((m) => steps[m]?.status === "done").length;
  return `<section class="panel pipeline"><header><h2>制作流程</h2><span>${done} / ${order.length}</span></header>
  <div class="progress"><b style="width:${(done / Math.max(1, order.length)) * 100}%"></b></div><div class="flow">
  ${order
    .map((m) => {
      const s = steps[m] || {};
      return `<div class="step ${esc(s.status)}"><span class="status">${s.status === "done" ? icon("check", 12) : s.status === "failed" ? "!" : ""}</span>
    <button class="name" data-act="step:${m}">${esc(labels[m] || m)}</button><span class="duration">${s.reused ? "已复用" : s.status === "done" ? seconds(s.elapsed_ms) : statuses[s.status] || "待执行"}</span>
    ${small("rerun:" + m, "refresh", "返工 · " + (labels[m] || m), busy() || historyOf().locked || !active.recipe)}</div>`;
    })
    .join("")}
  </div><footer>${icon("bolt", 15)} 已复用 ${Object.values(steps).filter((x) => x.reused).length} 个模块 <button data-act="nav:4">版本记录 ${icon("right", 14)}</button></footer></section>`;
}
function table(cols, rows) {
  return rows.length
    ? `<div class="table"><table><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
    : empty("暂无记录");
}
function logs() {
  const issues = line()?.issues || [],
    jobs = active.jobs || [],
    steps = active.details?.current_steps || nowSteps();
  const tabs = ["运行记录", "产物文件", "时间轴检查"];
  let body;
  if (tab === 0)
    body = table(
      ["操作", "执行节点", "开始时间", "耗时", "状态", ""],
      jobs.map((j, i) => [
        esc((verbs[j.action] || j.action) + (j.module ? " · " + (labels[j.module] || j.module) : "")),
        esc(j.node),
        dateTime(j.created * 1000),
        j.finished ? seconds((j.finished - (j.started || j.created)) * 1000) : "—",
        badge(j.status),
        button("job:" + i, "详情", "right", "link"),
      ]),
    );
  if (tab === 1)
    body = table(
      ["模块", "产物", "位置", ""],
      Object.entries(steps).flatMap(([m, s]) =>
        Object.entries(s.outputs || {}).map(([k, v]) => [
          esc(labels[m]),
          esc(k),
          `<code>${esc(v)}</code>`,
          small("copy", "copy", "复制路径"),
        ]),
      ),
    );
  if (tab === 2)
    body = issues.length
      ? table(
          ["级别", "检查项", "说明"],
          issues.map((v) => [v.severity === "block" ? "阻塞" : "复核", esc(v.code), esc(v.message)]),
        )
      : empty(line() ? "当前时间轴未发现结构冲突，播放和听审仍需人工完成" : "合成或预检后显示");
  return `<header><div class="tabs">${tabs.map((t, i) => `<button data-act="tab:${i}" class="${tab === i ? "current" : ""}">${t} ${i === 2 ? `<span>${issues.length}</span>` : ""}</button>`).join("")}</div>${small("refresh", "refresh", "刷新运行记录")}</header>${body}`;
}
function subpage() {
  const t = active,
    h = historyOf(),
    lib = t?.details?.library || {};
  let body = "",
    sub = t?.name || "暂无任务";
  if (page === 0 || !t) {
    sub = token ? "从已发布配置添加任务" : "本地演示项目";
    body = table(
      ["任务名称", "项目", "执行节点", "状态", ""],
      tasks.map((x, i) => [
        esc(x.name),
        esc(x.project),
        esc(x.node),
        badge(x.status),
        button("select:" + i, "打开", "right", "link"),
      ]),
    );
    if (token) body += `<div class="pad">${button("add", "添加已发布任务", "plus")}</div>`;
  } else if (page === 2) {
    const assets = lib.assets || [];
    sub += ` · ${assets.length} 个素材 · ${lib.reused_count || 0} 个已复用 · ${
      Object.entries(lib.costs_by_currency || {})
        .map(([k, v]) => k + " " + v)
        .join(" / ") || "未登记费用"
    }`;
    body =
      `<div class="pad"><input id="filter" placeholder="搜索素材名、类型或标签" aria-label="搜索素材"></div>` +
      table(
        ["文件", "类型", "标签", "大小", "复用", ""],
        assets.map((a) => [
          `<code>${esc(a.path)}</code>`,
          esc(labels[a.category] || a.category),
          esc((a.tags || []).join(" · ")),
          size(a.size_bytes),
          a.reused ? "已复用" : "首次使用",
          small("copy", "copy", "复制素材位置"),
        ]),
      );
  } else if (page === 3) {
    const local = [
      { id: "clinical-blue", label: "临床蓝 · 完整包装", version: "1.0.0" },
      { id: "editorial-dark", label: "深色 · 精简包装", version: "1.0.0" },
    ];
    const list = token ? templates : local;
    body =
      table(
        ["包装模板", "版本", "标识", "任务配置"],
        list.map((p) => [
          esc(p.label),
          esc(p.version),
          esc(p.id),
          t.recipe?.preset === p.id + "@" + p.version ? "当前使用" : "可用",
        ]),
      ) +
      table(
        ["视觉主题", "版本", "继承关系"],
        (token ? themes : local).map((p) => [
          esc(p.label),
          esc(p.version),
          esc(p.lineage?.map((l) => l.ref).join(" → ") || p.id),
        ]),
      ) +
      (namebars.length
        ? table(
            ["人名条布局", "方向", "标识"],
            namebars.map((v) => [esc(v.label), v.layout === "vertical" ? "竖排" : "横排", esc(v.id)]),
          )
        : "") +
      '<p class="pad">模板由执行节点的任务文件指定。更改方案后重新发布并运行预检，可确认哪些模块需要更新。</p>';
  } else if (page === 4) {
    const rows = h.versions || [];
    sub += ` · 工作版本 ${h.current ? "V" + fmt(h.current) : "—"} · ${h.locked ? "已锁定" : "未锁定"} · ${h.accepted ? "已验收 V" + fmt(h.accepted) : "暂无有效验收记录"}`;
    body = table(
      ["版本", "创建时间", "模板", "状态", "操作"],
      rows.map((v) => [
        `<b>V${fmt(v.id)}</b>　${esc(v.label)} ${small("label:" + v.id, "edit", "重命名")}`,
        dateTime(v.created),
        esc(v.preset || "自定义"),
        [
          v.id === h.current ? "当前" : "",
          v.id === h.last_success ? "最近成功" : "",
          v.id === h.accepted ? "人工已验收" : "",
        ]
          .filter(Boolean)
          .join(" · "),
        `<div class="buttons">${button("compare:" + v.id, "对比", "", "link", rows.length < 2)}${v.id === h.current ? button((h.locked ? "unlock:" : "lock:") + v.id, h.locked ? "解锁" : "锁定", "lock", "link", busy()) : button("restore:" + v.id, "切换", "clock", "link", h.locked || busy())}${button("fork:" + v.id, "从此版制作", "", "link", h.locked || busy())}</div>`,
      ]),
    );
  } else if (page === 5) {
    const list = token
      ? projects
      : [{ node: t.node, project: t.project, online: true, recipes: { demo: t.recipe } }];
    body = table(
      ["执行节点", "项目", "状态", "环境", "剩余空间"],
      list.map((n) => {
        const c = Object.values(n.recipes)[0]?.capabilities;
        return [
          esc(n.node),
          esc(n.project),
          n.online ? "在线" : "离线",
          c
            ? esc(
                [c.platform, "Python " + c.python, ...["node", "ffmpeg", "ffprobe"].filter((k) => c[k])].join(
                  " · ",
                ),
              )
            : "未发布任务",
          c ? size(c.disk_free_bytes) : "—",
        ];
      }),
    );
  }
  return `<div class="heading"><div><h1>${nav[t ? page : 0][1]}</h1><p>${esc(sub)}</p></div>${t ? button("nav:1", "回到工作台", "back") : ""}</div><section class="panel">${body}</section>`;
}
function drawHead() {
  const l = line(),
    el = $(".head");
  if (!el || !l?.duration_s) return;
  selectedTime = Math.min(l.duration_s, Math.max(0, selectedTime));
  el.style.left = (100 * selectedTime) / l.duration_s + "%";
  $(".time").textContent = clock(selectedTime) + "." + fmt(Math.floor((selectedTime % 1) * 100));
}
function pause() {
  cancelAnimationFrame(timer);
  timer = 0;
  if ($(".play")) $(".play").innerHTML = icon("play", 16);
}
function play() {
  if (timer) return pause();
  const d = line().duration_s;
  if (selectedTime >= d) selectedTime = 0;
  last = performance.now();
  $(".play").innerHTML = icon("pause", 16);
  const tick = (now) => {
    selectedTime += (now - last) / 1000;
    last = now;
    drawHead();
    if (selectedTime >= d) return pause();
    timer = requestAnimationFrame(tick);
  };
  timer = requestAnimationFrame(tick);
}
function showPreflight(report) {
  const rows = Object.entries(report.steps).map(([k, v]) => [
    esc(labels[k] || k),
    esc({ run: "重做", reuse: "复用", blocked: "阻塞" }[v.action]),
    esc(v.reason),
  ]);
  modal(
    report.ok ? "预检完成" : "预检发现阻塞项",
    `<p>${token ? "节点检查" : "演示结果"} · ${rows.filter((x) => x[1] === "reuse").length} 个模块可复用 · 最多新增 ${report.estimated_ai.icons_upper_bound} 次图标生成</p>
    ${report.checks.map((c) => `<div class="checkrow ${esc(c.status)}">${icon(c.status === "ok" ? "checkCircle" : "info", 16)}<b>${esc(c.name)}</b><span>${esc(c.detail)}</span></div>`).join("")}${table(["模块", "计划", "原因"], rows)}`,
    button("close", "知道了", "", "primary"),
  );
}
function describeJob(j) {
  if (j.progress?.details?.preflight) return showPreflight(j.progress.details.preflight);
  modal(
    verbs[j.action] || j.action,
    `<p>${badge(j.status)}　${dateTime(j.created * 1000)} · ${esc(j.node)}</p><p>${esc(j.progress?.error)}</p>` +
      table(
        ["模块", "状态", "耗时 / 原因"],
        Object.entries(j.progress?.steps || {}).map(([m, s]) => [
          esc(labels[m] || m),
          esc(s.reused ? "已复用" : statuses[s.status]),
          esc(s.error || seconds(s.elapsed_ms)),
        ]),
      ),
  );
}
function confirmAction(action, module, version_id) {
  const h = historyOf();
  pendingAction = { action, module, version_id };
  const text = {
    restore: "切换工作版本前会重新校验产物。保留全部历史，不改动交付清单和人工验收。",
    lock: "锁定当前工作版本后，制作和切换操作将暂停，直至手动解锁。",
    unlock: "解锁后可以继续制作和切换工作版本。",
    label: "输入版本名称",
    rerun:
      module === "register"
        ? "这将以本次草稿重新登记，可能替换清单中手工修改的文件引用。"
        : "强制重做选中模块，按依赖关系更新下游，保留历史产物。",
    run: "按当前任务配置生成新产物。",
    resume: version_id
      ? "沿用所选版本的有效产物，按当前配置和输入继续制作。"
      : "复核已有结果，仅执行需要更新的模块。",
  };
  const production = ["run", "rerun", "resume"].includes(action);
  modal(
    verbs[action] + (module ? " · " + labels[module] : "") + (version_id ? " · V" + fmt(version_id) : ""),
    `<p>${esc(text[action])}</p>${action === "label" ? `<input id="label" maxlength="80" placeholder="输入新名称" value="${esc(h.versions.find((v) => v.id === version_id)?.label)}">` : ""}
     ${production ? '<label>队列优先级 <select id="priority"><option value="0">普通</option><option value="5">优先</option><option value="9">紧急</option></select></label>' : ""}
     ${production && active.recipe?.auto_generate ? '<div class="warn">此配置启用图标自动生成，缓存缺失时可能产生费用。</div>' : ""}
     ${token ? "" : "<p>演示模式仅修改当前页面的示例数据。</p>"}`,
    button("close", "取消") + button("confirm", "确认" + verbs[action], "check", "primary"),
  );
}
function simulate(data) {
  const t = active,
    d = t.details,
    h = d.history,
    v = data.version_id;
  const j = {
    ...data,
    id: "example-" + Date.now(),
    created: Date.now() / 1000,
    finished: Date.now() / 1000,
    node: t.node,
    status: "updated",
    progress: { steps: {} },
  };
  if (data.action === "preflight") {
    const report = {
      ok: true,
      checks: [
        { status: "ok", name: "素材与字体", detail: "全部就绪" },
        { status: "ok", name: "时间轴", detail: "无结构冲突" },
      ],
      steps: Object.fromEntries(t.recipe.order.map((m) => [m, { action: "reuse", reason: "示例缓存有效" }])),
      estimated_ai: { icons_upper_bound: 0 },
    };
    j.status = "inspected";
    j.progress.details = { preflight: report };
    d.preflight = report;
    showPreflight(report);
  } else if (data.action === "lock" || data.action === "unlock") h.locked = data.action === "lock";
  else if (data.action === "label") h.versions.find((x) => x.id === v).label = data.label;
  else if (data.action === "restore") {
    h.current = v;
    d.current_steps = t.jobs.find((x) => x.progress?.id === v)?.progress.steps || {};
  } else {
    const base = h.versions.find((x) => x.id === (v || h.current)),
      id = h.last_success + 1;
    h.current = h.last_success = id;
    const modules = { ...base.modules },
      steps = structuredClone(d.current_steps);
    for (const [m, s] of Object.entries(steps)) {
      s.reused = !data.module || t.recipe.order.indexOf(m) < t.recipe.order.indexOf(data.module);
      if (!s.reused) {
        modules[m] = s.attempt = m + id;
        s.outputs.file = "演示项目 / V" + fmt(id) + " / " + m + ".json";
      }
    }
    d.current_steps = steps;
    h.versions.unshift({
      ...base,
      id,
      modules,
      created: new Date().toISOString(),
      label: verbs[data.action],
    });
    j.status = "generated";
    j.progress = { steps, id };
    j.finished += 1.5;
  }
  t.jobs.unshift(j);
  t.status = j.status;
  render();
  if (j.status !== "inspected") toast("演示操作已完成");
}
async function request(path, body, key) {
  const response = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + token,
      ...(body ? { "Content-Type": "application/json" } : {}),
      ...(key ? { "Idempotency-Key": key } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  if (!response.ok) {
    const d = await response.json().catch(() => ({}));
    throw new Error(typeof d.detail === "string" ? d.detail : "请求失败 " + response.status);
  }
  return response.json();
}
async function refresh(selectId = active?.id) {
  if (!token) return render();
  const id = ++refreshId;
  const [p, rows, presets, palette, styles] = await Promise.all(
    ["projects", "tasks", "templates", "themes", "namebar-styles"].map((n) => request(n)),
  );
  if (id !== refreshId) return;
  const list = rows.map((x) => {
    const n = p.find((v) => v.project === x.project);
    return { ...x, node: n?.node, online: n?.online, recipe: n?.recipes[x.name] };
  });
  const t = list.find((x) => x.id === selectId) || list[0];
  if (t)
    [t.details, t.jobs] = await Promise.all([
      request("tasks/" + t.id + "/workspace"),
      request("tasks/" + t.id + "/jobs?compact=true"),
    ]);
  if (id !== refreshId) return;
  projects = p;
  tasks = list;
  templates = presets;
  themes = palette;
  namebars = styles;
  active = t;
  if (!t) page = 0;
  render();
}
let watched = null;
async function submit(data) {
  if (!token) return simulate(data);
  if (busy()) throw new Error("当前任务已有操作正在执行");
  const t = active;
  const job = await request(
    "tasks/" + t.id + "/actions",
    { ...data, revision: t.recipe.revision },
    crypto.randomUUID(),
  );
  watched = job.id;
  t.status = job.status;
  t.job_id = job.id;
  t.jobs.unshift(job);
  render();
  toast("已进入执行队列");
}
async function poll() {
  if (!token || !busy() || loading || document.hidden) return;
  const t = active;
  try {
    const job = await request("jobs/" + t.job_id);
    if (t !== active || !token) return;
    if (["queued", "running"].includes(job.status)) {
      if (t.status !== job.status || t.jobs[0].heartbeat !== job.heartbeat) {
        t.status = job.status;
        t.jobs[0] = job;
        render();
      }
    } else {
      await refresh(t.id);
      if (watched === job.id && active?.id === t.id) {
        watched = null;
        if (job.status === "inspected") showPreflight(job.progress.details.preflight);
        else toast(job.progress?.error || statuses[job.status]);
      }
    }
  } catch (e) {
    toast(e.message);
  }
}
setInterval(poll, 1700);
function addRecipe() {
  const choices = projects.flatMap((n) =>
    Object.keys(n.recipes)
      .filter((k) => !tasks.some((t) => t.name === k && t.project === n.project))
      .map((name) => ({ name, project: n.project })),
  );
  modal(
    "添加已发布任务",
    choices.length
      ? choices.map((x, i) => button("create:" + i, x.project + " / " + x.name, "plus", "option")).join("")
      : empty("没有新任务可添加，请先在执行节点发布任务文件"),
  );
  dialog.choices = choices;
}
function compare(v, b) {
  const versions = historyOf().versions,
    other = b || versions.find((r) => r.id !== v.id);
  comparing = v;
  const names = new Set([...Object.keys(other.modules), ...Object.keys(v.modules)]);
  modal(
    "对比版本",
    `<label>V${fmt(v.id)} 对比 <select id="compare">${versions
      .filter((x) => x !== v)
      .map(
        (x) =>
          `<option value="${x.id}" ${x === other ? "selected" : ""}>V${fmt(x.id)} ${esc(x.label)}</option>`,
      )
      .join("")}</select></label>` +
      table(
        ["模块", "产物变化"],
        Array.from(names, (m) => [
          esc(labels[m] || m),
          !other.modules[m]
            ? "新增"
            : !v.modules[m]
              ? "移除"
              : other.modules[m] === v.modules[m]
                ? "相同"
                : "已更新",
        ]),
      ),
  );
}
async function handle(e) {
  const el = e.target.closest("[data-act]");
  if (!el) {
    if (!e.target.closest("aside")) document.body.classList.remove("menu");
    if (e.target.closest(".strip")) {
      const box = $(".strip").getBoundingClientRect();
      selectedTime = (line().duration_s * (e.clientX - box.left)) / box.width;
      drawHead();
    }
    return;
  }
  const [a, b, c] = el.dataset.act.split(":"),
    id = Number(b);
  if (a === "close") {
    dialog.close();
    return;
  }
  if (a === "play") return play();
  if (a === "menu") {
    document.body.classList.toggle("menu");
    return;
  }
  if (a === "copy") {
    const txt = el.closest("tr").querySelector("code").textContent;
    try {
      await navigator.clipboard.writeText(txt);
      toast("路径已复制");
    } catch {
      modal("文件位置", `<code>${esc(txt)}</code>`);
    }
    return;
  }
  if (loading) return;
  pause();
  if (["prev", "next"].includes(a)) {
    const starts = line()
      .tracks.flatMap((t) => t.ranges.map((r) => r.start_s))
      .sort((a, b) => a - b);
    selectedTime =
      a === "next"
        ? (starts.find((v) => v > selectedTime + 0.01) ?? line().duration_s)
        : (starts.reverse().find((v) => v < selectedTime - 0.01) ?? 0);
    drawHead();
    return;
  }
  if (a === "clip") {
    const t = line().tracks.filter((t) => t.ranges.length)[id],
      r = t.ranges[Number(c)];
    selectedTime = r.start_s;
    drawHead();
    const m = t.kind === "video" ? "roughcut" : t.kind;
    modal(
      t.label,
      `<h3>${esc(r.label)}</h3><p>起点 ${r.start_s.toFixed(2)} 秒　终点 ${r.end_s.toFixed(2)} 秒　时长 ${(r.end_s - r.start_s).toFixed(2)} 秒</p>`,
      active.recipe?.order.includes(m)
        ? button("rerun:" + m, "返工此模块", "refresh", "", busy() || historyOf().locked || !active.recipe)
        : "",
    );
    return;
  }
  if (a === "expand") {
    document.body.classList.toggle("wide");
    return;
  }
  if (a === "minus" || a === "plus") {
    zoom = Math.max(1, Math.min(4, zoom + (a === "plus" ? 1 : -1)));
    render();
    $(".scroll").scrollLeft =
      ($(".strip").clientWidth * selectedTime) / line().duration_s - $(".scroll").clientWidth / 2;
    return;
  }
  if (a === "tab") {
    tab = id;
    $(".bottom").innerHTML = logs();
    return;
  }
  if (a === "nav") {
    page = id;
    document.body.classList.remove("menu", "wide");
    render();
    return;
  }
  if (a === "switch") {
    modal(
      "切换任务",
      tasks
        .map((x, i) =>
          button("select:" + i, x.project + " / " + x.name, x === active ? "check" : "film", "option"),
        )
        .join("") + (token ? button("add", "添加任务", "plus", "option") : ""),
    );
    return;
  }
  if (a === "job") {
    const j = active.jobs[id];
    return describeJob(token && j.action === "preflight" ? await request("jobs/" + j.id) : j);
  }
  if (a === "compare") return compare(historyOf().versions.find((v) => v.id === id));
  if (a === "step") {
    const s = nowSteps()[b] || {};
    return modal(
      labels[b],
      `<p>${esc(statuses[s.status] || "待执行")} · ${s.reused ? "已复用" : seconds(s.elapsed_ms)}</p><p>${esc(s.error)}</p>` +
        Object.entries(s.outputs || {})
          .map(([k, v]) => `<p>${esc(k)}</p><code>${esc(v)}</code>`)
          .join(""),
      button("rerun:" + b, "返工模块", "refresh", "", busy() || historyOf().locked || !active.recipe),
    );
  }
  if (a === "connect") {
    if (token)
      return modal(
        "断开后台连接",
        "关闭本页的连接并清除内存中的令牌。已提交的任务将继续执行。",
        button("disconnect", "断开连接"),
      );
    if (location.protocol === "file:")
      return modal(
        "连接后台",
        '<p>当前打开的是离线演示。启动本机调度服务后，在服务页面输入操作端令牌。</p><a href="http://127.0.0.1:8765/studio/" target="_blank" rel="noopener">打开本机工作台 ↗</a>',
      );
    return modal(
      "连接后台",
      '<p>使用当前服务的操作端令牌。令牌只保留在本页内存，刷新后需重新连接。</p><input type="password" placeholder="WORKBENCH_TOKEN" id="token" autocomplete="off">',
      button("login", "连接", "connect", "primary"),
    );
  }
  if (a === "add") return addRecipe();
  if (a === "run") return confirmAction(historyOf().current ? "resume" : "run");
  if (a === "rerun") return confirmAction("rerun", b);
  if (["restore", "lock", "unlock", "label", "fork"].includes(a))
    return confirmAction(a === "fork" ? "resume" : a, undefined, id);
  loading = true;
  try {
    if (a === "login") {
      token = $("#token").value.trim();
      if (!token) throw new Error("请输入操作端令牌");
      try {
        selectedTime = 0;
        await refresh();
        dialog.close();
        if (!tasks.length) addRecipe();
      } catch (err) {
        token = "";
        throw err;
      }
    }
    if (a === "disconnect") {
      ++refreshId;
      token = "";
      tasks = demo;
      active = tasks[0];
      projects = [];
      templates = [];
      themes = [];
      namebars = [];
      page = 1;
      watched = null;
      dialog.close();
      render();
    }
    if (a === "create") {
      const t = await request("tasks", dialog.choices[id]);
      dialog.close();
      page = 1;
      selectedTime = 0;
      await refresh(t.id);
    }
    if (a === "refresh") {
      await refresh();
      toast("已刷新");
    }
    if (a === "select") {
      dialog.close();
      selectedTime = 0;
      zoom = 1;
      page = 1;
      tab = 0;
      document.body.classList.remove("wide");
      if (token) await refresh(tasks[id].id);
      else {
        active = tasks[id];
        render();
      }
    }
    if (a === "cancel") {
      await request("jobs/" + active.job_id + "/cancel", {});
      await refresh();
      toast("已取消排队");
    }
    if (a === "preflight") await submit({ action: "preflight" });
    if (a === "confirm") {
      const data = { ...pendingAction, priority: Number($("#priority")?.value || 0) };
      if (data.action === "label") {
        data.label = $("#label").value.trim();
        if (!data.label) throw new Error("请输入版本名称");
      }
      dialog.close();
      await submit(data);
    }
  } finally {
    loading = false;
  }
}
document.addEventListener("click", (e) =>
  handle(e).catch((err) => {
    if (dialog.open) {
      dialog.querySelector(".error")?.remove();
      dialog
        .querySelector("section")
        .insertAdjacentHTML("beforeend", `<p class="error">${esc(err.message)}</p>`);
    } else toast(err.message);
  }),
);
document.addEventListener("input", (e) => {
  if (e.target.id === "filter")
    document
      .querySelectorAll("tbody tr")
      .forEach(
        (r) => (r.hidden = !r.textContent.toLowerCase().includes(e.target.value.trim().toLowerCase())),
      );
});
document.addEventListener("change", (e) => {
  if (e.target.id === "compare")
    compare(
      comparing,
      historyOf().versions.find((v) => v.id === Number(e.target.value)),
    );
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.body.classList.remove("wide", "menu");
  if (e.key === "Enter" && e.target.id === "token") dialog.querySelector("[data-act=login]").click();
  if (e.code === "Space" && e.target === document.body && !dialog.open && $(".play")) {
    e.preventDefault();
    play();
  }
});
render();
