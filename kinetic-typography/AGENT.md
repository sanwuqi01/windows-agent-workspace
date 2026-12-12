# kinetic-typography — Agent 统一调用契约（v3 多方向口播重点词透明排版）

本目录是广济医疗科普视频的**独立纯文字包装模块**（与 `chapter-progress-bar/`、`kuaizi-empty-shot/` 同级）。任意 Agent（DSH / ZCode / Codex / Antigravity）调用本模块都必须产出**完全一致的多方向、无背景、透明通道杂志级纯文字动效**。

## 不可绕过硬规约（由 `tokens.json` 与 `validate_beats.py` 锁死）

1. **严禁手写 CSS / HTML / 配色 / 坐标**：Agent 只能从口播文案中提炼 **4–6 字重点词**，填入声明式 `beats[]` JSON（选版式 + 填重点词 + 对齐起止秒数），直接调用 `run.cmd`。
2. **严禁所有镜头套同一套排版或动效**：相邻节拍必须轮换以下 **4 套不同空间方向 + 不同动效机理**的版式：
   - `cross_overlap`：巨字背景缩放压入 + 中心对开蒙版斜体横切 + 右下词内单字爆大
   - `staircase_stagger`：右侧竖排 + 左上微倾 `-3deg` 词内大小字混排 + 右下电影字距收拢
   - `vertical_edge_split`：左侧贴边超大竖排下拉蒙版 + 右侧打字机光标揭示 + 细体副标
   - `surround_scatter`：满幅低透明水印缓推 + 左上 `-4deg` 重击 + 右侧大数字配竖排 + 下方安全区对开收束
3. **100% 透明底 & 锁定 `#FFF589`**：零背景、零卡片、零底框、零插画；强调色锁定 `#FFF589` + 纯白 `#FFFFFF`；避开医生面部（`x:340..740, y:740..1220`）与底部字幕（底边严格 `≤ 1420px`）。

## 统一调用入口（Win 11 / Mac 通用 · Straight Alpha 透明 PNG `.mov`）

> **默认输出格式（Straight Alpha 规范标准）**：默认输出 **Straight Alpha 无损透明 QuickTime PNG `.mov`**（`-c:v png -pix_fmt rgba`，`alpha_mode: "straight"`）。加 `--per-beat` 时按拍分别输出 `beat-XX_<layout>.mov` 与 `kinetic_manifest.json`（推荐用于主流程集成）；不加 `--per-beat` 时输出单条合并透明视频 `kinetic_alpha_png.mov`（不生成 `kinetic_manifest.json`）。剪映导出编码器会在导出时对 RGB 做 Alpha 预乘，因此 Straight Alpha 输入能产出干净无暗边/无二次预乘失真的导出成片（以最终导出视频为准，忽略剪映预览窗的显示差异）。上剪映 `纯文字排版` 轨直接默认「正常」混合模式叠放，**无需手动改「滤色」**。

```bat
REM Win 11（先校验 JSON 再按拍渲染 Straight Alpha 透明 PNG .mov 与 kinetic_manifest.json）
kinetic-typography\run.cmd "<本期重点词计划.json>" "<输出目录>" --per-beat --preview
```

```bash
# Mac 本地预览（按拍输出 Straight Alpha 透明 PNG .mov 与关键帧）
python3 kinetic-typography/validate_beats.py kinetic-typography/examples/lidanzhu_v3_multidir.json
node kinetic-typography/render_kinetic.mjs kinetic-typography/examples/lidanzhu_v3_multidir.json "<输出目录>" --per-beat --preview
```

### 常用可选参数

- `--per-beat`：按节拍分别输出 `beat-XX_<layout>.mov` 并生成 `kinetic_manifest.json`（推荐用于主流程集成）。
- `--workers N`：`--per-beat` 模式下的并发渲染浏览器数（默认 `min(2, CPU 核数)`）。
- `--preview`：同步导出每拍代表性关键帧 `*_kf.png` 供人工/视觉抽检。
- `--prores-mov`：可选输出 ProRes 4444（`yuva444p10le`，Straight Alpha `.mov`），仅在特殊需求下显式指定，不作为默认格式。
- `--black-mp4`：可选输出轻量纯黑底 H.264 `.mp4`（`alpha_mode: "none"`、`blend_mode: "screen"`），需在剪映中配合「滤色」混合模式使用。

### 接入 Step ⑥ 统一合成入口

`--per-beat` 产物 `beat-XX_<layout>.mov` + `kinetic_manifest.json`（含 `codec: "png"`、`pixel_format: "rgba"`、`alpha_mode: "straight"`、`blend_mode: "normal"` 与 `sfx_events[]`）直接传给 Step ⑥ 默认统一编排入口：

```bat
python scripts\pipeline_compose.py ^
  --kinetic-clips "<输出目录>\kinetic_manifest.json" ^
  --kinetic-manifest "<输出目录>\kinetic_manifest.json" ...
```

`--kinetic-clips` 会直接解析 `kinetic_manifest.json` 并将各拍叠入剪映 `纯文字排版` 轨（静音、`render_index=12000`、口播轨之上、字幕轨之下）；如需同时联动注入 `sfx_events[]` 动效音效，须一并传入 `--kinetic-manifest`（配合音效库目录参数）。

## 单元测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s kinetic-typography/tests -v
```

## 剪映透明视频避坑铁律（实测沉淀，严禁回退）

1. **严禁对透明文字动效使用 `prores_ks` 4444 默认输出**：剪映 Windows 版对 `prores_ks` 的 10-bit `yuva444p10le` + 8-bit alpha 软解会触发降采样模糊与 Alpha 错解，把半透明水印拉成 100% 实心膨胀色块。默认保持 PNG RGBA `.mov`，仅在明确需要时手动传 `--prores-mov`。
2. **严禁向剪映输入 Premultiplied Alpha 视频（统一锁定 Straight Alpha）**：剪映导出编码器在导出阶段会将 RGB 按 Alpha 做一次预乘；若输入已是 Premultiplied Alpha，导出后会发生二次预乘（边缘发暗、半透明发脏）。因此本模块统一输出浏览器直出的原生 Straight RGBA（`alpha_mode: "straight"`），以导出成片效果为准，忽略剪映预览窗差异。
3. **透明底文字投影必须紧致克制**：禁止 `text-shadow` 使用 `18px` 大半径深黑晕边（易在透明边缘形成灰黑脏团），统一限制在 `0 2px 6px rgba(0, 0, 0, 0.45)` 以内；大字半透明水印保持 `text-shadow: none`。
