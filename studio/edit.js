"use strict";
window.editPanel = (() => {
  const el = (id) => document.getElementById(id);
  const grid = el("taskChoices");
  const labels = {
    trim: "去气口",
    captions: "转写字幕",
    keywords: "重点词",
    motion: "文字动效",
    icons: "混元图标",
    draft: "剪映草稿",
  };
  const requiresDraft = ["keywords", "motion", "icons"];
  const packNames = {
    six: "通用六式",
    magazine: "杂志大字",
    ink: "暗字叠影",
    vermilion: "红白错位",
    hold: "金字留题",
    flash: "粉白快切",
    simple: "基础版",
  };
  const box = document.createElement("div");
  box.id = "editPanel";
  box.hidden = true;
  grid.before(box);
  box.innerHTML = `
 <div class="editTabs"><button id="editMode">剪辑制作</button><button id="toolsMode">检查与工具</button></div>
 <div id="editSetup">
   <div class="bundleTop"><button id="wholeEdit">整套剪辑</button><span id="bundleCount">可多选</span><button class="link" id="resetEdit">清空</button></div>
   <div id="editFeatures"></div>
   <div id="editSettings">
    <div id="motionSetting"><span>文字模板</span><select id="editPack" aria-label="文字动效模板"></select><button class="link" id="lookMotion">预览选版</button></div>
    <div id="iconSetting"><span>混元图标</span><select id="editStyle" aria-label="混元图标风格"></select>
      <select id="editLimit" aria-label="图标上限"><option value="1">最多 1 个</option><option selected value="3">最多 3 个</option><option value="5">最多 5 个</option><option value="8">最多 8 个</option></select>
      <button id="chooseArt" class="link">选图</button></div>
    <div id="reuseInfo" hidden><img alt="已选图标"><b></b><button class="link" id="autoArt">改用自动配图</button></div>
   </div>
   <div id="bundleHint"></div>
 </div>`;
  const pack = el("editPack"),
    style = el("editStyle"),
    limit = el("editLimit");
  for (const [id, name] of Object.entries(packNames)) pack.add(new Option(name, id));
  let features = new Set(),
    job,
    project,
    choose,
    art = null,
    expanded = true,
    tools = false,
    busy = false;
  const editChoice = { id: "edit", title: "剪辑制作", mode: "work", single: true };
  function commit() {
    tools = false;
    choose(features.size ? editChoice : null);
  }
  function add(name) {
    features.add(name);
    if (requiresDraft.includes(name)) {
      features.add("captions");
      features.add("draft");
    }
  }
  function remove(name) {
    features.delete(name);
    if (name === "captions" || name === "draft") for (const dep of requiresDraft) features.delete(dep);
    if (!features.has("icons")) art = null;
  }
  function clear() {
    features.clear();
    art = null;
  }
  function changeMode(next) {
    if (next === tools) return;
    tools = next;
    choose(!tools && features.size ? editChoice : null);
  }
  el("editMode").onclick = () => changeMode(false);
  el("toolsMode").onclick = () => changeMode(true);
  el("wholeEdit").onclick = () => {
    features = new Set(Object.keys(labels).filter((id) => id !== "motion" || project.edit_motion));
    commit();
  };
  el("resetEdit").onclick = () => {
    clear();
    commit();
  };
  for (const [id, name] of Object.entries(labels)) {
    const b = document.createElement("button");
    b.dataset.feature = id;
    b.innerHTML = "<i></i>" + name;
    b.onclick = () => {
      if (features.has(id)) remove(id);
      else add(id);
      commit();
    };
    el("editFeatures").append(b);
  }
  pack.onchange = () => commit();
  style.onchange = () => commit();
  limit.onchange = () => commit();
  el("lookMotion").onclick = () => {
    window.desktopMotion?.open();
    const frame = document.querySelector("#motion-dialog[open] iframe");
    if (frame && !frame.src.endsWith("#" + pack.value)) frame.src = "motion/preview.html#" + pack.value;
  };
  el("chooseArt").onclick = () => openLibrary("samples");
  const replaceArt = document.createElement("button");
  replaceArt.className = "link";
  replaceArt.textContent = "换图";
  replaceArt.onclick = () => openLibrary(scope);
  el("autoArt").before(replaceArt);
  el("autoArt").onclick = () => {
    art = null;
    commit();
  };
  const dialog = document.createElement("dialog");
  dialog.id = "iconLibrary";
  dialog.setAttribute("aria-label", "混元图标记录");
  dialog.innerHTML = `<header><div><h2>混元图标</h2><p id="iconIntro"></p></div><button class="icon" aria-label="关闭图标记录">✕</button></header>
 <div class="artTabs"><button data-scope="samples">生成记录</button><button data-scope="history">工程用图</button><button data-scope="current">本项目</button></div>
 <div class="artTools"><select aria-label="按来源筛选" id="artSource"></select><span id="artStats"></span></div>
 <div id="artList"></div>
 <footer><span id="artStatus"></span><button class="primary" id="useImage">复用这张图</button></footer>`;
  document.body.append(dialog);
  let library = [],
    scope = "samples",
    selectedArt,
    request = 0;
  dialog.querySelector(".icon").onclick = () => dialog.close();
  dialog.onclose = () => {
    request++;
    el("artList").replaceChildren();
  };
  function filtered(type) {
    return library.filter((r) =>
      type === "samples" ? !r.job : type === "current" ? r.job === project?.job && r.current : r.job,
    );
  }
  function stamp(n) {
    return (
      String(Math.floor(n / 60)).padStart(2, "0") +
      ":" +
      String(Math.floor(n % 60)).padStart(2, "0") +
      "." +
      String(Math.floor(n * 10) % 10)
    );
  }
  function selectArt(row, card) {
    selectedArt = row;
    for (const b of el("artList").children) b.setAttribute("aria-pressed", String(b === card));
    el("artStatus").textContent =
      row.title +
      " · " +
      [row.job && row.group, row.style].filter(Boolean).join(" · ") +
      (row.start != null ? " · " + stamp(row.start) : "");
    el("useImage").disabled = !row.asset || busy;
  }
  function listArt() {
    const group = el("artSource").value;
    const rows = filtered(scope).filter((r) => !group || (r.job ? r.group : r.style) === group);
    selectedArt = null;
    const canUse = job && !busy;
    el("useImage").hidden = !canUse;
    el("useImage").disabled = true;
    el("artStatus").textContent = canUse
      ? "选中一张后可带入本次剪辑，匹配原词时才使用。"
      : "从原素材项目打开，可选图复用。";
    el("artStats").textContent = rows.filter((r) => r.asset).length + " / " + rows.length + " 张可查看";
    const list = el("artList");
    list.replaceChildren();
    if (!rows.length) {
      const p = document.createElement("p");
      p.textContent =
        scope === "current"
          ? "当前项目还没有上轨图标。可切换到生成记录或工程用图。"
          : "这个分类里暂时没有记录。";
      list.append(p);
    }
    for (const row of rows) {
      const card = document.createElement("button");
      card.className = "artCard";
      const caption = [
        row.job ? row.group : row.style,
        row.start == null ? row.date : stamp(row.start),
        row.status,
      ].join(" · ");
      card.title = row.title + " · " + caption;
      card.innerHTML = `<span>${row.asset ? '<img loading="lazy" alt="" src="icon/' + row.asset + '">' : "缺少透明图"}</span>
      <strong>${esc(row.title)}</strong><small>${esc(caption)}</small>`;
      card.disabled = !row.asset;
      card.onclick = () => selectArt(row, card);
      list.append(card);
    }
    list.scrollTop = 0;
  }
  function switchTab(next) {
    scope = next;
    for (const b of dialog.querySelectorAll("[data-scope]")) {
      const key = b.dataset.scope;
      b.textContent =
        { samples: "生成记录", history: "工程用图", current: "本项目" }[key] + " " + filtered(key).length;
      b.setAttribute("aria-pressed", String(key === scope));
    }
    const source = el("artSource");
    source.replaceChildren(new Option(scope === "samples" ? "全部风格" : "全部工程", ""));
    for (const group of new Set(filtered(scope).map((r) => (r.job ? r.group : r.style))))
      source.add(new Option(group, group));
    listArt();
  }
  for (const b of dialog.querySelectorAll("[data-scope]")) b.onclick = () => switchTab(b.dataset.scope);
  el("artSource").onchange = listArt;
  el("useImage").onclick = () => {
    if (!selectedArt?.asset || !job || busy) return;
    art = selectedArt;
    dialog.close();
    add("icons");
    commit();
    window.studioAgent.open();
  };
  async function openLibrary(tab) {
    const seq = ++request;
    library = [];
    selectedArt = null;
    el("iconIntro").textContent = "生成记录来自本机回执，工程用图来自实际图标轨。";
    switchTab(tab);
    el("artList").textContent = "正在核对图标文件…";
    dialog.showModal();
    try {
      const r = await fetch("icon-history", { cache: "no-store" });
      if (!r.ok) throw Error("读取图标记录失败");
      const data = await r.json();
      if (seq !== request) return;
      library = data.items;
      switchTab(filtered(tab).length ? tab : filtered("samples").length ? "samples" : "history");
    } catch (e) {
      if (seq === request) el("artList").textContent = e.message;
    }
  }
  return {
    project(item) {
      if (project?.id !== item.id && dialog.open) dialog.close();
      project = item;
      const count = item.tracks.filter((t) => t.kind === "icons").reduce((n, t) => n + t.ranges.length, 0);
      const b = document.createElement("button");
      b.id = "iconRecords";
      b.textContent = "混元图标记录" + (count ? " · " + count : "");
      b.onclick = () => openLibrary(count ? "current" : "samples");
      document.querySelector("#project .heading").append(b);
    },
    bind(item, fn) {
      choose = fn;
      const next = item?.clips ? item.job : null;
      if (job !== next) {
        job = next;
        clear();
        tools = false;
        pack.value = window.desktopMotion?.packFor(job) || "six";
        style.replaceChildren();
        for (const [id, name] of Object.entries(item?.icon_styles || {})) style.add(new Option(name, id));
        style.value = item?.icon_default || "";
        limit.value = "3";
      }
    },
    clear,
    expand(open) {
      expanded = open;
      box.hidden = !job || !open;
      grid.hidden = !open || (!!job && !tools);
    },
    render(blocked) {
      busy = blocked;
      box.hidden = !job || !expanded;
      grid.hidden = !expanded || (!!job && !tools);
      el("agentPanel").classList.toggle("hasEditor", !!job);
      if (!job) return;
      el("lookMotion").hidden = !window.desktopMotion;
      const motionButton = box.querySelector('[data-feature="motion"]');
      motionButton.title = project?.edit_motion ? "" : "本机未安装字幕动效渲染模块";

      el("editMode").setAttribute("aria-pressed", String(!tools));
      el("toolsMode").setAttribute("aria-pressed", String(tools));
      el("editSetup").hidden = tools;
      for (const b of box.querySelectorAll("button,select")) b.disabled = busy;
      motionButton.disabled = busy || !project?.edit_motion;
      for (const b of el("editFeatures").children)
        b.setAttribute("aria-pressed", String(features.has(b.dataset.feature)));
      el("bundleCount").textContent = features.size ? "已选 " + features.size + " 项" : "可多选";
      el("resetEdit").disabled = !features.size || busy;
      el("motionSetting").hidden = !features.has("motion");
      el("iconSetting").hidden = !features.has("icons") || !!art;
      el("reuseInfo").hidden = !features.has("icons") || !art;
      style.hidden = limit.hidden = !!art;
      if (art) {
        const img = el("reuseInfo").querySelector("img");
        if (img.getAttribute("src") !== "icon/" + art.asset) img.src = "icon/" + art.asset;
        el("reuseInfo").querySelector("b").textContent = art.title;
      }
      el("bundleHint").textContent = features.has("icons")
        ? art
          ? "混元图标仅复用所选图片，不生成新图。"
          : "优先用缓存，执行时按需调用混元。"
        : "";
    },
    motion(id) {
      if (id) {
        pack.value = id;
        add("motion");
      } else {
        remove("motion");
        pack.value = "six";
      }
      commit();
    },
    summary() {
      return (
        [
          requiresDraft.some((n) => features.has(n)) ? "已联选字幕和草稿。" : "",
          features.has("draft") ? "请先退出剪映，完成后手动导入。" : "",
        ].join("") || "仅制作勾选的项目。"
      );
    },
    payload(video) {
      return {
        id: "edit",
        video,
        features: [...features],
        pack: features.has("motion") ? pack.value : null,
        icons: features.has("icons")
          ? art
            ? { asset: art.asset }
            : { style: style.value, limit: Number(limit.value) }
          : null,
      };
    },
  };
})();
