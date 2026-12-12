"use strict";
window.studioAgent = (() => {
  const el = (id) => document.getElementById(id),
    panel = el("agentPanel"),
    form = el("pathForm"),
    input = el("agentInput"),
    path = el("agentPath"),
    transcript = el("transcript"),
    phase = el("agentPhase"),
    clip = el("clipName"),
    choices = el("taskChoices");
  const names = { user: "你", assistant: "DSH", result: "工作台回执", error: "执行提醒" };
  let key = "",
    record,
    project,
    pending = false,
    timer,
    last = "",
    issue = "",
    generation = 0;
  let listing,
    browseVersion = 0,
    selected,
    seconds = 10;
  async function post(route, body) {
    const res = await fetch(route, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Studio-Action": route },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    if (!res.ok) throw Error(text || "工作台连接失败");
    return text;
  }

  const folderIcon =
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M2.5 6A1.5 1.5 0 0 1 4 4.5h5l2.5 2.8H20A1.5 1.5 0 0 1 21.5 9v9.5A1.5 1.5 0 0 1 20 20H4a1.5 1.5 0 0 1-1.5-1.5Z" fill="#e8f4d5" stroke="#557545" stroke-width="1.5"/><path d="M3 10h18" stroke="#557545" stroke-width="1.5"/></svg>';
  function showFolders() {
    const list = el("folderList"),
      query = el("folderSearch").value.trim().toLowerCase();
    list.replaceChildren();
    const home = !listing.path;
    function group(title, rows, recent = false) {
      const visible = rows.filter((f) => f.name.toLowerCase().includes(query));
      if (!visible.length) return;
      const h = document.createElement("h4");
      h.textContent = title;
      list.append(h);
      for (const f of visible) {
        const b = document.createElement("button");
        b.className = "folderLine";
        b.title = f.path;
        b.disabled = pending || f.available === false;
        const caption = f.available === false ? "目录暂不可用" : home ? f.path : "";
        b.innerHTML =
          folderIcon +
          "<span><b>" +
          esc(f.name) +
          "</b>" +
          (caption ? "<small>" + esc(caption) + "</small>" : "") +
          "</span><em>" +
          (recent ? "选用" : "›") +
          "</em>";
        b.onclick = () => (recent ? submit("bind", f.path) : browse(f.path));
        list.append(b);
      }
    }
    group(home ? "素材位置" : "子文件夹 · " + listing.folders.length, listing.folders);
    if (home)
      group(
        "最近接入",
        tasks
          .filter((t) => t.clips)
          .slice(-4)
          .reverse()
          .map((t) => ({ name: t.title, path: t.batch })),
        true,
      );
    if (!list.children.length)
      list.textContent = query
        ? "未找到匹配的文件夹"
        : home
          ? "尚未配置素材位置。"
          : listing.videos.length
            ? ""
            : "本层没有视频或子文件夹，请返回上一级。";
    list.scrollTop = 0;
  }
  async function browse(value) {
    if (pending) return;
    issue = "";
    const version = ++browseVersion;
    el("folderError").textContent = "";
    el("folderSearch").value = "";
    el("folderSearch").hidden = el("folderSummary").hidden = true;
    el("folderList").textContent = "正在读取目录…";
    try {
      const data = JSON.parse(await post("folders", { path: value }));
      if (version !== browseVersion) return;
      listing = data;
      el("folderBar").hidden = !data.path;
      el("folderHere").textContent = data.path;
      el("folderSearch").hidden = data.folders.length < 6;
      el("folderSummary").hidden = !data.videos.length;
      el("mediaCount").textContent = data.videos.length + " 条视频 · " + data.docs + " 份文稿";
      el("mediaSample").textContent =
        data.videos.slice(0, 3).join("、") + (data.videos.length > 3 ? " 等" : "");
      showFolders();
    } catch (e) {
      if (version !== browseVersion) return;
      el("folderError").textContent = e.message;
      if (listing) {
        el("folderSearch").hidden = listing.folders.length < 6;
        el("folderSummary").hidden = !listing.videos.length;
        showFolders();
      } else el("folderList").textContent = "";
    }
  }
  el("folderSearch").oninput = showFolders;
  el("upFolder").onclick = () => browse(listing.parent);
  el("allRoots").onclick = () => browse("");
  el("reloadFolder").onclick = () => browse(listing.path);
  el("chooseFolder").onclick = () => submit("bind", listing.path);
  el("bindPath").onclick = () => submit("bind", path.value.trim());
  path.onkeydown = (e) => {
    if (e.key === "Enter") el("bindPath").click();
  };

  function expandTasks(open) {
    choices.hidden = !open;
    window.editPanel.expand(open);
    el("showTasks").setAttribute("aria-expanded", String(open));
    el("showTasks").textContent = open ? "选择任务" : selected ? "更换任务 · " + selected.title : "选择任务";
  }
  function chooseTask(option) {
    selected = option;
    seconds = 10;
    if (!option) expandTasks(true);
    render();
  }
  function buildChoices() {
    choices.replaceChildren();
    window.editPanel.bind(project, chooseTask);
    for (const option of project?.shortcuts || []) {
      if (project.clips && ["captions", "rough", "draft", "motion"].includes(option.id)) continue;
      const b = document.createElement("button");
      b.dataset.taskId = option.id;
      b.innerHTML = "<strong>" + esc(option.title) + "</strong><small>" + esc(option.detail) + "</small>";
      b.onclick = () => chooseTask(selected?.id === option.id ? null : option);
      choices.append(b);
    }
    const clips = project?.clips || [],
      previous = clip.value;
    clip.replaceChildren();
    if (clips.length !== 1) clip.add(new Option(clips.length ? "请点选一条视频" : "素材已变更，请刷新", ""));
    for (const name of clips) clip.add(new Option(name, name));
    if (clips.includes(previous)) clip.value = previous;
    if (selected && selected.id !== "edit" && !project?.shortcuts.some((o) => o.id === selected.id)) selected = null;
  }
  function renderChoices(busy) {
    const single = !!selected?.single,
      preview = selected?.id === "preview";
    window.editPanel.render(busy);
    el("showTasks").disabled = busy;
    for (const b of choices.children) {
      b.setAttribute("aria-pressed", String(selected?.id === b.dataset.taskId));
      b.disabled = busy;
    }
    el("taskParams").hidden = el("clearTask").hidden = !selected;
    el("clipRow").hidden = !single;
    clip.disabled = busy;
    el("durationRow").hidden = !preview;
    for (const b of el("durations").children) {
      b.setAttribute("aria-pressed", String(Number(b.dataset.seconds) === seconds));
      b.disabled = busy;
    }
    el("selectedSummary").textContent = !selected
      ? ""
      : single && !clip.value
        ? "请先选择要处理的视频。"
        : selected.mode === "chat"
          ? "只在对话里回复，不执行制作。"
          : preview
            ? "从开头截取，短于所选时长时使用全片。"
            : selected.id === "draft"
              ? "制作离线工程包，核验后由你手动导入。"
              : "将执行「" +
                selected.title +
                "」" +
                (project?.clips && !single ? "，范围为当前文件夹的全部视频。" : "。");
    if (selected?.id === "edit" && clip.value)
      el("selectedSummary").textContent = window.editPanel.summary();
    input.placeholder = selected ? "补充要求（选填）" : "点选上方任务，或直接输入要求…";
    el("chatOnly").hidden = selected?.mode === "work";
    el("dispatch").hidden = selected?.mode === "chat";
    el("chatOnly").classList.toggle("primary", selected?.mode === "chat");
    el("chatOnly").disabled = el("clearTask").disabled = busy;
    el("dispatch").disabled = busy || (single && !clip.value);
  }
  el("showTasks").onclick = () => expandTasks(el("showTasks").getAttribute("aria-expanded") !== "true");
  el("clearTask").onclick = () => {
    if (selected?.id === "edit") window.editPanel.clear();
    chooseTask(null);
  };
  clip.onchange = () => render();
  for (const b of el("durations").children)
    b.onclick = () => {
      seconds = Number(b.dataset.seconds);
      render();
    };

  function render() {
    const adding = !form.hidden;
    el("linkedProject").hidden = el("composer").hidden = transcript.hidden = phase.hidden = adding;
    el("cancelBind").hidden = !key;
    el("newJob").disabled = pending;
    for (const id of ["agentPath", "bindPath", "chooseFolder", "cancelBind"]) el(id).disabled = pending;
    if (adding) {
      el("folderError").textContent = issue || (pending ? "正在接入素材…" : "");
      return;
    }
    el("linkedTitle").textContent = record?.title || project?.title || "读取项目…";
    el("linkedPath").textContent = record?.path || project?.batch || "";
    el("linkedPath").title = el("linkedPath").textContent;
    const busy = pending || !!record?.phase;
    for (const id of ["newChat", "changePath"]) el(id).disabled = busy;
    el("newChat").hidden = !record?.messages?.length;
    input.disabled = pending;
    renderChoices(busy);
    phase.textContent = issue || record?.phase || (pending ? "正在联系 DSH…" : "");
    phase.classList.toggle("problem", !!issue);
    const html =
      (record?.messages || [])
        .map(
          (row) =>
            '<article class="talk ' +
            esc(row.role) +
            '"><b>' +
            esc(names[row.role]) +
            "</b><time>" +
            esc(row.at) +
            "</time><div>" +
            esc(row.text) +
            "</div></article>",
        )
        .join("") ||
      '<div class="startNote"><h3>' +
        (project?.clips ? project.clips.length + " 条视频已接入" : "项目已接入") +
        "</h3><p>点选下方任务即可，不用写指令。也可以在输入框里自由提问。</p></div>";
    if (last !== html) {
      last = html;
      transcript.innerHTML = html;
      transcript.scrollTop = transcript.scrollHeight;
    }
  }
  async function sync() {
    clearTimeout(timer);
    if (panel.hidden || !form.hidden || !key) return;
    const current = ++generation;
    try {
      const r = await fetch("conversation", { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (!r.ok) throw Error("读取会话失败");
      const data = await r.json();
      if (current !== generation) return;
      record = data[key];
      render();
    } catch (e) {
      if (current === generation) phase.textContent = e.message;
    } finally {
      if (current === generation && !panel.hidden)
        timer = setTimeout(sync, pending || record?.phase ? 750 : 4000);
    }
  }
  function open(adding) {
    panel.hidden = false;
    document.body.classList.add("agentOpen");
    el("openAgent").setAttribute("aria-expanded", "true");
    form.hidden = !adding && !!key;
    generation++;
    browseVersion++;
    issue = "";
    expandTasks(!pending);
    render();
    if (!form.hidden) {
      listing = null;
      el("folderHere").textContent = "";
      el("folderBar").hidden = true;
      el("manualPath").open = false;
      browse("");
    } else sync();
  }
  function close() {
    panel.hidden = true;
    clearTimeout(timer);
    generation++;
    browseVersion++;
    document.body.classList.remove("agentOpen");
    el("openAgent").setAttribute("aria-expanded", "false");
  }
  async function submit(mode, folderPath) {
    if (pending || (mode !== "bind" && record?.phase)) return;
    const text = input.value.trim();
    if (mode === "bind" && !folderPath) {
      el("folderError").textContent = "请选择文件夹，或粘贴完整路径。";
      return;
    }
    if (mode === "reset" && !confirm("将当前对话归档，下一条消息开启新会话。继续吗？")) return;
    const use = mode === "work" || mode === "chat" ? selected : null;
    if (use?.single && !clip.value) {
      clip.focus();
      return;
    }
    if (mode !== "bind" && mode !== "reset" && !text && !use) {
      expandTasks(true);
      phase.textContent = "请点选一个任务，或输入工作要求。";
      return;
    }
    const id = key,
      body = { id, mode, text };
    if (use)
      body.choice = {
        id: use.id,
        video: use.single ? clip.value : null,
        seconds: use.id === "preview" ? seconds : null,
      };
    if (use?.id === "edit") body.choice = window.editPanel.payload(clip.value);
    issue = "";
    pending = true;
    if (mode !== "bind") expandTasks(false);
    render();
    try {
      if (mode === "bind") {
        browseVersion++;
        const attached = await post("attach", { path: folderPath });
        await refresh();
        const i = tasks.findIndex((t) => t.id === "project/" + attached);
        if (i < 0) throw Error("已接入，请刷新查看任务");
        select(i);
        form.hidden = true;
        path.value = "";
        input.value = "";
        record = null;
        selected = null;
        window.editPanel.clear();
        expandTasks(true);
        last = "";
      } else {
        const request = post("message", body);
        input.value = "";
        selected = null;
        expandTasks(false);
        render();
        sync();
        await request;
        if (mode === "work" && key === id) await refresh();
        if (key === id) {
          window.editPanel.clear();
          expandTasks(true);
          transcript.scrollTop = transcript.scrollHeight;
        }
      }
    } catch (e) {
      if (id === key || !form.hidden) issue = e.message;
      if (mode !== "bind" && id === key) {
        input.value = text;
        selected = use;
        expandTasks(true);
      }
    } finally {
      pending = false;
      render();
      sync();
    }
  }
  function localSpace(event) {
    if (event.code === "Space") event.stopPropagation();
  }
  input.addEventListener("keydown", localSpace);
  el("newJob").onclick = () => open(true);
  el("openAgent").onclick = () => (panel.hidden ? open(false) : close());
  el("closeAgent").onclick = close;
  el("changePath").onclick = () => open(true);
  el("cancelBind").onclick = () => open(false);
  el("newChat").onclick = () => submit("reset");
  el("dispatch").onclick = () => submit("work");
  el("chatOnly").onclick = () => submit("chat");
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !panel.hidden && !document.querySelector("dialog[open]")) close();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) sync();
  });
  return {
    open: () => open(false),
    select(task) {
      window.editPanel.project(task);
      if (task.previews?.length) {
        const preview = document.createElement("section");
        preview.className = "panel videoPreview";
        preview.innerHTML =
          '<header><h2>视频预览</h2><select aria-label="选择预览文件"></select></header><video controls playsinline preload="metadata"></video>';
        const files = preview.querySelector("select"),
          player = preview.querySelector("video");
        player.addEventListener("keydown", localSpace);
        for (const item of task.previews) files.add(new Option(item.name, item.url));
        files.onchange = () => {
          player.src = files.value;
        };
        files.onchange();
        document.querySelector(".work").after(preview);
      }
      const changed = key !== task.job;
      if (changed) {
        key = task.job;
        record = null;
        selected = null;
        last = "";
        issue = "";
        generation++;
        clip.replaceChildren();
        input.value = "";
        expandTasks(true);
        if (!panel.hidden && !pending) {
          form.hidden = !!key;
          if (!key) browse("");
        }
      }
      project = tasks.find((t) => t.id === "project/" + task.job);
      buildChoices();
      if (!panel.hidden) {
        render();
        sync();
      }
    },
  };
})();
