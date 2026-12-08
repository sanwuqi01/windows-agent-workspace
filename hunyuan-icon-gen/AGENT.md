# hunyuan-icon-gen v3

根据本期口播提炼具象实体，编译为 `frosted_3d` 图标，再铺入剪映独立的 **图标叠加** 轨。使用 Python 3.10+ 标准库和现有 FFmpeg。生图模型为 `hy-image-v3.5-preview`，统一使用半透明纯白磨砂玻璃、`#FFF589` 暖金内核和纯黑底。

## 1. Agent 读完整 SRT，编写本期提案

通读完整定稿 `.srt`，在可以看见口播人物的时段选取能帮助理解的实体，以本期时间轴为准。将全片时长和候选项写入外部工作目录的 `icon_brief.json`。

```json
{
  "episode_id": "ep02_孕期必吃三样",
  "duration_s": 72.4,
  "items": [
    {
      "concept_id": "salmon_dha",
      "visual_subject": "一片三文鱼切片，搭配代表 DHA 的分子球",
      "subtitle_ref": "每周吃两次深海鱼补充DHA",
      "start_s": 12.4,
      "duration_s": 3.5,
      "corner": "top_right",
      "scale": 0.28
    }
  ]
}
```

- `concept_id` 只用英文字母、数字、下划线、连字符。同一期每个概念只出现一次，大小写变体也按重复处理。同一视觉跨期复用时保持 ID 拼写一致，语义或主体变化时使用新 ID。
- `visual_subject` 用 4–80 字描述主体，由编译器套用统一风格模板。`subtitle_ref` 填对应的原字幕，方便回查。
- 单图 2.5–4.5 秒，起点大于等于 0，片尾允许 0.05 秒误差。手选角位为 `top_right`、`top_left`、`mid_right` 或 `mid_left`。省略 `corner` 时按时间顺序在右上和左上交替，省略 `scale` 时使用 `0.28`。

## 2. 编译密度和避障

```bat
hunyuan-icon-gen\run.cmd compile "<本期工作目录>\icon_brief.json" "<本期工作目录>\icon_placements.json" --avoid-ranges "<本期工作目录>\avoid_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
```

- 将已定位的 AI 空镜、重拍等全屏避让时段放入 `--avoid-ranges`。支持 `[{ "start_s": 10, "end_s": 15 }]`、`{"ranges": [...]}`、`{"shots": [{ "start_s": 10, "duration_s": 5 }]}` 和 `{"clips": [...]}`。编译器先把避让区间限制到全片时长内，合并后只扣一次。图标与任一避让时段有超过 1 微秒的重叠时拦截，并报告图标 ID 和冲突时段。
- 可用口播少于 20 秒时推荐 0–2 个。其余按每 12–18 秒一个计算，下限取 `max(2, floor(available_s / 18))` 并封顶 6，上限取 `max(下限 + 1, ceil(available_s / 12))` 并封顶 8。30 秒推荐 2–3 个，48 秒推荐 2–4 个，72 秒推荐 4–6 个。
- 图标数超过推荐上限即拦截。低于下限时允许精简方案，包括 0 个，并在 `pacing_summary.density_status` 写入 `below_minimum`，同时输出 `density_warning`。传入 `--strict-density` 时低于下限也拦截。
- 上一图结束到下一图开始默认至少隔 6 秒，可用 `--min-gap` 调整。全屏避让和纯文字排版参数均可省略。单独传入 `--kinetic-manifest` 时，`clips` 同屏重叠会在 `warnings[]` 标记拍号和时段，供 Agent 或剪辑人员避开同侧。
- 输出的 v3 `icon_placements.json` 包含 `pacing_summary`、`warnings[]` 和带 `prompt` 的 `items[]`。检查警告和落点后即可上轨。编译只写 JSON，`-` 可改为输出到 stdout。

## 3. 生成、去背并上轨

确认剪映已完全退出、`draft_content.json` 首字节是 `{`，并按生产流程先备份 `root_meta_info.json`。

```bat
hunyuan-icon-gen\run.cmd inject "<本期工作目录>\icon_placements.json" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文 draft_content.json>" --auto-generate --shared-cache "<外部跨期目录>\hunyuan_icons"
```

按 `<concept_id>_alpha.png` 查找，先查当期缓存，再查可选的共享缓存。共享命中时复制到当期缓存，剪映始终引用当期文件。缓存未命中且启用了 `--auto-generate` 时，通过方案 A 的 CloudBase HTTP 触发器生图，去黑底生成 512×512 RGBA PNG，并写入当期缓存和已启用的共享缓存。只在实际发起生图时读取 HTTP 配置。跨期缓存键只取 `concept_id`。

CloudBase 云函数使用 `X-Icon-Token` 鉴权，服务端读取 `ICON_API_TOKEN`。Win 11 通过环境变量 `CLOUDBASE_ICON_URL` / `CLOUDBASE_ICON_TOKEN` 或仓库外的 `%USERPROFILE%\.dsh\hunyuan_icon.json` 提供触发地址和口令。云端资产放在 `kinetic-icons/frosted_3d/`，沿用模型默认水印。提案、落点、缓存、草稿和凭据放在外部工作目录。路径守卫将 `EXCLUDED_RUNTIME_TOP_DIRS` 中的运行目录视作外部目录，拒绝写入代码目录。

剪映轨道 `render_index=11500`，位于 AI 空镜之上、纯文字排版之下，可手动调整大小与位置。重复执行会替换本模块的轨道和素材记录。v3 的空 `items` 会清理旧图标轨，适用于本期取消图标。脚本完成后仍需在剪映中检查播放效果。

## 旧命令与离线兜底

```bat
hunyuan-icon-gen\run.cmd plan "<正文、SRT 或 beats.json>" - --max 4
hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<本期工作目录>\icons_cache" --out-manifest "<本期工作目录>\icons_manifest.json"
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<外部输出>\icon_alpha.png" --bg black
```

`plan` 使用固定关键词表作为离线兜底，输出旧版生图计划，可由 `generate` 批量处理。`inject` 仍可读取带本地或 URL `source` 的旧落点。
