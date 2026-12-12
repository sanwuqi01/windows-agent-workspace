"use strict";
const $ = (selector) => document.querySelector(selector);
const colors = {
  video: "#aaaaff",
  subtitles: "#c7d8ec",
  highlights: "#dea8fc",
  chapter: "#f3c46a",
  kinetic: "#81dfcd",
  sfx: "#f3a9bf",
  shots: "#74ded4",
  audio: "#90b4ff",
  icons: "#ffa08a",
  namebar: "#b7e489",
};
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const pad = (v) => String(v).padStart(2, "0");
function time(value, fraction = true) {
  const cs = Math.round(value * 100);
  return (
    pad(Math.floor(cs / 6000)) + ":" + pad(Math.floor(cs / 100) % 60) + (fraction ? "." + pad(cs % 100) : "")
  );
}
function size(bytes) {
  if (bytes == null) return "缺失或不可读";
  const index = Math.min(3, Math.floor(Math.log2(Math.max(1, bytes)) / 10));
  return (bytes / 1024 ** index).toFixed(index ? 1 : 0) + " " + ["B", "KB", "MB", "GB"][index];
}
let tasks = [],
  active,
  index = [],
  timeNow = 0,
  zoom = 1,
  playing = 0,
  toastTimer;
function toast(message) {
  const box = $("#toast");
  box.textContent = message;
  box.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("show"), 2200);
}
async function refresh() {
  $("#refresh").disabled = true;
  try {
    const response = await fetch("data", { cache: "no-store", signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw Error();
    const data = await response.json();
    tasks = data.tasks;
    $("#stamp").textContent = data.updated + " 读取";
    $("#notice").textContent = data.notes.join("  ") || (tasks.length ? "" : "清单中没有可查看的任务。");
    $("#picker").innerHTML = tasks.map((t, i) => `<option value="${i}">${esc(t.title)}</option>`).join("");
    let group;
    $("nav").innerHTML = tasks
      .map((t, i) => {
        const label = t.group || (t.source === "分期计划" ? t.batch : "合并工程包");
        const divider = group === label ? "" : `<p>${esc(label)}</p>`;
        group = label;
        return (
          divider +
          `<button data-task="${i}" title="${esc(t.title)}"><strong>${esc(t.title.replace(/^(\d+)_/, "$1  "))}</strong>
        <span>${t.duration_s ? time(t.duration_s, false) : "—"}</span></button>`
        );
      })
      .join("");
    select(
      Math.max(
        0,
        tasks.findIndex((t) => t.id === active?.id),
      ),
    );
  } catch {
    $("#notice").textContent =
      "本次读取失败。" +
      (active ? "下方保留上次数据。" : "") +
      "请重试，或双击桌面上对应的图标重新连接。";
  } finally {
    $("#refresh").disabled = false;
  }
}
function select(number) {
  stop();
  const task = tasks[number];
  if (!task) {
    active = null;
    $("#project").replaceChildren();
    return;
  }
  if (task.id !== active?.id) {
    timeNow = 0;
    zoom = 1;
  }
  active = task;
  $("#picker").value = String(number);
  document.querySelectorAll("nav button").forEach((b, i) => b.classList.toggle("active", i === number));
  const captions = task.tracks.filter((t) => t.kind === "subtitles");
  index = (captions.length ? captions : task.tracks)
    .flatMap((t) => t.ranges)
    .sort((a, b) => a.start_s - b.start_s);
  const notes = [task.draft, ...task.notes].filter(Boolean);
  const count = task.files.filter((f) => f.size != null).length;
  $("#project").innerHTML = `
    <div class="heading"><div class="title"><div>
      <h1>${esc(task.title.replace(/^(\d+)_/, "第 $1 期 · "))}</h1><b class="source">${esc(task.source)}</b>
    </div><p>${esc(task.batch)} ${notes.length ? "　·　" + esc(notes.join(" ")) : ""}</p></div></div>
    <div class="work">
      <section class="timeline"></section>
      <section class="panel words"><header><h2>${captions.length ? "字幕定位" : "片段定位"}</h2><span>${index.length} 条</span></header>
        <div id="lines">${index.map((r, i) => `<button data-line="${i}"><time>${time(r.start_s)}</time>${esc(r.label)}</button>`).join("") || "<p>暂无可定位片段</p>"}</div>
      </section>
    </div>
    <section class="panel files"><header><h2>产物与来源 <span>${count} / ${task.files.length} 可访问</span></h2>
      <input type="search" id="filter" placeholder="筛选文件名或类型" aria-label="筛选文件名或类型" /></header>
      <div id="results"></div>
    </section>`;
  window.studioStage?.select(task);
  $("#filter").oninput = showFiles;
  showFiles();
  draw();
}
function showFiles() {
  const query = $("#filter").value.trim().toLowerCase();
  $("#results").innerHTML =
    active.files
      .map((f, i) => {
        if (!(f.label + " " + f.path).toLowerCase().includes(query)) return "";
        return `<div class="fileRow"><b>${esc(f.label)}</b><div><strong>${esc(f.path.split(/[\\/]/).pop())}</strong>
      <small title="${esc(f.path)}">${esc(f.path)}</small></div>
      <span class="${f.size == null ? "missing" : ""}">${size(f.size)}</span>
      <button data-copy="${i}" class="link">复制路径</button></div>`;
      })
      .join("") || "<p>没有匹配的文件。</p>";
}
function draw() {
  const { duration_s: d, tracks } = active;
  if (!d || !tracks.length) {
    $(".timeline").innerHTML = "<p>没有可读取的时间轴</p>";
    return;
  }
  const step =
    [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600].find((v) => v >= d / (zoom * 9)) ||
    Math.ceil(d / 8);
  let ticks = "";
  for (let t = 0; t < d - step * 0.35; t += step)
    ticks += `<span style="left:${(100 * t) / d}%">${step < 1 ? t.toFixed(1) : time(t, false)}</span>`;
  $(".timeline").innerHTML = `
    <header><div><h2>时间轴</h2><span class="trackcount">${tracks.length} 轨</span></div>
      <div class="controls"><button class="icon" data-skip="-1" aria-label="上一条">◀│</button>
      <button class="play" aria-label="播放或暂停游标" title="只移动游标，空格暂停">▶</button>
      <button class="icon" data-skip="1" aria-label="下一条">│▶</button></div>
      <div class="zoom"><button class="icon" data-zoom="-1" aria-label="缩小" ${zoom <= 1 ? "disabled" : ""}>−</button><span>${zoom * 100}%</span>
      <button class="icon" data-zoom="1" aria-label="放大" ${zoom >= 6 ? "disabled" : ""}>＋</button></div>
    </header>
    <div class="tracks"><div class="legend"><div class="time"></div>${tracks.map((t) => `<div title="${esc(t.label)}"><i style="background:${colors[t.kind] || "#b0bdc4"}"></i><span>${esc(t.label)}</span></div>`).join("")}</div>
    <div class="scroll"><div class="strip" style="width:${zoom * 100}%;--tick:${(100 * step) / d}%">
      <div class="ruler">${ticks}</div>${tracks
        .map(
          (t, i) => `
        <div class="rail" style="--ink:${colors[t.kind] || "#b0bdc4"}">${t.ranges
          .map((r, j) => {
            const marker = r.end_s === r.start_s;
            const title = r.label + " · " + time(r.start_s) + (marker ? "" : " – " + time(r.end_s));
            const width = (100 * (r.end_s - r.start_s)) / d;
            return `<button class="clip ${esc(t.kind)} ${marker ? "point" : ""}" data-clip="${i},${j}" title="${esc(title)}" aria-label="${esc(title)}" style="left:${(100 * r.start_s) / d}%;width:${marker ? "4px" : "max(2px, calc(" + width + "% - 2px))"}">${!marker && width * zoom > 4 ? esc(r.label) : ""}</button>`;
          })
          .join("")}</div>`,
        )
        .join("")}
      <div class="head"></div>
    </div></div></div>
    <footer><span id="detail"></span><span>总时长 ${time(d)}</span></footer>`;
  seek(timeNow);
}
function seek(value, clip) {
  if (!$(".head")) return;
  const d = active.duration_s;
  timeNow = Math.max(0, Math.min(d, value));
  $(".time").textContent = time(timeNow);
  $(".head").style.left = (100 * timeNow) / d + "%";
  const strip = $(".scroll"),
    x = (timeNow / d) * $(".strip").clientWidth;
  if (x < strip.scrollLeft || x > strip.scrollLeft + strip.clientWidth - 25)
    strip.scrollLeft = Math.max(0, x - strip.clientWidth * 0.2);
  const pos = index.findIndex((r) => r.start_s <= timeNow && r.end_s > timeNow);
  const current = $("#lines .current");
  const next = $("#lines").children[pos];
  if (current !== next) {
    current?.classList.remove("current");
    next?.classList.add("current");
    if (next) {
      const list = $("#lines"),
        y = next.offsetTop - list.offsetTop;
      if (y < list.scrollTop || y + next.offsetHeight > list.scrollTop + list.clientHeight)
        list.scrollTop = Math.max(0, y - list.clientHeight * 0.35);
    }
  }
  $("#detail").textContent = clip || index[pos]?.label || "单击定位 · 空格移动游标";
}
function stop() {
  cancelAnimationFrame(playing);
  playing = 0;
  if ($(".play")) $(".play").textContent = "▶";
}
function toggle() {
  if (!$(".play")) return;
  if (playing) return stop();
  if (timeNow >= active.duration_s) seek(0);
  $(".play").textContent = "Ⅱ";
  const start = performance.now() - timeNow * 1000;
  function tick(now) {
    seek((now - start) / 1000);
    if (timeNow >= active.duration_s) return stop();
    playing = requestAnimationFrame(tick);
  }
  playing = requestAnimationFrame(tick);
}
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button");
  if (button?.id === "refresh") return refresh();
  if (button?.classList.contains("play")) return toggle();
  const a = button?.dataset || {};
  if (a.task != null) return select(Number(a.task));
  if (a.copy != null) {
    try {
      await navigator.clipboard.writeText(active.files[a.copy].path);
      toast("已复制完整路径");
    } catch {
      toast("复制失败，请选择文件路径手动复制。");
    }
    return;
  }
  if (!e.target.closest(".work")) return;
  stop();
  if (a.line != null) return seek(index[a.line].start_s);
  if (a.skip) {
    const value =
      a.skip === "1"
        ? (index.find((r) => r.start_s > timeNow + 0.001)?.start_s ?? active.duration_s)
        : (index.findLast((r) => r.start_s < timeNow - 0.001)?.start_s ?? 0);
    return seek(value);
  }
  if (a.zoom) {
    zoom += Number(a.zoom);
    return draw();
  }
  if (a.clip) {
    const [i, j] = a.clip.split(",");
    const t = active.tracks[i],
      r = t.ranges[j];
    return seek(r.start_s, t.label + " · " + button.title);
  }
  const strip = e.target.closest(".strip");
  if (strip) seek(((e.clientX - strip.getBoundingClientRect().left) / strip.clientWidth) * active.duration_s);
});
$("#picker").onchange = (e) => select(Number(e.target.value));
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.target.closest("input,select,button")) {
    e.preventDefault();
    if (!e.repeat) toggle();
  }
});
setInterval(() => fetch("ping").catch(() => {}), 30000);
refresh();
