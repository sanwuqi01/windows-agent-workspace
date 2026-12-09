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

## 统一调用入口（Win 11 / Mac 通用 · v6.1 预乘透明 PNG `.mov`）

> **v6.1 输出格式（2026-12-09 实机验收通过）**：默认输出**每拍独立预乘 Alpha 无损透明 QuickTime PNG `.mov`**（`-c:v png -pix_fmt rgba`，内部通过 `overlay` 纯黑 + `alphamerge` 精确烘焙 Premultiplied RGB `FG × A`）。上剪映 `纯文字排版` 轨直接默认「正常」混合模式即可在任意深色/浅色/彩色口播画面上通透锐利叠放，**无需手动改「滤色」**。（如需轻量纯黑底滤色 `.mp4`，可显式追加 `--black-mp4`。）

```bat
REM Win 11（先校验 JSON 再按拍渲染预乘透明 PNG .mov 与 kinetic_manifest.json）
kinetic-typography\run.cmd "<本期重点词计划.json>" "<输出目录>" --per-beat --preview
```

```bash
# Mac 本地预览（按拍输出预乘透明 .mov 与关键帧）
python3 kinetic-typography/validate_beats.py kinetic-typography/examples/lidanzhu_v3_multidir.json
node kinetic-typography/render_kinetic.mjs kinetic-typography/examples/lidanzhu_v3_multidir.json "<输出目录>" --per-beat --preview
```

产物 `beat-XX_<layout>.mov` + `kinetic_manifest.json`（含 `codec: "png"`、`pixel_format: "rgba"`、`alpha_mode: "premultiplied"`、`blend_mode: "normal"` 与 `sfx_events[]`）直接通过 `scripts/draft_compose.py` 叠入剪映 `纯文字排版` 轨（静音、`render_index=12000`、口播轨之上、字幕轨之下），直接开箱可用。

## 剪映透明视频避坑铁律（v6.1 实测沉淀，严禁回退）

1. **严禁对透明文字动效使用 `prores_ks` 4444 默认输出**：剪映 Windows 版对 `prores_ks` 的 10-bit `yuva444p10le` + 8-bit alpha 软解会触发降采样模糊与 Alpha 错解，把半透明水印拉成 100% 实心膨胀色块。
2. **剪映透明 `.mov` 合成器按 Premultiplied Alpha 混合（`Out = FG + (1 - A) * BG`）**：浏览器直出的 Straight RGBA 帧直接编码进 PNG `.mov` 时，叠纯黑背景看似正常，叠浅色/彩色背景会直接过曝发白；必须先将 RGB 预乘为 `FG × A` 再封装。
3. **严禁仅用 `-vf premultiply=inplace=1` 接 `-c:v png`**：FFmpeg 9+ 会识别 `alpha_mode=premultiplied` 标记并在 `png` 编码器里自动反预乘回 Straight Alpha。正确做法是用 `color=c=black` 叠加 `[bg][fg]overlay=shortest=1:format=rgb` 算出精确预乘 RGB，再与 `[a]alphaextract` 做 `alphamerge,format=rgba`。
4. **透明底文字投影必须紧致克制**：禁止 `text-shadow` 使用 `18px` 大半径深黑晕边（易在透明边缘形成灰黑脏团），统一限制在 `0 2px 6px rgba(0, 0, 0, 0.45)` 以内；大字半透明水印保持 `text-shadow: none`。
