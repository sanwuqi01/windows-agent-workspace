# chapter-progress-bar —— 五段章节进度条（独立板块）

工作台默认生成 1080×1920、30 fps、无音轨的透明 MOV（PNG/RGBA），在竖屏顶部显示章节信息。每期单独制作一条，按本期实际起点铺在章节轨上，保持原始位置与缩放。

- B 版 `focus` 是默认版。左侧显示序号和当前章名，右侧是五段等宽短线。A 版 `line` 常显五个章名，下方各有一段细线。
- 进度按每章实际时长推进，切章时同步更新标题和进度，末帧五段全满。
- `render` 按输出扩展名选择格式。指定 `.mp4` 时渲染 1080×112 的不透明 H.264 窄条。旧配置省略 `layout` 时继续使用 `classic` 整格填充和 MP4。
- 时码只认最终成片字幕（SRT 或剪映草稿字幕轨），**不按总时长五等分**，**不沿用原素材时间**
- 语义提炼由 Agent 做，工具只做**工作流程 + 配置校验**（占位标题、超字数、编造原文都会被打回）

任务单：`TASK.md`；接单记录：`ACK.md`；交付与实测结果：`RESULT.md`。

---

## 1. 目录

```text
chapter-progress-bar\
├── chapter_bar.py            一条命令入口（子命令：check / align / render / preview / srt-from-draft / demo）
├── run.cmd                   Windows 包装（自动选带 Pillow 的解释器）
├── chapterbar\               源码
│   ├── style.py              style.json 加载与校验（色号/字体/字号/尺寸/间距）
│   ├── model.py              chapters.json 加载与结构校验（五段/标题/时码连续）
│   ├── outline.py            五段梗概语义质量校验（占位符、重复、原文起止句核对、覆盖度）
│   ├── subtitles.py          SRT 解析/生成 + 剪映草稿 draft_content.json 字幕轨抽取
│   ├── align.py              按原句对齐 + 歧义/删句候选报告 + 显式确认边界 + 连续化
│   ├── render.py             Pillow 逐帧渲染（五格、填充、两行标题、缺字检测）
│   ├── mp4.py                FFmpeg 管道编码 + ffprobe 自检
│   ├── cli.py                命令行
│   └── util.py / errors.py   工具函数 / 异常与退出码
├── examples\demo16s\         2/4/3/5/2=16 秒不等长演示（合成文案，非业务内容）
│   ├── chapters.json         只有锚点句，没有时码（演示 align）
│   ├── subs.srt / transcript.md   演示字幕与原文
│   ├── style.json            B 版，当前章名与五段短线
│   └── style.alt-red.json    A 版，常显五个章名与下方进度
├── tools\failcases.py        命令行级失败条件自检（8 项）
├── tests\                    单元和集成测试，含真实编码、解码和 ffprobe
└── outputs\                  渲染产物（.gitignore，不入库）
```

## 2. 快速开始

```powershell
$py = 'C:\Users\Administrator\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe'
cd F:\agent\chapter-progress-bar

# 一条命令跑完 16 秒演示：对齐 → 全片渲染 → 短动画 → 5 张预览图
& $py chapter_bar.py demo

# 或者用 run.cmd（等价）
.\run.cmd demo
```

默认演示输出透明 MOV。使用 `demo --opaque` 可生成 1080×112 的窄条 MP4。

| 产物 | 说明 |
|---|---|
| `outputs\demo16s\demo16s_1080x1920_30fps.mov` | 16.000s 全片，五段 2/4/3/5/2 秒 |
| `outputs\demo16s\demo16s_short_5.00-8.00s.mov` | 3 秒短动画，跨越第 2/3 段切换 |
| `outputs\demo16s\preview\t_*.png` | 开始 0s / 段中 1.2s、4s / 切换 6s / 末尾 16s |
| `outputs\demo16s\chapters.aligned.json` | 对齐后的时码（写的是一份新文件，示例目录保持原样） |

## 3. 标准工作流（真实成片）

