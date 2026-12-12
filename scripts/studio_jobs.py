"""Two explicit actions for a local operator. Preparation cannot publish a Jianying project."""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import tempfile
import time
import uuid

if __package__:
    from . import batch_intake, draft_compose as drafts, production, studio_reader, timeline
else:
    import batch_intake
    import draft_compose as drafts
    import production
    import studio_reader
    import timeline


read = studio_reader.read
LABELS = {"audit": "转写审计", "roughcut": "口播母稿", "verify": "语义核验", "shots": "空镜",
          "chapter": "章节条", "namebar": "人名条", "kinetic": "文字动效", "icons": "图标",
          "sfx": "音效", "compose": "合成工程包", "storyboard": "分镜", "intake": "入库"}


def atomic(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".stage-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        for retry in range(5):
            try:
                os.replace(name, path)
                break
            except PermissionError:
                if os.name != "nt" or retry == 4:
                    raise
                time.sleep(.02)  # A concurrent Windows progress read can delay replacement.
    finally:
        Path(name).unlink(missing_ok=True)


def stage_plan(recipe):
    plan = production.prepare(recipe)
    if "compose" not in plan["steps"]:
        raise ValueError("任务需要启用 compose 才能生成可导入的工程包")
    # The ordinary CLI can register delivery. This entry never edits a delivery ledger.
    if "register" in plan["steps"]:
        # Keep registration parameters for verify_episode, but never schedule that step.
        del plan["dependencies"]["register"]
        plan["order"].remove("register")
    if plan["steps"]["compose"].get("icon_auto_generate"):
        raise ValueError("制作看板仅使用已准备的图标，请先完成补图")
    plan["steps"]["compose"]["pack"] = True
    return plan


def inspect_package(path, progress):
    with path.open("rb") as stream:
        first = stream.read(1)
    if path.name != "draft_content.json" or first != b"{":
        raise ValueError("需要生成侧的明文 draft_content.json")
    info = path.with_name("draft_info.json")
    if info.read_bytes() != path.read_bytes():
        raise ValueError("草稿与 draft_info.json 不一致，请重新生成")
    check = drafts.verify_draft(path)
    if not check["ok"]:
        raise ValueError("草稿校验失败，" + "，".join(check["problems"][:3]))
    draft = read(path)
    report = timeline.analyze(draft)
    if not report["ok"]:
        raise ValueError("时间轴存在阻塞项，请先处理轨道问题")
    progress("时间轴核验", f"{len(report['tracks'])} 轨")
    progress("素材核对", "读取文件摘要", False)
    files = production.Files()
    refs = sorted({(path.parent / name).resolve() for name in production.references("draft", path)})
    hashes = {}
    for i, file in enumerate(refs, 1):
        hashes[str(file)] = files.sha(file)
        if i % 5 == 0 or i == len(refs):
            progress("素材核对", f"{i} / {len(refs)}", i == len(refs))
    if not refs:
        raise ValueError("工程包没有可导入的媒体")
    meta = path.with_name("draft_meta_info.json")
    if meta.exists() and not isinstance(read(meta), dict):
        raise ValueError("工程元数据异常")
    if files.sha(path) != check["sha256"] or files.sha(info) != check["sha256"]:
        raise ValueError("核验期间工程已变更，请重新准备")
    return dict(path=str(path), sha256=check["sha256"], media=hashes,
                meta=files.sha(meta) if meta.exists() else None)


def destination(config, job):
    folder = Path(config["draft_root"]).resolve()
    target = folder / job["target"]
    if (not folder.is_dir() or target.parent != folder or target.resolve() != target
            or target.name in ("", ".", "..") or ":" in target.name
            or target.name.strip(" .") != target.name or target.is_symlink()):
        raise ValueError("请检查剪映草稿目录和项目名称")
    return target


def occupied(target, index):
    rows = index["all_draft_store"]
    if not isinstance(rows, list):
        raise ValueError("剪映草稿箱索引异常")
    for row in rows:
        if Path(row["draft_fold_path"]) == target or row["draft_name"].casefold() == target.name.casefold():
            if Path(row["draft_fold_path"]) == target and (target / "draft_info.json").is_file():
                return "草稿箱已有此项目"
            return "草稿箱存在同名或同路径记录"
    if target.exists():
        return "目标目录已存在，未覆盖"
    return ""


def publish(config, job, proof, progress):
    """Publish only a newly created directory, using the installed kbcg index adapter."""
    target = destination(config, job)
    index = Path(config["root_meta"]).resolve()
    registrar = Path(config["registrar"]).resolve()
    if (index.name != "root_meta_info.json" or registrar.name != "p4j_登记草稿箱.py"
            or production.Files().sha(registrar) != config["registrar_sha256"]):
        raise ValueError("剪映索引或登记脚本与本机配置不符")
    entry = runpy.run_path(str(registrar))["root_entry"]
    protected = (production.ROOT, *production.READ_ONLY_ROOTS)
    if any(path.is_relative_to(root.resolve()) for root in protected for path in (target, index)):
        raise ValueError("不能在源码、原素材或历史备份中写入剪映项目")
    source = Path(proof["path"])
    drafts.assert_jianying_closed()
    with drafts.exclusive_file(index.with_name(".codex_root_meta.lock"), "草稿箱正在被其他任务更新"):
        original = index.read_bytes()
        payload = json.loads(original)
        conflict = occupied(target, payload)
        if conflict:
            raise ValueError(conflict)
        backup = Path(config["root"]) / "backups" / uuid.uuid4().hex
        backup.mkdir(parents=True)
        (backup / index.name).write_bytes(original)
        progress("备份草稿箱", "已备份")
        with tempfile.TemporaryDirectory(prefix=".studio-", dir=target.parent) as tmp:
            staged = Path(tmp) / "project"
            draft = read(source)
            rows, categories = drafts._pack_media(draft, source.parent)
            pairs = [(file, row) for row, file in rows]
            draft["id"] = str(uuid.uuid4()).upper()
            drafts._stage_packed_draft(draft, source.parent, staged, target, rows, categories)
            files = production.Files()
            for src, row in pairs:
                copied = staged / Path(row["path"]).relative_to(target)
                if files.sha(copied) != proof["media"][str(src)]:
                    raise ValueError("复制期间素材发生变化，已停止导入")
            meta_source = source.with_name("draft_meta_info.json")
            if ((files.sha(meta_source) if meta_source.exists() else None) != proof["meta"]
                    or files.sha(source.with_name("draft_info.json")) != proof["sha256"]
                    or files.sha(source) != proof["sha256"]):
                raise ValueError("复制期间草稿发生变化，已停止导入")
            meta_path = staged / "draft_meta_info.json"
            meta = read(meta_path) if meta_path.is_file() else {}
            now = time.time_ns() // 1000
            meta.update(draft_name=target.name, draft_id=draft["id"], draft_root_path=target.parent.as_posix(),
                        draft_fold_path=target.as_posix(), draft_json_file=target.as_posix() + "\\draft_info.json",
                        tm_duration=draft["duration"], tm_draft_create=now, tm_draft_modified=now)
            atomic(meta_path, meta)
            row = entry(target, meta, (staged / "draft_info.json").stat().st_size)
            payload["all_draft_store"].append(row)
            if type(payload.get("draft_ids")) is int:
                payload["draft_ids"] += 1
            progress("复制工程", f"{len(categories)} 个素材")
            drafts.assert_jianying_closed()
            if target.exists() or target.is_symlink() or index.read_bytes() != original:
                raise ValueError("草稿箱已经变化，已停止导入")
            staged.rename(target)
            try:
                if not drafts.verify_draft(target / "draft_content.json")["ok"]:
                    raise ValueError("目标工程校验失败")
                drafts.assert_jianying_closed()
                if index.read_bytes() != original:
                    raise ValueError("草稿箱索引已变化，已停止登记")
                atomic(index, payload)
            except BaseException:
                # Never delete an existing project. Preserve the new folder if the index was published.
                if index.read_bytes() == original:
                    # If Jianying started while copying, retain the directory for manual recovery.
                    drafts.assert_jianying_closed()
                    target.rename(staged)
                raise
    progress("登记草稿", "已导入")


class Jobs:
    def __init__(self, config):
        self.config = config
        self.root = Path(config["root"]).resolve()
        self.jobs = {j["id"]: j for j in config["jobs"]}
        if (not self.jobs and not config.get("agent_roots")) or len(self.jobs) != len(config["jobs"]):
            raise ValueError("制作任务标识不能为空或重复")
        for job in self.jobs.values():
            if sum(bool(job.get(k)) for k in ("source", "recipe", "folder")) != 1:
                raise ValueError("每个项目需要一个素材目录、工程包或制作任务文件")
            if not job["id"] or not job["title"] or not job["target"]:
                raise ValueError("需要任务标识、名称和目标草稿名")
        roots = (production.ROOT, *production.READ_ONLY_ROOTS, Path(config["draft_root"]),
                 Path(config["root_meta"]).parent)
        if any(self.root.is_relative_to(p.resolve()) for p in roots):
            raise ValueError("进度目录须在代码库、素材目录和剪映草稿箱之外")
        if len({job["target"].casefold() for job in self.jobs.values()}) != len(self.jobs):
            raise ValueError("制作任务不能共用同一草稿名")
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = self.root / ".studio-job.lock"

    def state_path(self, key):
        identity = (self.jobs[key], self.config["root_meta"], self.config["draft_root"])
        return self.root / (production.digest(identity) + ".json")

    def state(self, key):
        path = self.state_path(key)
        return read(path) if path.exists() else {"status": "idle", "steps": []}

    def busy(self):
        try:
            with drafts.exclusive_file(self.lock, "busy"):
                return False
        except RuntimeError:
            return True

    def progress(self):
        result = {}
        busy = self.busy()
        for key, job in self.jobs.items():
            state = self.state(key)
            state.pop("proof", None)
            state.update(title=job["title"], target=job["target"], recipe=bool(job.get("recipe")), busy=busy)
            if state["status"] in ("preparing", "importing") and not busy:
                state.update(status="failed", error="上次运行已中断，请重新准备")
            if job.get("folder"):
                state.update(raw=True, conflict="")
            if job.get("folder") and not state.get("source"):
                result[key] = state
                continue
            try:
                target = destination(self.config, job)
                state["conflict"] = occupied(target, read(Path(self.config["root_meta"])))
            except (OSError, KeyError, TypeError, ValueError, AttributeError):
                state["conflict"] = "无法核对剪映草稿箱，请检查配置"
            result[key] = state
        return result

    def run(self, key, action, revision=None, *, dispatch=None, plan="", selected=None):
        if key not in self.jobs or action not in ("prepare", "import"):
            raise ValueError("未配置的任务或操作")
        with ExitStack() as locks:
            # Progress probes briefly try this lock. Retry only acquisition, never the action itself.
            for retry in range(3):
                try:
                    locks.enter_context(drafts.exclusive_file(self.lock, "已有制作或导入任务在运行"))
                    break
                except RuntimeError:
                    if retry == 2:
                        raise
                    time.sleep(.015)
            job = self.jobs[key]
            state = self.state(key)
            path = self.state_path(key)

            def save():
                state["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                atomic(path, state)

            def step(name, detail, done=True):
                record = dict(name=name, detail=detail, status="done" if done else "running")
                for i, old in enumerate(state["steps"]):
                    if old["name"] == name:
                        state["steps"][i] = record
                        break
                else:
                    state["steps"].append(record)
                save()

            def pending(*names):
                return [dict(name=n, detail="", status="pending") for n in names]

            checks = pending("时间轴核验", "素材核对")
            if action == "import":
                if not revision or state["status"] != "ready" or revision != state["revision"]:
                    raise ValueError("本次工程尚未准备好，或版本已经变化，请刷新")
                conflict = occupied(destination(self.config, job), read(Path(self.config["root_meta"])))
                if conflict:
                    raise ValueError(conflict)
                drafts.assert_jianying_closed()
                state["steps"].extend(pending("复核版本", "备份草稿箱", "复制工程", "登记草稿"))
                state["status"] = "importing"
                save()
            else:
                state = dict(status="preparing", revision=uuid.uuid4().hex, steps=pending("读取工程包") + checks)
                save()
            try:
                if action == "prepare" and job.get("folder"):
                    state["steps"] = pending("检查素材", "复制并校验", "写入记录")
                    source = Path(job["folder"])
                    step("检查素材", "核对文件范围", False)
                    media = batch_intake.videos(source)
                    if selected is not None:
                        media = [p for p in media if p.name == selected]
                    if not media or any(p.resolve().parent != source for p in [*media, *source.glob("*.docx")]):
                        raise ValueError("素材缺失或含有指向批次外的文件链接")
                    step("检查素材", f"{len(media)} 个视频")
                    output = self.root / "intake" / production.digest(job)
                    batch = output / "workspace" / "batch"
                    if batch.resolve() != batch:
                        raise ValueError("入库工作目录被重定向")
                    if dispatch:
                        state["steps"].extend(pending("DSH 制作", "确认产物"))
                        output.mkdir(parents=True, exist_ok=True)
                        plan_file = output / ("plan-" + state["revision"] + ".md")
                        plan_file.write_text(plan, encoding="utf-8")
                        state.update(plan_file=str(plan_file))
                    step("复制并校验", f"0 / {len(media)}", False)
                    result = batch_intake.intake(
                        source, batch, None, False, source.name, self.config.get("ffprobe") or "ffprobe", "ffmpeg",
                        selected=selected, on_copy=lambda n, total: step("复制并校验", f"{n} / {total}", False))
                    step("复制并校验", f"{len(media)} / {len(media)}")
                    manifest = output / "inventory.json"
                    atomic(manifest, result)
                    step("写入记录", "已生成入库清单")
                    state.update(inventory=str(manifest))
                    if not dispatch:
                        state.update(status="intake_done")
                    else:
                        directory = output / "workspace" / ("result-" + state["revision"])
                        directory.mkdir()
                        state.update(result_dir=str(directory))
                        artifacts, package, waiting = dispatch(directory, step)
                        state["artifacts"] = artifacts
                        step("DSH 制作", "等待补充" if waiting else "已返回")
                        step("确认产物", f"{len(artifacts)} 个文件")
                        if package:
                            state["proof"] = inspect_package(package, step)
                            state.update(status="ready", source=str(package))
                        else:
                            state["status"] = "needs_input" if waiting else "files_ready"
                elif action == "prepare":
                    if job.get("recipe"):
                        recipe = Path(job["recipe"])
                        plan = stage_plan(recipe)
                        state["plan"] = production.digest(plan)

                        def notify(event):
                            state["steps"] = [dict(name=LABELS.get(name, name), status=row["status"],
                                detail=row.get("error") or ("已复用" if row.get("reused") else ""))
                                for name, row in event["steps"].items()] + checks
                            save()

                        with production.writer(self.root / "runs") as db:
                            run = production.execute(db, self.root / "runs", plan, on_progress=notify)
                        if run["status"] != "generated":
                            raise ValueError(next((r["error"] for r in run["steps"].values() if r.get("error")),
                                                  "制作没有完成，请检查上游输入"))
                        state["run"] = run["id"]
                        source = Path(run["steps"]["compose"]["outputs"]["draft"])
                    else:
                        source = Path(job["source"]).resolve()
                        step("读取工程包", source.parent.name)
                    step("时间轴核验", "核对草稿文件", False)
                    state["proof"] = inspect_package(source, step)
                    state.update(status="ready", source=str(source))
                else:
                    if job.get("recipe"):
                        plan = stage_plan(job["recipe"])
                        if production.digest(plan) != state["plan"]:
                            raise ValueError("制作配置已经变化，请重新准备")
                        latest, = production.status(self.root / "runs", plan["task"])
                        if latest["id"] != state["run"] or latest["status"] != "generated":
                            raise ValueError("制作版本已经变化，请重新准备")
                        production.delivery_guard.verify(latest["plan"], latest["steps"], production.Files(), "import")
                    step("复核版本", "核对文件摘要", False)
                    proof = inspect_package(Path(state["source"]), lambda *args: None)
                    if proof != state["proof"]:
                        raise ValueError("准备后文件已变更，请重新准备")
                    step("复核版本", "文件一致")
                    publish(self.config, job, proof, step)
                    state["status"] = "imported"
            except Exception as exc:
                state.update(status="failed", error=str(exc) or type(exc).__name__)
                for row in state["steps"]:
                    if row["status"] == "running":
                        row["status"] = "failed"
                save()
                raise
            save()
            return state["status"]
