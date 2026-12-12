# 剪辑工作台后端操作手册

一份 JSON 定义一期任务。调度器通过现有 Python 和 Node.js 入口运行步骤，把每次执行的参数、文件摘要、产物路径及错误记到仓库外的 SQLite。现有单模块命令继续可用。调度器不会自动打开剪映、合并草稿箱、签验或提交筷子生成任务。

预检、版本管理和可视化操作见[帧序工作台](STUDIO.md)。按单个拍点或素材返工见[局部返工](ITEM_EDITS.md)。需要远程调用或分配多台机器时见[统一后台](BACKEND.md)。渲染依赖和复用范围见[渲染缓存](RENDER_CACHE.md)。

## 从现有粗剪开始

在工作区根目录执行，Windows 请使用能运行现有模块的 Python 3.12 环境并启用 UTF-8。需要渲染的机器应装好 Pillow、FFmpeg、ffprobe、Node 和对应字体。文字动效还需可用的 Chromium。下面将任务文件保存为 `F:\剪辑任务\01\task.json`。路径相对于任务文件，支持绝对路径。

```json
{
  "schema_version": 1,
  "task": "第七批/医生甲/01",
  "packaging": {"preset": "clinical-blue@1.0.0"},
  "modules": {
    "roughcut": {"draft": "口播/draft_content.json", "srt": "字幕.srt"},
    "verify": {"plan": "plan.json"},
    "chapter": {"chapters": "章节.json"},
    "namebar": {"spec": "医生.json", "start_s": 0, "duration_s": 3},
    "compose": {}
  }
}
```

`plan.json` 里的证据路径相对于计划本身。使用粗剪后的独立识别，按实际口播填必留必删句，示例为 `{"cuts":[{"id":"01","asr_primary":"01.txt","must_present":["按时复查"]}]}`。详见[语义核验](../scripts/README.md)。章节和医生信息分别沿用[章节条](../chapter-progress-bar/README.md)和[人名条](../namebar/AGENT.md)格式。仅核验并打包时去掉 chapter 和 namebar。

```bat
set PYTHONUTF8=1
set ROOT=F:\剪辑运行
set TASK=F:\剪辑任务\01\task.json
python scripts\production.py plan "%TASK%"
python scripts\production.py preflight --root "%ROOT%" "%TASK%"
python scripts\production.py run --root "%ROOT%" "%TASK%"
python scripts\production.py status --root "%ROOT%" --task "第七批/医生甲/01"
python scripts\production.py resume --root "%ROOT%" "%TASK%"
python scripts\production.py rerun --root "%ROOT%" "%TASK%" --module namebar
python scripts\production.py batch --root "%ROOT%" "%TASK%" "F:\剪辑任务\02\task.json"
```

- `plan` 只解析配置、模板与依赖，不创建任务，不提交生成。未到位的输入可在执行时进入 waiting。模板资源须在解析时可读。
- `run` 和 `resume` 都会读取当前任务文件并复核既有结果。相同 root 和 task 代表同一期。修改单期参数或更换素材后直接 resume。显式 rerun 强制重做指定步骤，依赖它的下游一起更新。
- `batch` 先检查全部配置和任务名，按传入顺序逐期执行。某一期运行失败，其他期可继续。一个 root 同时只允许一个写入者，status 可以在运行中查看。加 `--history` 查看历次记录。
- 返回码 0 表示请求成功，1 表示有步骤未完成，2 表示配置、环境或锁错误。结果数组内的 `steps.compose.outputs.draft` 是本次母稿路径，`steps.verify.outputs.receipt` 是回执路径。不要从目录名猜最新版。generated 只表示所选步骤已完成，真实交付另走[验收登记](DELIVERY.md)。
- 任务库是 `ROOT/production.sqlite3`。每次执行在 `ROOT/任务哈希/模块/尝试编号` 下保留独立结果。错误看 `steps.<模块>.error` 和 `directory/execution.log`。原稿、已出版本和运行目录应分别存放。打包草稿引用绝对路径，不能随意移动或清理仍被引用的版本。

## 模块与依赖