```powershell
# ① 把最终成片字幕时码变成 SRT（二选一）
& $py chapter_bar.py srt-from-draft "<剪映草稿>\draft_content.json" --out outputs\real\final.srt
#   合并草稿切片：加 --max-duration 38.672
#   已有 SRT 时跳过这步

# ② 校验五段内容。首次制作时从 examples\demo16s\style.json 复制默认样式到 outputs\real\style.json
& $py chapter_bar.py check --chapters outputs\real\chapters.json --style outputs\real\style.json
#   会做：五段/字数/占位符/重复 + 原文起止句核对 + 覆盖度 + 排版预检（缺字、超两行）

# ③ 对齐（不写盘时只出报告；确认无误再落盘）
& $py chapter_bar.py align  --chapters outputs\real\chapters.json --out-plan outputs\real\chapters.aligned.json --report outputs\real\align-report.json
& $py chapter_bar.py align  --chapters outputs\real\chapters.json --write      # 或写回原文件

# ④ 渲染（全片）
& $py chapter_bar.py render --chapters outputs\real\chapters.aligned.json --style outputs\real\style.json `
    --out outputs\real\shengzhi01_章节条_B.mov --preview-at 0,8,18.117,38.672

# ⑤ 只改样式：复用同一份 chapters.aligned.json 重渲染，不需要重新对齐
& $py chapter_bar.py render --chapters outputs\real\chapters.aligned.json --style examples\demo16s\style.alt-red.json `
    --out outputs\real\shengzhi01_章节条_A.mov

# 短动画（某一段）：--range 5:8
```

**什么时候必须重新对齐**：成片时长变了（剪掉一段、补一段）→ 必须重跑 `align` 再渲染；
只改色号/字号/尺寸/间距 → 只重跑 `render`。`check --require-times` 会检查
「第 5 段结束 == chapters.source.duration」，时长对不上直接报错，不会悄悄渲染出错的条。

## 4. 两个配置文件的职责

### 4.1 `chapters.json`：内容 + 时码

```json
{
  "schema_version": 1,
  "title": "期次或任意说明",
  "source": {
    "transcript": "原文.md 或 .txt（相对路径按 chapters.json 所在目录解析）",
    "subtitle": "最终字幕.srt",
    "duration": 38.672,
    "note": "来源说明（打标文案路径、草稿路径等）"
  },
  "chapters": [
    {
      "index": 1,
      "title": "双联盟喜报",
      "anchor": { "start_sentence": "大家好我是东莞", "end_sentence": "刘艳香医生好消息" },
      "start": 0.0,
      "end": 6.25
    }
  ]
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `chapters[].title` | 是 | 五段标题，**≤8 字**，互不相同，不能是「第一段 / 标题1 / 待定」这类占位 |
| `chapters[].anchor.start_sentence` | 是 | 该段**第一句原文**，对齐时按它定位起始字幕卡 |
| `chapters[].anchor.end_sentence` | 是 | 该段**最后一句原文**，对齐时按它定位结束字幕卡 |
| `chapters[].start` / `end` | align 生成 | 秒，三位小数；五段必须首尾相接、第 1 段从 0 开始、第 5 段结束于成片时长 |
| `chapters[].resolved` | 否 | 歧义/删句人工确认：`{"start_cue": 12, "end_cue": 15}`（SRT 序号） |
| `chapters[].confirmed` | 否 | 配合显式 `start`/`end` 使用，表示「这组边界我人工钉死」 |
| `source.duration` | 建议 | 成片真实时长；用于校验末段结束 |

### 4.2 `style.json`：样式

| 字段 | 说明 |
|---|---|
| `layout` | `focus` 当前章名、`line` 五个标题、`classic` 传统色块 |
| `overlay_accent` | 透明版进度色，B 版默认暖杏色 `#FFD3AE`，A 版默认浅金色 `#FFE4A3` |
| `width` / `height` | 偶数宽度与顶部排版高度，默认 1080 / 112。透明版下方渐隐并补齐到 9∶16，PNG 预览只截取顶部 |
| `fps` | 帧率，默认 30 |
| `background` | 不透明窄条背景色（#RRGGBB） |
| `cell` | 未播段底色 |
| `progress` | 不透明窄条进度色 |
| `text` / `stroke` | 不透明窄条文字色 / 传统版描边色 |
| `font.path` | 字体文件路径（缺省会找系统中文字体；指向不存在的文件直接报错） |
| `font_size` | 基础字号，`focus` 按 4/3 倍显示，默认 30 对应 40 px |
| `padding` / `gap` | 条内边距 / 格间距 |
| `line_gap` | 两行标题的行距 |
| `stroke_width` | 描边宽度 |
| `corner_radius` | 圆角半径（0 = 直角） |
| `cell_border` / `cell_border_width` | 格子描边（可选） |
| `text_padding` | 格内文字左右留白（决定一行最多几个字） |
| `letter_spacing` | 字距（预留，0 为默认） |

