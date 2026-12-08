# 广济医生人名条

在根目录用 `namebar\run.cmd`，在 Mac 用 `python3 namebar/cli.py`。依赖 Python 3.10+、Pillow 和已安装的思源黑体 Heavy、Regular，Pillow 13.0.0 已用于回归。只读品牌图源为 `assets/logo.png`。

## 检查、渲染和预览

从已核对的医生登记资料填写 `name`、`org`、`title`。程序先拒绝控制字符和换行等分隔符，再去除首尾半角和全角空格。姓名须为 2–4 个有效字符，机构、职务各 1–12 字。缺字段、未登记、待补充、未知、待确认、待定、TBD、N/A、示例、测试医生等占位词都会被拦截。排版默认为 `org_first`，`title_first` 将职务放在机构之前。以下是字段格式，运行时请换成已核对的信息，并在期工作目录保存 UTF-8 JSON。

```json
{
  "name": "李明",
  "org": "广济医疗",
  "title": "副主任医师",
  "preset": "vertical_upright_name_left",
  "order": "org_first"
}
```

```bat
namebar\run.cmd list-styles
namebar\run.cmd check --spec "D:\本期\namebar_spec.json"
namebar\run.cmd render --spec "D:\本期\namebar_spec.json" --out "D:\本期\namebar.png"
namebar\run.cmd preview --spec "D:\本期\namebar_spec.json" --bg "D:\本期\口播截图.jpg" --out "D:\本期\人名条预览.jpg"
```

用 `--name`、`--org`、`--title` 和可选的 `--preset`、`--order` 时，省略 `--spec`。如需使用指定字体，可传 `--font-heavy` 或 `--font-regular`。Windows 先查用户和 Administrator 的本地字体目录，再查 `C:\Windows\Fonts`。macOS 依次查 `~/Library/Fonts` 和 `/Library/Fonts`。字体文件或所需字形缺失会报错。先运行 `check` 可读取实际字号和字体路径。

渲染默认使用 1080×1920 RGBA PNG，`--2x` 输出 2160×3840。需要单独交付卡片时可用 `--crop` 裁至非零 alpha 边界。`inject` 只接受这两种全画布尺寸的 8-bit 静态 RGBA PNG，支持 Adam7。预览用居中裁切适配背景图，支持 JPG 或 PNG，也可加 `--2x`。所有输出放在外部期工作目录，项目排除的运行时顶层目录也可用。输入（含内置 logo）、输出及其祖先禁止使用符号链接和 Windows 重解析点。

## 风格与安全区

| 风格 | 版式 |
|---|---|
| `vertical_upright_name_left`（默认） | 竖排直立、白底蓝字、姓名在左 |
| `vertical_upright_name_right` | 竖排直立、白底蓝字、姓名在右 |
| `horizontal_blue` | 横条、实色蓝底白字 |
| `horizontal_white` | 横条、白底蓝字 |
| `horizontal_duotone` | 横条、左蓝块、金色细分隔线、右墨块 |

以上均以 1080×1920 为坐标基准。字幕禁区从 y=1560 开始，人脸保护区为 x=340–740、y=740–1220。竖卡位于 (68, 450)，宽 260、高 838，机构职务文本框距底边至少 32 px。横卡位于 (66, 1222)，宽 766、高 212。姓名使用 Heavy，竖排四字姓名使用 84 px。机构职务使用 Regular，默认 34 px，逐级以 2 px 缩小至 24 px，仍放不下则报错。

可复制 `styles/` 下任一 JSON 修改并赋予新 `id`。将 JSON 加入该目录即可被 `list-styles` 和 `--preset` 发现。也可把 JSON 留在外部目录，通过 `--style-file` 选中该定义。部署到 Win 11 的内置样式由部署脚本逐个登记文件名。

风格需包含 `schema_version=1`、`id`、`label`、`layout`（`vertical` 或 `horizontal`）、`card`、`logo`、`name`、`details`、`accent`。所有 `box` 为 `[x, y, width, height]`，颜色可用 `tokens.json` 的色名或 `#RRGGBB`。

- `card` 使用 `box`、`radius`、`fill`、`border_width`，描边大于零时需给出 `border`。
- `logo` 使用 `center: [x, y]` 和 `diameter`。始终使用内置品牌素材和白、蓝两圈。
- `name`、`details` 使用 `box`、`size`、`min_size`、`color`。文字颜色须与所在区域的卡片背景色不同。竖排两者都需给出 `tracking`，姓名还需 `four_char_size`。
- `accent` 使用 `box` 与 `color`。横条可加 `split`，用 `width`、`fill`、`rule_width`、`rule_color` 定义左块及分隔线。

## 注入剪映与图标避让

完全退出剪映，按工作区要求备份 `root_meta_info.json`。草稿首字节必须为 `{`。默认原子替换原 `draft_content.json`，也可用 `--out` 写出另一份草稿。跨目录时会将原有视频、音频的相对素材路径转换为绝对路径。草稿输出和避让清单均须使用 `.json`，且各自使用独立路径，避开原草稿引用的素材、PNG 和注入清单。同时导出时，程序校验两份暂存文件后先发布草稿，再发布避让清单。若避让清单发布失败，程序回滚草稿。

生产第 ⑤ 步可并行生成素材。第 ⑥ 步严格按底到顶串行回填，依次执行 `draft_compose.py overlay --render-index 10000`（AI 空镜）→ `chapter-progress-bar` 章节条成品（`overlay --render-index 11000 --track-name 章节进度条`）→ `namebar inject`（11200）→ `hunyuan-icon-gen inject`（11500）→ `kinetic-typography` 视频成品（`overlay --render-index 12000 --track-name 纯文字排版`）。每次从最新草稿副本继续回填，最后执行 `verify-draft`。

```bat
namebar\run.cmd inject --draft "D:\本期\剪映草稿\draft_content.json" --png "D:\本期\namebar.png" --start-s 0.5 --duration-s 5 --export-avoid-ranges "D:\本期\namebar_avoid.json"
python scripts\draft_compose.py verify-draft "D:\本期\剪映草稿\draft_content.json"
hunyuan-icon-gen\run.cmd compile "D:\本期\icon_brief.json" "D:\本期\icon_placements.json" --avoid-ranges "D:\本期\namebar_avoid.json"
```

多期合并草稿用 `inject --draft ... --manifest ...`。相对 PNG 路径以清单目录为准。每期使用合并后主时间线上的起点，片段不能重叠或越过主轨。每段 2–10 秒，秒数须能精确转换为整数微秒，时间轴落点上限为 86400 秒。

```json
{
  "schema_version": 1,
  "items": [
    {"png": "ep01_namebar.png", "start_s": 0.5, "duration_s": 5.0},
    {"png": "ep02_namebar.png", "start_s": 66.5, "duration_s": 5.0}
  ]
}
```

「医生人名条」为独立照片轨。重跑以本次清单替换 `namebar_managed: true` 的轨道，手工同名轨和保留轨引用的素材继续保留。既有悬空附加引用原样保留，回执中的 `preexisting_dangling_extra_refs` 记录不同悬空 ID 的数量。用 `{"schema_version":1,"items":[]}` 清空受管轨。避让文件用 `{"ranges":[{"start_s":0.5,"end_s":5.5,"label":"namebar"}]}`，可直接交给图标编译。如已有 AI 空镜或重拍避让，将对应时段合并进同一个 `ranges` 数组再编译。图标按单期时间线编译时，使用该期的相对秒数。

`verify-draft` 核验结构、素材绑定和主时间线。发布前在剪映实机播放，确认人名条的落点与读字效果。
