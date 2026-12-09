# hunyuan-icon-gen v3.3 台词重点词高密度驱动

根据本期口播提炼具象实体，编译为 `frosted_3d` 图标，再铺入剪映独立的 **图标叠加** 轨。使用 Python 3.10+ 标准库和现有 FFmpeg。生图模型为 `hy-image-v3.5-preview`，统一使用半透明纯白磨砂玻璃、`#FFF589` 暖金内核和纯黑底。

## 1. Agent 读完整 SRT，编写本期提案

通读完整定稿 `.srt`，在干净的裸口播空档内选取能帮助理解的具象重点词，贴着该词的台词时码落点。60–75 秒的单条口播建议排 6–10 个图标，默认右上、左上交替，实际数量按重点词和可用窗口决定。严格避让 AI 空镜、纯文字排版、医生人名条和重拍时段。将全片时长和候选项写入外部工作目录的 `icon_brief.json`。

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

- `concept_id` 使用 1–64 个英文字母、数字、下划线或连字符。同一期每个概念只出现一次，大小写变体也按重复处理。分期处理时，共享缓存按 ID 和视觉指纹复用。多期合并时，整份提案的 ID 必须唯一，同概念可用带期号的 ID（如 `ep02_folic`）。注入前可在各落点项用 `source` 引用同一张已去背缓存图，并设置 `already_transparent: true`。
- `visual_subject` 用 4–80 字描述主体，由编译器套用统一风格模板。`subtitle_ref` 填对应的原字幕，方便回查。
- 单图 1.5–4.5 秒，起点大于等于 0。上一图结束到下一图开始默认至少隔 0.5 秒，可用 `compile --min-gap` 调整。落点、冷却和避让统一按四舍五入后的整数微秒判断。片尾最多容忍 0.05 秒测量误差，写入前裁到实际片尾，裁完少于 1.5 秒即报错。手选角位为 `top_right`、`top_left`、`mid_right` 或 `mid_left`。省略 `scale` 时使用 `0.28`。

## 2. 动态有效空档配额和避障

```bat
hunyuan-icon-gen\run.cmd free-windows --duration 72.4 --avoid-ranges "<本期工作目录>\empty_shots.json" --avoid-ranges "<本期工作目录>\namebar_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
hunyuan-icon-gen\run.cmd compile "<本期工作目录>\icon_brief.json" "<本期工作目录>\icon_placements.json" --avoid-ranges "<本期工作目录>\empty_shots.json" --avoid-ranges "<本期工作目录>\namebar_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
```

- AI 空镜、重拍、人名条和 `--kinetic-manifest` 中的纯文字排版 clips 默认作为硬避让。`--avoid-ranges` 可重复传入，所有硬避让区间按整数微秒求并集。图标与占位区间重叠至少 1 微秒即报错，并指出来源及起止秒数。避让条目支持 `[{ "start_s": 10, "end_s": 15 }]`、`{"ranges": [...]}`、`{"shots": [{ "start_s": 10, "duration_s": 5 }]}` 和 `{"clips": [...]}`。同一条目同时提供 `end_s`、`duration_s` 时，按整数微秒计算两种终点，最多允许相差 1000 微秒，并取较晚终点。
- `free-windows --duration <秒>` 可在写 `icon_brief.json` 前列出裸口播空档。可重复指定 `--avoid-ranges` 并提供 `--kinetic-manifest`，默认只显示至少 1.5 秒的窗口，可用 `--min-duration` 调整阈值。结果 JSON 输出到 stdout，也可用 `--output` 写入外部工作目录。
- `free-windows` 和 `compile` 都支持 `--tail-guard <秒>`，默认 `1.5`，传 `--tail-guard 0` 关闭。全片长于留白加 1.5 秒时，窗口搜索截止在片尾留白起点。显式落点结束在留白内时，`compile` 在 `warnings[]` 中提示提前。片尾 0.05 秒硬校验仍适用。
- `pacing_summary.available_s` 记录扣除硬避让并集后的总时长。`usable_s` 取留白之后剩余的所有至少 1.5 秒的窗口长度之和，按整数微秒求和后精确换算为秒。`free_window_count` 记录窗口数量，`tail_guard_s` 记录留白设置。
- `max_fittable` 按 1.5 秒图标从各窗口的最早可用时刻排起，计入跨窗冷却。多期合并按整稿时间轴计算。`usable_s >= 10` 时，上限取 `max_fittable`，推荐下限取 `min(max(2, floor(usable_s / 16)), max_fittable)`。`usable_s < 10` 时，下限为 0，上限取 2 和 `max_fittable` 中的较大值，各落点仍须通过时码和避让校验。
- 低于下限会写入 `below_minimum` 和 `density_warning`，传入 `--strict-density` 时拦截。超过上限直接拦截。调试时可用 `--allow-kinetic-overlap` 将纯文字排版降为同屏提示。
- `icon_placements.json` 沿用 `schema_version=3`，包含 `pacing_summary`、`warnings[]`、带 `prompt` 的 `items[]`、全量硬避让 `avoid_ranges[]` 和 `free_windows[]`。`inject` 按草稿真实主轨时长（含连续静帧）和计划片尾留白，把计划避让与草稿内纯文字排版、AI 空镜、人名条占位合并，按同一有效空档公式复核上限，并核验片尾、时码、冷却和避让。仅供调试的 `--allow-draft-track-overlap` 跳过自动扫描的草稿占位。编译只写 JSON，`-` 可输出到 stdout。

