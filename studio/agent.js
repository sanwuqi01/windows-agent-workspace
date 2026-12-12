"use strict";
window.studioAgent = (() => {
  const el = (id) => document.getElementById(id),
    panel = el("agentPanel"),
    form = el("pathForm");
  const input = el("agentInput"),
    path = el("agentPath"),
    transcript = el("transcript"),
    phase = el("agentPhase");
  const names = { user: "你", assistant: "DSH", result: "工作台回执", error: "执行提醒" };
  let key = "",
    record,
    pending = false,
    timer,
    last = "",
    issue = "",
    generation = 0;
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
  function render() {
    const adding = !form.hidden;
    el("linkedTitle").textContent = adding ? "从原素材新建任务" : record?.title || "选择任务";
    el("linkedPath").textContent = adding ? "" : record?.path || "";
    el("changePath").hidden = adding;
    el("cancelBind").hidden = !key;
    const busy = pending || !!record?.phase;
    for (const id of ["chatOnly", "dispatch", "bindPath", "newChat", "changePath", "newJob"])
      el(id).disabled = busy;
    el("newChat").hidden = adding || !record?.messages?.length;
    input.disabled = pending;
    path.disabled = pending;
    phase.textContent = issue || record?.phase || (pending ? "正在联系 DSH…" : "");
    phase.classList.toggle("problem", !!issue);
    const list = adding ? [] : record?.messages || [];
    const html =
      list
        .map(
          (row) =>
            `<article class="talk ${esc(row.role)}"><b>${esc(names[row.role])}</b><time>${esc(row.at)}</time><div>${esc(row.text)}</div></article>`,
        )
        .join("") ||
      (adding
        ? `<div class="startNote"><h3>粘贴路径，写下要求</h3><p>先检查素材规格，DSH 给出计划后再用工作副本制作。需要选片时会在这里等你回复。</p><p>例如「检查全部素材，列出每条时长和可用音轨，生成一份选片清单。」</p></div>`
        : `<div class="startNote"><h3>围绕这个项目继续工作</h3><p>可以询问进度和缺少的文件，或直接派工。对话按项目保存。</p></div>`);
    if (last !== html) {
      last = html;
      transcript.innerHTML = html;
      transcript.scrollTop = transcript.scrollHeight;
    }
  }
  async function sync() {
    clearTimeout(timer);
    if (panel.hidden || !key) return;
    const current = ++generation;
    try {
      const r = await fetch("conversation", { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (!r.ok) throw Error("读取会话失败");
      const data = await r.json();
      if (current !== generation) return;
      record = data[key];
      render();
    } catch (e) {
      if (current === generation) {
        phase.textContent = e.message;
      }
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
    issue = "";
    render();
    sync();
    (form.hidden ? input : path).focus();
  }
  function close() {
    panel.hidden = true;
    clearTimeout(timer);
    document.body.classList.remove("agentOpen");
    el("openAgent").setAttribute("aria-expanded", "false");
  }
  async function submit(mode) {
    if (pending || record?.phase) return;
    const text = input.value.trim();
    if (mode !== "bind" && mode !== "reset" && !text) {
      input.focus();
      phase.textContent = "请写一句要求。";
      return;
    }
    if (mode === "reset" && !confirm("将当前对话归档，下一条消息开启新会话。继续吗？")) return;
    issue = "";
    pending = true;
    render();
    let id = key;
    try {
      if (!form.hidden) {
        id = await post("attach", { path: path.value.trim() });
        await refresh();
        const i = tasks.findIndex((t) => t.id === "project/" + id);
        if (i < 0) throw Error("已接入，请刷新查看任务");
        select(i);
        form.hidden = true;
        path.value = "";
        record = null;
        render();
      }
      if (mode !== "bind") {
        const request = post("message", { id, mode, text });
        input.value = "";
        sync();
        await request;
        if (mode === "work" && key === id) await refresh();
      }
    } catch (e) {
      if (id === key || !form.hidden) issue = e.message;
      if (!input.value && id === key) input.value = text;
    } finally {
      pending = false;
      render();
      sync();
    }
  }
  // Keep the timeline's keyboard shortcut out of the editor and the native player.
  function localSpace(event) {
    if (event.code === "Space") event.stopPropagation();
  }
  input.addEventListener("keydown", localSpace);
  el("newJob").onclick = () => open(true);
  el("openAgent").onclick = () => (panel.hidden ? open(false) : close());
  el("closeAgent").onclick = close;
  el("changePath").onclick = () => open(true);
  el("cancelBind").onclick = () => open(false);
  el("bindPath").onclick = () => submit("bind");
  el("newChat").onclick = () => submit("reset");
  el("dispatch").onclick = () => submit("work");
  el("chatOnly").onclick = () => submit("chat");
  el("checkPrompt").onclick = () => {
    input.value = "检查当前文件，说明现有素材、缺少的条件和推荐制作步骤。";
    input.focus();
  };
  el("runPrompt").onclick = () => {
    input.value =
      !form.hidden || record?.kind === "folder"
        ? "先检查再制作，生成一份逐条列出文件名、时长、分辨率和音轨情况的选片清单，等我选片。"
        : record?.kind === "recipe"
          ? "按当前任务配置开始制作，完成后等待我手动导入。"
          : "请核验这个工程包的轨道和素材，检查是否可以导入。";
    input.focus();
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !panel.hidden && !document.querySelector("dialog[open]")) close();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) sync();
  });
  return {
    open: () => open(false),
    select(task) {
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
      if (key !== task.job) {
        key = task.job;
        record = null;
        last = "";
        issue = "";
        generation++;
        if (!pending) {
          input.value = "";
          if (!panel.hidden) form.hidden = !!key;
        }
      }
      if (!panel.hidden) {
        render();
        sync();
      }
    },
  };
})();
