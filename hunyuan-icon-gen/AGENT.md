# hunyuan-icon-gen v3.6 口播实物图标

默认使用 `watercolor` 彩铅水彩。每次生成只提交一个具象名词对应的物件，水彩保留本色，彩铅强调轮廓和识别细节。文字强调色只用于文字，不把所有物件套成同一色板。图标独立放在 **图标叠加** 照片轨，和纯文字动效错开出场。

混元 `hy-image-v3.5-preview` 生成黑底原图。按边缘亮度估算黑底范围，FFmpeg 去背，Pillow 等比居中并加轻微投影。保留原图色彩、明暗过渡、角标和透明留白。水彩图清理散点并检查分离主体，发现明显的第二个物件时终止发布。主体靠近右下角标时，向上留出间隔。生产环境使用 Python 3.10+、FFmpeg 和 Pillow 9.1+。

## 1. 先核对定稿原词和画面，再写提案

通读本期最终 SRT，用 `free-windows --draft` 看每个干净口播空档实际讲了什么。只选值得配图、观众一眼能认出的物件。一次提取一个字幕原词，选一个可画的名词，每张只出现一件实物。讲贫血画一枚红细胞，讲维生素 B6 画一只药瓶，讲胶囊画一粒胶囊。药瓶旁不加药片，红细胞旁不加血滴。讲短信只画一部手机，消息气泡留在屏幕内。并列名词有各自时码和空档才分开出场，时间不足时只选最重要的一个。

如果原词被空镜、人名条、文字动效或重拍占用，省略这一项。不要把它挪到别的台词，也不要按时长凑数。看实际帧选择人物留白侧，同一机位优先固定一侧。章节条下沿、脸部、字幕和重点词都应留出空间。没有合适的项可用空数组。提案写入外部工作目录的 `icon_brief.json`。

```json
{
  "episode_id": "ep01",
  "duration_s": 72.4,
  "corner": "top_left",
  "items": [
    {
      "concept_id": "red_blood_cell",
      "keyword": "贫血",
      "noun": "红细胞",
      "subtitle_ref": "预防贫血",
      "start_s": 12.4,
      "duration_s": 1.8
    }
  ]
}
```

- `concept_id` 使用 1–64 个英文字母、数字、下划线或连字符。同一期每个概念只出现一次，大小写变体也按重复处理。分期处理时，共享缓存按 ID 和视觉指纹复用。多期合并时，整份提案的 ID 必须唯一，同概念可用带期号的 ID（如 `ep02_folic`）。注入前可在各落点项用 `source` 引用同一张已去背缓存图，并设置 `already_transparent: true`。
- `keyword` 填实际说出的短词，能在单条定稿字幕或被拆出的重点词中直接找到。`subtitle_ref` 可填含此词的原句，省略时使用原词。旧提案没有 `keyword` 时按完整 `subtitle_ref` 核对。图标最多提前 0.3 秒，和对应字幕至少重叠 0.2 秒。只向混元提交物件描述和风格，无需发送字幕原句。
- `keyword` 只负责定稿对时，`noun` 只指定一个要画的实物。命中词表时可省略 `noun`，例如“贫血”自动选择“红细胞”。词表外可直接填写“听诊器”等具体名词。并列词与数量组合会被拦截。默认水彩按单个名词构造提示词，不拼接原句或旧的 `visual_subject`。仅旧提案两字段都没有时兼容 4–80 字的单物件 `visual_subject`。需其他风格可显式指定 `style_id` 为 `object_color`、`kinetic_ink`、`clinical_3d` 或 `frosted_3d`。
- 旧提案移除旧 `style_id`，将组合描述改成单个 `keyword` 和 `noun` 后重新 `compile`。旧落点和旧缓存仍按原风格使用。抽查时把图标放回实拍画面，按手机观看比例确认关键细节能辨认，深色材质没有被抠空，和章节条、字幕及重点词各留出空间。
- 默认左上，整期或单项可用 `corner` 选侧。单项优先。默认 `scale=0.34`，去背后按可见主体长边占方图约 86% 居中，在 1080 宽竖屏上约 316 像素。保留模型角标。新图主体为空、过小、过散或触边时先检查原图。手工替换的透明 PNG 保持原样。
- 单图 1.5–4.5 秒，起点大于等于 0。上一图结束到下一图开始默认至少隔 0.5 秒，可用 `compile --min-gap` 调整。落点、冷却和避让统一按四舍五入后的整数微秒判断。片尾最多容忍 0.05 秒测量误差，写入前裁到实际片尾，裁完少于 1.5 秒即报错。手选角位为 `top_right`、`top_left`、`mid_right` 或 `mid_left`。