## 3. 生成、去背并上轨

确认剪映已完全退出、`draft_content.json` 首字节是 `{`，并按生产流程先备份 `root_meta_info.json`。

```bat
hunyuan-icon-gen\run.cmd inject "<本期工作目录>\icon_placements.json" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文 draft_content.json>" --auto-generate --shared-cache "<外部跨期目录>\hunyuan_icons"
```

两级缓存都按小写 `concept_id` 和视觉指纹命中，文件名为 `<concept_id_lower>_<fingerprint>_alpha.png`。`fingerprint` 取规范化风格、模型、提示词、去背底色 `key_bg` 及显式来源（如有）的 SHA-256 前 16 位。先查当期，再查共享，命中共享时原子复制到当期供剪映使用。默认黑底且无提示词的旧调用可继续读取当期预置的 `<concept_id>_alpha.png`，显式 `source` 也只使用当期缓存。

缓存和上轨图片必须通过 512×512、8-bit RGBA PNG 的完整性校验，支持 Adam7 交错。图像和缓存路径的文件及父目录均检查软链接。PNG 原图在交给 FFmpeg 前检查区块、CRC、IDAT 压缩流及符合原图规格的扫描线。损坏缓存可在启用 `--auto-generate` 时重新生成。整份计划通过预检后，实际需要生图时才读取 HTTP 配置。整批图标在临时目录内完成下载、去背与校验后，先原子发布当期缓存文件，再原子替换草稿。草稿提交后，从当期缓存同步缺失或损坏的共享条目。同步失败时命令仍成功，返回 `shared_cache_warnings[]` 并向 stderr 输出警告，使用相同参数可重试补齐。

CloudBase 云函数使用 `X-Icon-Token` 鉴权，服务端读取 `ICON_API_TOKEN`。Win 11 通过环境变量 `CLOUDBASE_ICON_URL` / `CLOUDBASE_ICON_TOKEN` 或仓库外的 `%USERPROFILE%\.dsh\hunyuan_icon.json` 提供触发地址和口令。云端资产放在 `kinetic-icons/frosted_3d/`，沿用模型默认水印。提案、落点、缓存、草稿和凭据放在外部工作目录。路径守卫将 `EXCLUDED_RUNTIME_TOP_DIRS` 中的运行目录视作外部目录，拒绝写入代码目录。

剪映轨道 `render_index=11500`，位于 AI 空镜之上、纯文字排版之下，可手动调整大小与位置。更新和 v3 空 `items` 清理都只处理 `hunyuan_icon_managed: true` 的轨道，手工同名轨和保留轨仍在引用的素材均保留。草稿通过引用检查后原子替换。脚本完成后仍需在剪映中检查播放效果。

## 旧命令与离线兜底

```bat
hunyuan-icon-gen\run.cmd plan "<正文、SRT 或 beats.json>" - --max 4
hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<本期工作目录>\icons_cache" --out-manifest "<本期工作目录>\icons_manifest.json"
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<外部输出>\icon_alpha.png" --bg black
```

`plan` 使用固定关键词表作为离线兜底，输出旧版生图计划，可由 `generate` 批量处理。`inject` 仍可读取带本地或 URL `source` 的旧落点。