仅调度任务中列出且未被[包装方案](PRESETS.md)关闭的模块。包装方案提供参数默认值，任务模块可补业务输入。冻结方案中已锁定的值禁止从模块参数覆盖。音效须显式列出 sfx。生产机专有模块通过文件衔接，不自动选择视频或提交付费任务。

| 模块 | 输入与产物 | 执行条件 |
|---|---|---|
| intake | source 批次目录 → 工作副本、清单、文件索引 | 建议整批单独运行一次，后续按实际打标结果选片 |
| audit | transcript 转写，可选 glossary → 幻觉及专名报告 | 在粗剪前运行，存在幻觉会拦截 |
| roughcut | draft 明文口播母稿、srt 最终字幕 → 结构核验后的文件引用 | 打标和口播剪辑仍在已部署的工作台完成。选了 audit 时先通过审计 |
| verify | plan 逐期绑定主副识别和字幕 → v2 回执 | 选了 roughcut 时等待母稿，核对 notes 并人工复听 |
| storyboard | manuscript 定稿、可选 storyboard 已有计划 → 标准分镜、筷子批次 | 无已有计划时调用 DSH 规划。新主题仍须在生产机试一条再放量 |
| shots | clips 已下载空镜的片段数组 → 空镜清单和避让范围 | 可等 storyboard。片段字段 path、start_sec、duration_sec |
| chapter | chapters、style、最终字幕 → 对时文件、MP4 和回填清单 | 优先沿用本期 roughcut.srt，独立执行时传 srt。每期一条 |
| namebar | spec、start_s、duration_s → 透明 PNG、回填和避让清单 | 样式和顺序来自方案，支持显式字体路径 |
| kinetic | beats → 透明 MOV、含各拍时间的清单 | 验证文字方案后逐拍渲染 |
| sfx | 可选 sfx_root → 音效计划 | 依赖 kinetic，并检查音效文件 |
| icons | brief、可选 avoid_ranges → 图标落点 | 自动合并已选空镜、人名条及文字动效避让 |
| compose | 从本期 roughcut 重新合轨并校验 → 新草稿 | 必须有 roughcut 和 verify。按选中层回填。图标优先使用缓存，只有显式 icon_auto_generate=true 才允许在线补图 |
| register | batch_dir、subject、episode、dst、可选 cover → 批次清单和登记结果 | 可选。在合成后登记生成进度，按本次完整配置刷新 hl、sfx、overlay、shots，保留历史签验。不要用于只补部分字段的任务 |

未提供的外部文件不会自动制作。上游时间轴改变后会重跑所选下游，更新章节对时、图标避让、合轨等计算。手工选择的空镜时间和文字拍点仍须由制作者按新字幕更新，调度器不能判断其语义落点是否准确。计划和字幕应属于本期。

## 状态与复用

步骤状态为 pending、running、done、waiting、failed 或 blocked。缺文件时补齐后续跑，执行失败看日志，blocked 列出尚未完成的依赖。异常退出后系统释放写锁，下一次写入将旧运行标为 interrupted，保留已完成证据。复用要同时满足模块版本、输入参数、输入文件内容、上游尝试编号和已有产物摘要一致。清单引用的媒体、语义证据也参与检查。未显式指定的系统字体、外部服务版本变化后，应显式重跑相应模块。

## 扩展模块

`python scripts/production.py modules` 输出模块版本、输入、输出和依赖。`python scripts/production.py schema` 导出应用模板后 `plan.steps` 的 JSON Schema。新模块在 [production_modules.py](../scripts/production_modules.py) 注册可信适配器，不能由任务文件指定任意命令。

```python
@module("summary", {"source_file": "file"}, "report", after=("audit",), version=1)
def summary(c):
    text = Path(c.params["source_file"]).read_text(encoding="utf-8")
    return {"report": write(c.out / "summary.json", {"characters": len(text)})}
```

`requires` 必须同时启用，`after` 只关联已选步骤。输入使用 file、dir、path、text、int、seconds、bool，尾缀问号表示可选。输出键必须与声明一致，文件必须非空。模块行为变化要提升 version。新清单若引用额外媒体，补充引用摘要逻辑。要在合轨时显示新图层，还应声明回填顺序并接入合成器。仅新增现有引擎支持的样式时使用外置模板目录。