## 2. 定稿对时与避让

```bat
hunyuan-icon-gen\run.cmd free-windows --duration 72.4 --draft "<明文 draft_content.json>" --avoid-ranges "<本期工作目录>\empty_shots.json" --avoid-ranges "<本期工作目录>\namebar_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
hunyuan-icon-gen\run.cmd compile "<本期工作目录>\icon_brief.json" "<本期工作目录>\icon_placements.json" --draft "<明文 draft_content.json>" --avoid-ranges "<本期工作目录>\empty_shots.json" --avoid-ranges "<本期工作目录>\namebar_ranges.json" --kinetic-manifest "<本期工作目录>\kinetic_manifest.json"
```

- 工作台预检和生产步骤自动读取本期 `roughcut.draft`。没有可读字幕时回退到 `roughcut.srt`，独立编译可传 `--srt`。工作台按原词标记图标，回填前再对照草稿时码。发现错位先修订提案。旧版落点要从提案重新编译，旧图不会被新版风格缓存命中。
- AI 空镜、重拍、人名条和 `--kinetic-manifest` 中的纯文字排版 clips 默认作为硬避让。`--avoid-ranges` 可重复传入，所有硬避让区间按整数微秒求并集。图标与占位区间重叠至少 1 微秒即报错，并指出来源及起止秒数。避让条目支持 `[{ "start_s": 10, "end_s": 15 }]`、`{"ranges": [...]}`、`{"shots": [{ "start_s": 10, "duration_s": 5 }]}` 和 `{"clips": [...]}`。同一条目同时提供 `end_s`、`duration_s` 时，按整数微秒计算两种终点，最多允许相差 1000 微秒，并取较晚终点。
- `free-windows --duration <秒>` 可在写 `icon_brief.json` 前列出裸口播空档。可重复指定 `--avoid-ranges` 并提供 `--kinetic-manifest`，默认只显示至少 1.5 秒的窗口，可用 `--min-duration` 调整阈值。结果 JSON 输出到 stdout，也可用 `--output` 写入外部工作目录。
- `free-windows` 和 `compile` 都支持 `--tail-guard <秒>`，默认 `1.5`，传 `--tail-guard 0` 关闭。全片长于留白加 1.5 秒时，窗口搜索截止在片尾留白起点。显式落点结束在留白内时，`compile` 在 `warnings[]` 中提示提前。片尾 0.05 秒硬校验仍适用。
- `pacing_summary.available_s` 记录扣除硬避让并集后的总时长。`usable_s` 取留白之后剩余的所有至少 1.5 秒的窗口长度之和，按整数微秒求和后精确换算为秒。`free_window_count` 记录窗口数量，`tail_guard_s` 记录留白设置。
- `max_fittable` 按 1.5 秒图标从各窗口的最早可用时刻排起，计入跨窗冷却。多期合并按整稿时间轴计算。传定稿草稿或 SRT 时默认下限为 0。离线估算或显式 `--strict-density` 时，`usable_s >= 10` 时，上限取 `max_fittable`，推荐下限取 `min(max(2, floor(usable_s / 16)), max_fittable)`。`usable_s < 10` 时，下限为 0，上限取 2 和 `max_fittable` 中的较大值，各落点仍须通过时码和避让校验。
- 低于下限会写入 `below_minimum` 和 `density_warning`，传入 `--strict-density` 时拦截。超过上限直接拦截。调试时可用 `--allow-kinetic-overlap` 将纯文字排版降为同屏提示。
- `icon_placements.json` 沿用 `schema_version=3`，包含 `pacing_summary`、`warnings[]`、带 `prompt` 的 `items[]`、全量硬避让 `avoid_ranges[]` 和 `free_windows[]`。`inject` 按草稿真实主轨时长（含连续静帧）和计划片尾留白，把计划避让与草稿内纯文字排版、AI 空镜、人名条占位合并，按同一有效空档公式复核上限，并核验片尾、时码、冷却和避让。仅供调试的 `--allow-draft-track-overlap` 跳过自动扫描的草稿占位。编译只写 JSON，`-` 可输出到 stdout。

