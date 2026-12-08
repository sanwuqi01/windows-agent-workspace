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

- `concept_id` 使用 1–64 个英文字母、数字、下划线或连字符。同一期每个概念只出现一次，大小写变体也按重复处理。跨期复用取决于 ID 和出图描述。
- `visual_subject` 用 4–80 字描述主体，由编译器套用统一风格模板。`subtitle_ref` 填对应的原字幕，方便回查。
- 单图 2.5–4.5 秒，起点大于等于 0。落点、冷却和避让统一按四舍五入后的整数微秒判断。片尾最多容忍 0.05 秒测量误差，写入前裁到实际片尾，裁完少于 2.5 秒即报错。手选角位为 `top_right`、`top_left`、`mid_right` 或 `mid_left`。省略 `corner` 时按时间顺序在右上和左上交替，省略 `scale` 时使用 `0.28`。

## 2. 编译密度和避障

```bat
hunyuan-icon-gen\run.cmd compile "<本期工作目录>\icon_brief.json" "<本期工作目录>\icon_placements.json" --avoid-ranges "<本期工作目录>\avoid_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
```

- 将已定位的 AI 空镜、重拍等全屏避让时段放入 `--avoid-ranges`。支持 `[{ "start_s": 10, "end_s": 15 }]`、`{"ranges": [...]}`、`{"shots": [{ "start_s": 10, "duration_s": 5 }]}` 和 `{"clips": [...]}`。避让和纯文字排版条目同时提供 `end_s`、`duration_s` 时，两种终点最多相差 0.001 秒。编译器先把避让区间限制到全片时长内，合并后只扣一次。图标与避让时段重叠至少 1 微秒时拦截，并报告图标 ID 和冲突时段。
- 可用口播少于 20 秒时推荐 0–2 个。其余按每 12–18 秒一个计算，下限取 `max(2, floor(available_s / 18))` 并封顶 6，上限取 `max(下限 + 1, ceil(available_s / 12))` 并封顶 8。30 秒推荐 2–3 个，48 秒推荐 2–4 个，72 秒推荐 4–6 个。
- 图标数超过推荐上限即拦截。低于下限时允许精简方案，包括 0 个，并在 `pacing_summary.density_status` 写入 `below_minimum`，同时输出 `density_warning`。传入 `--strict-density` 时低于下限也拦截。
- 上一图结束到下一图开始默认至少隔 6 秒，可用 `--min-gap` 调整。全屏避让和纯文字排版参数均可省略。单独传入 `--kinetic-manifest` 时，`clips` 同屏重叠会在 `warnings[]` 标记拍号和时段，供 Agent 或剪辑人员避开同侧。
- 输出的 v3 `icon_placements.json` 包含 `pacing_summary`、`warnings[]`、带 `prompt` 的 `items[]`，以及提供过避让数据时的有效区间。注入 v3 落点时会复核数量、时码、冷却和避让，并用草稿主轨复核片尾。编译只写 JSON，`-` 可改为输出到 stdout。

## 3. 生成、去背并上轨

确认剪映已完全退出、`draft_content.json` 首字节是 `{`，并按生产流程先备份 `root_meta_info.json`。

```bat
hunyuan-icon-gen\run.cmd inject "<本期工作目录>\icon_placements.json" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文 draft_content.json>" --auto-generate --shared-cache "<外部跨期目录>\hunyuan_icons"
```

两级缓存都按 `lowercase(concept_id) + prompt_hash` 精确命中，文件名为 `<concept_id_lower>_<fingerprint>_alpha.png`。`fingerprint` 取规范化风格、模型、提示词的 SHA-256 前 12 位。主体或提示词变化时生成独立缓存文件。先查当期，再查共享，命中共享时原子复制到当期供剪映使用。无提示词的旧调用可继续读取当期预置的 `<concept_id>_alpha.png`，显式 `source` 也只使用当期缓存。

缓存和上轨图片必须通过 512×512、8-bit RGBA PNG 的完整性校验。软链接直接拒绝，损坏缓存可在启用 `--auto-generate` 时重新生成。整份计划及缓存路径通过预检后，实际需要生图时才读取 HTTP 配置。下载与去背在临时目录内完成，验证通过后先原子发布当期缓存，再发布共享缓存。

CloudBase 云函数使用 `X-Icon-Token` 鉴权，服务端读取 `ICON_API_TOKEN`。Win 11 通过环境变量 `CLOUDBASE_ICON_URL` / `CLOUDBASE_ICON_TOKEN` 或仓库外的 `%USERPROFILE%\.dsh\hunyuan_icon.json` 提供触发地址和口令。云端资产放在 `kinetic-icons/frosted_3d/`，沿用模型默认水印。提案、落点、缓存、草稿和凭据放在外部工作目录。路径守卫将 `EXCLUDED_RUNTIME_TOP_DIRS` 中的运行目录视作外部目录，拒绝写入代码目录。

剪映轨道 `render_index=11500`，位于 AI 空镜之上、纯文字排版之下，可手动调整大小与位置。更新和 v3 空 `items` 清理都只处理 `hunyuan_icon_managed: true` 的轨道，手工同名轨和保留轨仍在引用的素材均保留。草稿通过引用检查后原子替换。脚本完成后仍需在剪映中检查播放效果。

## 旧命令与离线兜底

```bat
hunyuan-icon-gen\run.cmd plan "<正文、SRT 或 beats.json>" - --max 4
hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<本期工作目录>\icons_cache" --out-manifest "<本期工作目录>\icons_manifest.json"
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<外部输出>\icon_alpha.png" --bg black
```

`plan` 使用固定关键词表作为离线兜底，输出旧版生图计划，可由 `generate` 批量处理。`inject` 仍可读取带本地或 URL `source` 的旧落点。
