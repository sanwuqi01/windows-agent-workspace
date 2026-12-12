# 剪辑包装模板与方案

`scripts/presets.py` 管理第三阶段的包装组合。模板只包含样式、参数和七层开关；医生资料、字幕、素材、凭据、生成结果和期工作目录不写入仓库模板。内置版本是 `clinical-blue@1.0.0`（完整蓝色包装）和 `editorial-dark@1.0.0`（深色章节条、横向人名条，关闭图标、音效和空镜）。

## 解析顺序

`resolve(spec: dict, base: Path) -> dict` 按「内置或外置模板 → 项目默认 → 已保存方案 → 本期 overrides」合并。模块只有 `chapter`、`namebar`、`icons`、`kinetic`、`sfx`、`shots`、`compose`，每项都是 `{"enabled": bool, "params": {...}}`。返回还含模板 `id`、`version`、内容 SHA-256 和模板绝对路径。配置文件路径输出为绝对路径。未知字段或不存在的样式文件会报错。

项目默认例子，保存在**仓库外**的项目目录 `packaging-default.json`：

```json
{
  "schema_version": 1,
  "preset": "clinical-blue@1.0.0",
  "overrides": {
    "sfx": {"enabled": false},
    "kinetic": {"params": {"workers": 3}}
  }
}
```

本期请求例子，保存在本期工作目录 `packaging-request.json`：

```json
{
  "project_default": "../packaging-default.json",
  "overrides": {
    "sfx": {"enabled": true},
    "namebar": {"params": {"order": "title_first"}}
  }
}
```

`project_default`、`plan`、`preset_dir` 和覆盖项里的相对路径以 `base` 为准；CLI 默认以请求文件所在目录为准。项目默认和已保存方案内的相对路径以各自 JSON 所在目录为准。若项目默认引用另一个模板，本期显式选择的模板优先，而项目默认的包装覆盖仍生效。已保存方案绑定模板版本与内容哈希；版本内容变化会拒绝解析。

## 参数与现有入口

| 模块 | `params` | 对应入口 |
| --- | --- | --- |
| `chapter` | `style`（JSON 文件） | `chapter-progress-bar/chapter_bar.py ... --style` |
| `namebar` | `preset`、`style_file`（JSON 文件）、`order` | `namebar/cli.py ... --preset --style-file --order`；自定义样式须同时更新 `preset` 与 `style_file`，且两者 ID 相同 |
| `icons` | `min_gap`、`tail_guard`（秒） | `hunyuan-icon-gen/plan_icons.py compile --min-gap --tail-guard` |
| `kinetic` | `workers`、`prores_mov` | `kinetic-typography/run.cmd ... --workers [--prores-mov]`；默认保持透明 PNG `.mov` |
| `sfx` | 可选 `sfx_root`（外部目录） | `kinetic-sfx/attach_sfx.py ... --sfx-root`，并传给 `pipeline_compose.py` |
| `shots` | `mode: "kuaizi_only"` | `medical-motion/plan.cmd ... --kuaizi-only` |
| `compose` | `subtitle_style`、可选 `subtitle_font`、`pack` | `scripts/pipeline_compose.py --subtitle-style / --no-subtitle-style --subtitle-font --pack` |

模块开关由调度层决定是否运行该层，并决定是否向合成器传入该层输出。模板不会自动生成素材，也不会让 `compose` 推断不存在的路径。`compose.enabled` 为总合成开关。`sfx.enabled` 关闭时不传 `--kinetic-manifest`；若要把动效画面保留而关闭音效，仍可传 `--kinetic-clips`。本期所有实际输入路径由任务清单提供。

## 列出、检查、保存与冻结

```bat
python scripts\presets.py list
python scripts\presets.py check --spec "D:\本期\packaging-request.json"
python scripts\presets.py resolve --spec "D:\本期\packaging-request.json"
python scripts\presets.py save --spec "D:\本期\packaging-request.json" --out "D:\本期\packaging-plan.json"
python scripts\presets.py freeze --spec "D:\本期\packaging-request.json" --out "D:\本期\packaging-frozen.json"
```

`save` 写入合并后的完整包装方案，固定模板版本和哈希；后续请求可用 `{"plan":"packaging-plan.json"}`。`freeze` 另将章节条与人名条的样式文件复制到相邻的 `packaging-frozen.assets/`，记录每个文件的 SHA-256。后续请求用 `{"frozen":"packaging-frozen.json"}`；读取时核对方案及资源哈希。冻结方案与资源应留在原绝对路径，不覆盖旧版；它固定配置，不固定生产脚本、字体文件、业务素材或已渲染视频。输出文件及资源目录必须是新路径。

## 自定义模板目录

复制一份内置 `presets/<id>@<version>.json` 到仓库外目录，修改 `id`、`version`、`label` 和模块参数，文件名始终为 `<id>@<version>.json`。`chapter.style` 与 `namebar.style_file` 可以用相对于模板 JSON 的路径；样式文件可留在同一个外部目录。请求写入 `{"preset_dir":"D:/项目/包装模板", "preset":"my-style@1.0.0"}`。`list --preset-dir "D:\项目\包装模板"` 会逐个校验并列出外部模板。已发布的版本不要原地修改；更新时递增版本号。冻结方案适用于跨版本长期复现配置。

检查范围是模板结构、字段类型、参数范围、样式文件存在性，以及章节条基本样式字段和人名条样式 ID；最终字体可用性、排版和媒体结果仍由各模块现有 `check` / 渲染验证负责。
