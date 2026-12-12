# 单个包装素材返工

对同一期保留原 `task` 和工作区 `--root`，在需要改动的模块配置中加入 `edits`。三个模块各自读取一份替换清单，清单路径以 `task.json` 所在目录为基准。清单中的替换素材路径以清单所在目录为基准。

| 任务配置 | `id` 的来源 | 替换素材 |
| --- | --- | --- |
| `modules.shots.edits` | 原 `modules.shots.clips` 的片段 `id`。旧清单可先为目标片段补一个唯一 `id` | 有视频轨且足以覆盖原片段时长的本地视频 |
| `modules.icons.edits` | 图标 `brief` 或 `placements.json` 的唯一 `concept_id` | 512×512 RGBA PNG |
| `modules.sfx.edits` | `sfx_plan.json` 的 `items[].id`，格式为 `拍点 id:动画段` | 有音轨且足以覆盖原音效时长的本地文件 |

例如在 `modules.shots` 加入 `"edits": "shot-replacements.json"`，再写入以下清单。其余两类使用同一格式。

```json
{
  "schema_version": 1,
  "replacements": [
    {"id": "shot-03", "path": "review/shot-03-v2.mp4"}
  ]
}
```

同一清单可列多个唯一 `id`。替换空镜和音效时，脚本通过 `ffprobe` 确认轨道及可用时长。可用 `FFPROBE_BIN` 指定可执行文件。替换音效时以当前规划实际入轨的 `id` 为准。原计划中被最小间隔或每拍数量规则过滤的事件没有可替换的入轨项。文字拍点宜使用唯一、长期保留的 `beats[].id`，以便插入或调整拍序后继续定位对应音效。

```powershell
python scripts\production.py resume --root F:\production-work task.json
```

被选中的素材会复制到本次步骤产物目录，脚本保留原时码、顺序、图标位置和音量。空镜返工重写片段清单并重算图标避让。图标返工使用新图文件和原落点。音效返工发布一份新计划，合轨直接读取其素材路径。任务启用 `compose` 时会从口播母稿生成新草稿，旧步骤产物和母稿保留。校验通过的草稿仍须在剪映播放和听审后登记验收。

## 逐拍渲染缓存

整份动效输入一致时继续复用整个 `kinetic` 步骤。编辑部分拍点后，新一轮清单中的 `clips[].cache_hit` 标出哪些素材沿用历史产物。命中拍点会复制到本轮独立目录并核对 SHA-256。缺失或校验失败的片段重新渲染。

逐拍命中取决于渲染器、字体、浏览器、FFmpeg、全局配色和节奏、输出规格、该拍文字和有效动画编排。同版式拍点的相对顺序变化可能改变编排，受影响的拍点会按新编排渲染。仅移动入轨时间或调整字幕引用时，可继续复用画面，清单和音效时间按本轮输入生成。缓存按任务和步骤证据隔离。显式 `rerun --module kinetic` 强制重渲当前计划的每一拍。

## 可复现的渲染实测

在外部临时目录复制 `kinetic-typography/examples/lidanzhu_v3_multidir.json`，保留前三拍，三拍各设 `duration_s: 1.5` 和全局 `fps: 30`。任务只启用 `kinetic` 并设置 `workers: 2`。首次 `run` 后原样 `resume`，再把第二拍的 `step2_track` 改为 `试验词条` 并 `resume`，最后 `rerun --module kinetic`。同一目录和 `task` 下记录各次的墙钟耗时、步骤 `reused`、清单 `cache_hit` 及三个 MOV 的 SHA-256。

| macOS 本地 Chrome 和 FFmpeg | 耗时 | 渲染情况 |
| --- | ---: | --- |
| 首次运行 | 5.902 秒 | 渲染三拍 |
| 相同输入 | 0.049 秒 | 整步命中 |
| 只改第二拍 | 3.415 秒 | 复用第一、三拍，重渲第二拍 |
| 强制重跑 | 5.400 秒 | 渲染三拍 |

未编辑两拍保持 `bd276bbb…f4e` 和 `9c9f177c…0c59`。第二拍由 `537e835b…a078` 变为 `0af0f262…584a`。强制重跑与局部重跑的三个完整 SHA-256 逐一相等。`ffprobe` 确认三拍都是 1080×1920 的 PNG/RGBA MOV，30 fps、各 45 帧。用 FFmpeg 解码各段 0.85 秒处的帧，三段的 alpha 最小值为 0、最大值为 255。这些数据来自单次 macOS 本地测试。