未知字段一律报错（避免拼错 key 却静默取默认值）。字号/间距放不下时：
`check` 出力「排成 N 行，超过 2 行」并给出可用宽度；条高不够会报「超出条高」。

## 5. 命令与退出码

| 命令 | 作用 |
|---|---|
| `check` | 校验 chapters / style / 原文锚点 / 排版（可选 `--require-times`） |
| `align` | 按原句对齐最终字幕时码；`--write` 写回、`--out-plan` 另存、`--report` 出 JSON 报告、`--strict` 部分匹配也算待复核 |
| `render` | 渲染透明 MOV 或窄条 MP4，`--range START:END` 短动画、`--preview-at` 同时出 PNG、`--overwrite` 才允许覆盖 |
| `preview` | 指定时刻导出 PNG，`--opaque` 预览窄条 MP4 配色 |
| `srt-from-draft` | 从剪映 `draft_content.json` 抽基础字幕轨 → SRT（加密草稿会明确拒绝） |
| `demo` | 2/4/3/5/2=16 秒演示全流程 |

退出码：`0` 成功 / `2` 配置或输入不合法 / `3` 需人工复核（未写盘）/ `4` 渲染或编码失败 / `5` 缺依赖。

## 6. 运行依赖

- Python 3.10+ 与 **Pillow**；本机用 DSH 内置解释器（Python 3.12.14 / Pillow 12.3.0）。
  `run.cmd` 会优先用 DSH 解释器，也可 `set CHAPTERBAR_PYTHON=<python.exe>` 覆盖。
- FFmpeg / ffprobe（`PATH` 里能找到，或用 `CHAPTERBAR_FFMPEG` / `CHAPTERBAR_FFPROBE` 指定）。
- 中文字体：默认示例用 `C:/Windows/Fonts/msyhbd.ttc`。

## 7. 测试

```powershell
& $py -m unittest discover -s tests -v     # 配置、结构、对齐、渲染、透明通道与真实编码
& $py tools\failcases.py                   # 8 项命令行级失败条件自检
```

覆盖的失败条件：非法时间（断档 / 与成片时长不符 / 负值 / 零长段）、缺字体、标题超框、
非五段、占位标题、对齐歧义（未写盘，退出码 3）、目标文件已存在不覆盖、加密草稿拒绝读取。

## 8. 已知限制（照实说）

1. **剪映实机导入播放未验证**：本板块只验证到编码、解码、透明通道和画面合成。放进剪映上层轨道后的遮挡、缩放、播放效果属于实机验收，尚未做，见 `RESULT.md` 的待办。
2. 细线版遇到长标题时会尽量按词界换行。需要固定断行时可在章节中提供与标题内容一致的 `lines`。
3. **只支持恰好五段**（沿用 `video-subtitle-outline` 口径，不做 4/6 段变体）。
4. 剪映打开过的草稿可能被加密（文件头不是 `{`），`srt-from-draft` 会拒绝读取，请改用未被打开的源 overlay 草稿。
