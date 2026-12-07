# 无背景纯文字排版动效（Pure Kinetic Typography）

替代已下架的旧版带背景 `code_shots` 动画。本模块严格遵循「零背景 / 零卡片 / 零插画」硬规范，仅以字号层级、字重对比、克制配色（`#FFFFFF` + `#FFD700`）、细腻投影与平滑入场节奏直接透明叠加在医生口播画面上方。

## 硬视觉规范（Schema 层强校验）

1. **零背景 / 零卡片 / 零插画**：禁止任何 `background` / `card` / `box` / `icon` / `illustration` / `scrim` 字段，100% 透明叠层。
2. **版式安全区（1080×1920）**：默认上半屏视觉留白区（避开医生面部与底部字幕），底边严格 `≤ 1420px`。
3. **字体与色彩协同**：思源宋体 Bold 或开源现代无衬线（思源黑体 / HarmonyOS Sans SC）；主色 `#FFFFFF` + 深色投影（与 r5 字幕一致：`angle=135, distance=8, diffuse=0.05, alpha=0.55`），强调色 `#FFD700`，全屏最多 2 种字色。
4. **强制文案提纯**：拒绝原始 ASR 口语长句及句中逗号/句号，**单屏总有效字数硬上限 `≤ 16 字`**。
5. **首期 4 套克制纯文字版式**：
   - `headline_punch`：核心金句大字（主词亮黄大号 + 副词纯白小号）
   - `contrast_pair`：极简双层对比（主推亮黄大号 + 次要半透纯白）
   - `minimal_list`：2–3 条极简要点（逐行淡入上浮，无编号圆圈/框）
   - `stat_callout`：超大数字/剂量冲击（如 `0.4mg` / `1000μg` + 极简说明）

## 两条技术路线

- **路线 A（优先推荐）· 剪映原生多轨纯文字排版**：`jianying_tracks.py` 直接生成剪映原生 `materials.texts` + 多条 `text` 轨（`render_index >= 16000`），零渲染耗时、100% 原生透明无黑底风险、打开剪映可随时手动改字与微调位置。
- **路线 B（备选）· 透明通道 ProRes 4444 叠层视频**：`render_alpha_demo.mjs` 通过无头 Chrome CDP (`omitBackground: true`) + FFmpeg 输出 `yuva444p10le` 透明 `.mov`，需先在 Win 11 剪映完成「导入 → 预览 → 导出 MP4」透明通道实测。

## 测试与运行

```bash
python3 -m unittest discover -s kinetic-typography/tests -v
```