## 3. 生成、去背并上轨

需要混元生图时直接使用 Win 11 CloudBase，不弹窗索要额外确认。按本次任务约定的数量执行，复用已有缓存，只补缺图。生产任务需要补图时设置 `compose.icon_auto_generate=true` 或使用下方命令。仅做预检、规划或离线任务时保持离线。

确认剪映已完全退出、`draft_content.json` 首字节是 `{`，并按生产流程先备份 `root_meta_info.json`。

```bat
hunyuan-icon-gen\run.cmd inject "<本期工作目录>\icon_placements.json" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文 draft_content.json>" --auto-generate --shared-cache "<外部跨期目录>\hunyuan_icons"
```

两级缓存都按小写 `concept_id` 和视觉指纹命中，文件名为 `<concept_id_lower>_<fingerprint>_alpha.png`。`fingerprint` 取规范化风格、模型、提示词、去背底色 `key_bg` 及显式来源（如有）的 SHA-256 前 16 位。先查当期，再查共享，命中共享时原子复制到当期供剪映使用。默认黑底且无提示词的旧调用可继续读取当期预置的 `<concept_id>_alpha.png`，显式 `source` 也只使用当期缓存。

缓存和上轨图片必须通过 512×512、8-bit RGBA PNG 的完整性校验，支持 Adam7 交错。图像和缓存路径的文件及父目录均检查软链接。PNG 原图在交给 FFmpeg 前检查区块、CRC、IDAT 压缩流及符合原图规格的扫描线。损坏缓存可在启用 `--auto-generate` 时重新生成。整份计划通过预检后，实际需要生图时才读取 HTTP 配置。整批图标在临时目录内完成下载、去背与校验后，先原子发布当期缓存文件，再原子替换草稿。草稿提交后，从当期缓存同步缺失或损坏的共享条目。同步失败时命令仍成功，返回 `shared_cache_warnings[]` 并向 stderr 输出警告，使用相同参数可重试补齐。

CloudBase 云函数使用 `X-Icon-Token` 鉴权，服务端读取 `ICON_API_TOKEN`。Win 11 通过环境变量 `CLOUDBASE_ICON_URL` / `CLOUDBASE_ICON_TOKEN` 或仓库外的 `%USERPROFILE%\.dsh\hunyuan_icon.json` 提供触发地址和口令。云端存储沿用历史目录 `kinetic-icons/frosted_3d/` 和默认水印。视觉风格由本地计划的 `style_id` 和实际提交的提示词决定。提案、落点、缓存、草稿和凭据放在外部工作目录。路径守卫将 `EXCLUDED_RUNTIME_TOP_DIRS` 中的运行目录视作外部目录，拒绝写入代码目录。

剪映轨道 `render_index=11500`，位于 AI 空镜之上、纯文字排版之下，可手动调整大小与位置。更新和 v3 空 `items` 清理都只处理 `hunyuan_icon_managed: true` 的轨道，手工同名轨和保留轨仍在引用的素材均保留。草稿通过引用检查后原子替换。脚本完成后仍需在剪映中检查播放效果。

## 旧命令与离线兜底

```bat
hunyuan-icon-gen\run.cmd plan "<正文、SRT 或 beats.json>" - --max 4
hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<本期工作目录>\icons_cache" --out-manifest "<本期工作目录>\icons_manifest.json"
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<外部输出>\icon_alpha.png" --bg black --fit-subject
```

`plan` 使用固定关键词表作为离线兜底，输出旧版生图计划，可由 `generate` 批量处理。`inject` 仍可读取带本地或 URL `source` 的旧落点。
