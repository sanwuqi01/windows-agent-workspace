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

## 统一调用入口（Win 11 / Mac 通用 · v5 轻量纯黑底 MP4 滤色模式）

> **v5 输出格式（2026-12-08 拍板）**：默认输出**每拍独立纯黑底（`#000000`）H.264 `.mp4`**（`yuv420p`、单拍仅 **0.3–0.8 MB**，比 ProRes `.mov` 小 60–100 倍，彻底规避剪映 Windows 版对 FFmpeg `prores_ks` 半透明 Alpha 解码拉成实心色块的 Bug）。上剪映 `纯文字排版` 轨后，**选中轨道全选 → 混合模式选「滤色 (Screen)」**即可光学级通透叠放，并可逐拍自由拖动位置、大小与不透明度。（如需旧版 ProRes 4444 `.mov`，显式追加 `--alpha-mov`。）

```bat
REM Win 11（先校验 JSON 再按拍渲染轻量纯黑底 H.264 .mp4 与 kinetic_manifest.json）
kinetic-typography\run.cmd "<本期重点词计划.json>" "<输出目录>" --per-beat --preview
```

```bash
# Mac 本地预览（按拍输出 .mp4 与关键帧）
python3 kinetic-typography/validate_beats.py kinetic-typography/examples/lidanzhu_v3_multidir.json
node kinetic-typography/render_kinetic.mjs kinetic-typography/examples/lidanzhu_v3_multidir.json "<输出目录>" --per-beat --preview
```

产物 `beat-XX_<layout>.mp4` + `kinetic_manifest.json`（含 `blend_mode: "screen"` 与 `sfx_events[]`）直接通过 `scripts/draft_compose.py` 叠入剪映 `纯文字排版` 轨（静音、`render_index=12000`、口播轨之上、字幕轨之下），在剪映内整轨设为「滤色」即可。
