# hunyuan-icon-gen — 腾讯混元 3D 磨砂玻璃图标独立板块（形态 2 · 剪映独立轨）

本目录是独立的视频图标包装模块（与 `kinetic-typography/`、`kinetic-sfx/`、`chapter-progress-bar/` 同级）。

## 已拍板规范（2026-12-08）

1. **唯一锁定风格**：`frosted_3d`（3D 磨砂玻璃微光，纯白外壳 + `#FFF589` 奶油暖金内核，纯黑无反光底）。
2. **数据彻底隔离**：云端资产唯一存放在 CloudBase 云存储 `kinetic-icons/frosted_3d/`；Mac 与代码仓库零落盘；Win 11 仅在当期剪辑外部工作目录（如 `<本期输出>\icons_cache`）按需拉取与去背。
3. **合规触发（零审核风险 & 零扣费）**：
   - 生图由小程序**「开发版 / 体验版」**（仅管理员可见，绝不上架线上正式版）或 CloudBase 控制台 `generateImage` 云函数触发，100% 走成长计划 10 万张赠送额度；
   - 水印沿用模型默认右下角“AI生成”标识，不强行裁切；
   - Win 11 DSH 仅负责按云函数返回的 `tempFileURL` / CDN 只读链接下载与去背，**无需在 Win 11 登录腾讯云账号或存放密钥**。
4. **交付形态（形态 2）**：通过 `icon_track.py` 幂等铺入剪映独立视频/图片轨 **`图标叠加`**（`render_index=11500`，位于 `AI空镜` 之上、`纯文字排版` 之下，默认 `scale=0.28`），打开剪映可随时手动拖动大小与位置。

## 统一调用入口

```bat
REM 1. 识文规划（默认输出 stdout，零本地落盘）
hunyuan-icon-gen\run.cmd plan "<本期正文或SRT或beats.json>" - --max 4

REM 2. 单张纯黑底去背为 512x512 RGBA 透明 PNG
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<输出>\icon_alpha.png" --bg black

REM 3. 形态 2 一键下载/去背并幂等铺入剪映独立「图标叠加」轨
hunyuan-icon-gen\run.cmd inject "<placements.json>" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文draft_content.json>"
```
