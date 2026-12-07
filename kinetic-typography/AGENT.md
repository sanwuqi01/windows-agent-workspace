# kinetic-typography — Agent 统一调用契约

本目录是广济医疗科普视频的**独立纯文字包装模块**（与 `chapter-progress-bar/`、`kuaizi-empty-shot/` 同级）。任意 Agent（DSH / ZCode / Codex / Antigravity）调用本模块都必须产出**完全一致的杂志级无背景纯文字排版动效**。

## 不可绕过硬规约（由 `tokens.json` 与 `schema.py` 锁死）

1. **严禁手写 CSS / HTML / 配色 / 坐标**：Agent 只负责提纯文案并填写声明式 JSON（选版式 + 短词 + 起止秒数），绝不自行发明样式。
2. **100% 透明底**：零背景、零卡片、零底框、零插画、零图标，直接透明叠在医生口播画面上方。
3. **锁定视觉令牌**：
   - 强调色：`#FFF589`（奶油暖金）
   - 主色：`#FFFFFF`（纯白）+ 细腻暗投影 + 低透明层级（`0.66` / `0.48` / `0.13`）
   - 字体反差：思源宋体 Heavy + 思源宋体 ExtraLight
   - 动效：线性蒙版关键帧揭示（`clip-path` + `easeOutExpo`，0.48s 慢而稳，严禁逐字弹跳）
   - 安全区：1080×1920 竖屏，底边严格 `≤ 1420px`（避开医生面部与底部字幕）
   - 字数卡口：单屏有效总字数严格 `≤ 16 字`，禁止口语长句标点。

## 调用方式

```bash
# 1. 运行 Schema 与剪映多轨注入单测
python3 -m unittest discover -s kinetic-typography/tests -v

# 2. 渲染透明通道 ProRes 4444 (.mov, yuva444p10le) 与预览 MP4
node kinetic-typography/render_editorial_v2.mjs <output_dir>
```

生成的 `*_alpha_prores4444.mov` 直接通过 `scripts/draft_compose.py` 叠加到剪映草稿上方视频轨（口播轨之上、字幕轨之下，静音）。
