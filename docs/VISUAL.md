# 单期视觉主题与时间轴检查

统一时间轴读取本期草稿和素材清单，将主口播、空镜、章节条、人名条、图标、文字动效、字幕和音频放到同一条微秒时间基准。`workbench_timeline.json` 随统一合成输出，记录主轨时长、轨道区间、可用的画面位置证据和待处理问题。

## 选择主题

`python scripts/presets.py list-themes` 列出主题版本。`clinical-blue@1.0.0` 使用浅底临床蓝和暖黄动效。`editorial-dark@1.0.0` 继承临床蓝并将章节、人名条和字幕换为深色暖调，文字动效使用金色。主题应用到包装预设选定的渲染器和版式，原方案可照常加载。

任务的 `packaging` 可引用项目默认配置和保存方案，再覆盖本期主题。下面示例保留临床蓝包装预设中的模块选择，为本期换用深色编辑主题和字幕字色。

```json
{
  "preset": "clinical-blue@1.0.0",
  "theme": "editorial-dark@1.0.0",
  "theme_overrides": {
    "tokens": {"text": "#FFF7EE"},
    "styles": {"chapter": {"font_size": 31}}
  }
}
```

`theme` 与 `theme_overrides` 可以写在项目默认配置、保存方案或本期 `packaging`，按该顺序覆盖同名设置。主题定义使用 `ID@major.minor.patch.json`，`extends` 固定到父主题版本。可用 `theme_dir` 指向项目的自定义主题目录，并从自定义主题继承内置版本。主题模块样式可通过 `$token` 引用共享色号，也可明确覆盖模块自己的色号。

保存方案记录所用主题和父主题文件的哈希。修改上游定义后，已保存方案会要求升级或使用冻结方案。冻结方案内含已解析样式以及章条和人名条基础样式的副本，可在主题源文件变化后继续复跑。执行时根据主题及基础样式内容生成任务内的章条、人名条样式文件，并把颜色分别传给文字动效和字幕处理。

## 阅读本期报告

独立检查已成片草稿可执行 `python scripts/timeline.py <draft_content.json>`。预检素材清单时可加 `--empty-shots`、`--chapter-bar`、`--namebar-manifest`、`--icon-placements`、`--kinetic-clips`、`--sfx-plan` 和可重复的 `--avoid-ranges`。`--theme` 接受任务中的已解析 `theme.json`。检查成片可另传 `--namebar-metadata`、`--icon-metadata`、`--kinetic-manifest`，将原清单的包围框、图标密度或音效触发点对应回现有轨道。

- `block` 会让检查退出码为 1，包含管理轨或输入清单时码无效、片段超过主轨、同一管理轨片段重叠，以及图标进入空镜、人名条、文字动效或声明避让。沿用图标既有的显式重叠选项。
- `review` 保留视频播放时应定位的事项，包括空镜、人名条和文字动效同屏，已知包围框进入字幕安全区，图标密度偏低或视觉元素入场过近，独立口播音轨断开，以及动效音效相对清单中的动画触发点偏离约两帧。

`tracks[].ranges` 同时提供整数微秒和界面显示用的秒，区间使用 `[start, end)`，两段首尾相接可共用切点。`rect` 顺序为左、上、右、下，像素原点位于画布左上角。它来自清单声明的范围或按图标变换估算的范围，`rect_basis` 记录依据。`issues[].range_ids` 指向涉及片段，`avoid_ranges` 可供图标规划回用。本检查读取结构和时码证据，像素遮挡和音画听感仍在 Win 11 剪映中验收。
