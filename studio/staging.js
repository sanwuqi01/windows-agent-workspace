"use strict";
window.studioStage = (() => {
  const names = {
    idle: "待准备",
    intake_done: "已入库",
    needs_input: "等待补充",
    files_ready: "产物已就绪",
    preparing: "正在准备",
    ready: "待导入",
    importing: "正在导入",
    imported: "已导入",
    failed: "需要处理",
  };
  const steps = {
    running: "运行中",
    pending: "等待",
    done: "完成",
    failed: "失败",
    blocked: "上游未完成",
    waiting: "等待文件",
  };
  let key,
    current,
    pending,
    submitting = false,
    last = "",
    polling = false,
    timer,
    error = "";
  const dialog = document.querySelector("#confirmImport");
  function render() {
    const box = document.getElementById("stage");
    if (!box || !current) return;
    const s = current;
    const hasDraft = s.conflict === "草稿箱已有此项目";
    const status =
      s.status === "needs_input" && s.artifacts?.length
        ? "已有产物 · 待确认"
        : s.status === "ready" && s.conflict
          ? hasDraft
            ? "草稿箱已有项目"
            : "暂不可导入"
          : names[s.status];
    const canImport =
      !submitting && !s.busy && s.status === "ready" && !s.conflict && !error.startsWith("进度连接中断");
    const count = s.steps.filter((r) => r.status === "done").length;
    const msg =
      error ||
      s.error ||
      (s.raw && !s.busy
        ? {
            idle: "点「向 DSH 派工」，可选整套剪辑，也可勾选需要的步骤。",
            intake_done: "工作副本已生成，可以继续向 DSH 派工。",
            needs_input: s.artifacts?.length
              ? "本轮已生成文件，请查看下方产物和 DSH 回复中的待确认项。"
              : "请打开 DSH 对话补充要求或选片。",
            files_ready: "请查看下方产物。尚未生成可导入的草稿。",
          }[s.status]
        : "") ||
      (hasDraft && s.status === "imported"
        ? "已登记，可打开剪映查看。"
        : hasDraft
          ? "目标草稿已存在，已停用重复导入。可重新核验工程包。"
          : s.conflict) ||
      (s.status === "ready"
        ? "工程已就绪。请完全退出剪映，再点击导入。"
        : s.status === "imported"
          ? "已登记，可打开剪映查看。"
          : s.busy
            ? "正在执行，完成后自动更新进度。"
            : "准备完成后停在这里，由你手动导入。");
    const html = `<div class="stageHead">
      <div><div class="stageTitle"><h2>制作进度</h2><b class="flag ${s.status}">${esc(status)}</b>
      <small>${s.steps.length ? count + " / " + s.steps.length + " 步完成" : ""}</small></div>
      <p>${s.raw ? "素材批次" : active.source === "分期计划" ? "整批工程" : "草稿名"}　${esc(s.target)}</p></div>
      <div class="buttons">
        <button id="prepare" ${submitting || s.busy ? "disabled" : ""}>${s.status === "preparing" ? "正在准备…" : s.raw ? "向 DSH 派工" : s.recipe ? (s.status === "idle" ? "开始制作" : "继续制作") : s.status === "idle" ? "准备工程" : "重新核验"}</button>
        <button id="importDraft" class="primary" ${canImport ? "" : "disabled"}>${s.status === "importing" ? "正在导入…" : "导入剪映草稿"}</button>
      </div></div>
      <div class="checks">${s.steps
        .map(
          (r, i) => `<div class="checkStep ${esc(r.status)}" title="${esc(r.detail)}">
       <span>${r.status === "done" ? "✓" : i + 1}</span><div><strong>${esc(r.name)}</strong>
       <small>${esc(r.status === "failed" || r.status === "waiting" ? steps[r.status] : r.detail || steps[r.status])}</small></div></div>`,
        )
        .join("")}</div>
      <div class="stageNote ${error || s.error ? "bad" : ""}"><span>${esc(msg)}</span><small>${esc(s.updated || "")}</small></div>`;
    if (last === html) return;
    last = html;
    box.innerHTML = html;
    $("#prepare").onclick = () => (s.raw ? window.studioAgent.open() : submit("prepare", key, null));
    $("#importDraft").onclick = () => {
      if (!canImport) return;
      pending = { id: key, revision: s.revision };
      dialog.querySelector("p").textContent =
        "将「" + s.title + "」导入为「" + s.target + "」。会备份草稿箱索引并写入一个新项目，保留现有草稿。";
      dialog.showModal();
    };
  }
  async function poll() {
    clearTimeout(timer);
    if (polling) return;
    polling = true;
    const id = key;
    try {
      const response = await fetch("progress", { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (!response.ok) throw Error();
      const states = await response.json();
      if (key !== id) return;
      const next = states[id];
      if (!next) throw Error();
      const updated = current && (current.revision !== next.revision || current.status !== next.status);
      current = next;
      if (updated || error === "进度连接中断，请重新打开制作看板。") error = "";
      render();
      if (
        updated &&
        ["ready", "imported", "intake_done", "files_ready", "needs_input"].includes(next.status) &&
        !submitting
      )
        await refresh();
    } catch {
      if (key !== id) return;
      error = "进度连接中断，请重新打开制作看板。";
      if (current) render();
      else if ($("#stage")) $("#stage").textContent = error;
    } finally {
      polling = false;
      if (key)
        timer = setTimeout(
          poll,
          id !== key || (!current && !error) ? 0 : submitting || current?.busy ? 450 : 1800,
        );
    }
  }
  async function submit(action, id, revision) {
    if (submitting || key !== id) return;
    submitting = true;
    error = "";
    render();
    try {
      const request = fetch(action, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Studio-Action": action },
        body: JSON.stringify({ id, revision }),
      });
      clearTimeout(timer);
      timer = setTimeout(poll, 160);
      const response = await request;
      if (!response.ok) throw Error(await response.text());
      toast(action === "prepare" ? "工程准备完成" : "已导入剪映草稿箱");
      await refresh();
    } catch (e) {
      if (key === id) error = e.message;
      toast("操作未完成，请查看制作进度");
    } finally {
      submitting = false;
      render();
      poll();
    }
  }
  // Edge may suspend timers while the app window is minimized.
  function resumeProgress() {
    if (key && !document.hidden) poll();
  }
  document.addEventListener("visibilitychange", resumeProgress);
  window.addEventListener("focus", resumeProgress);
  document.querySelector("#dismiss").onclick = () => dialog.close();
  document.querySelector("#commit").onclick = () => {
    dialog.close();
    if (pending) submit("import", pending.id, pending.revision);
    pending = null;
  };
  return {
    select(task) {
      window.studioAgent.select(task);
      key = task.job;
      if (task.source === "原素材批次") document.querySelector(".work").hidden = true;
      last = "";
      current = null;
      error = "";
      if (!key) return;
      const box = document.createElement("section");
      box.className = "panel";
      box.id = "stage";
      box.textContent = "读取制作进度…";
      document.querySelector(".work").before(box);
      poll();
    },
  };
})();
