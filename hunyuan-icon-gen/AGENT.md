# hunyuan-icon-gen — 腾讯混元图标识别与生成独立板块

本目录是独立的视频图标包装模块（与 `kinetic-typography/`、`kinetic-sfx/`、`chapter-progress-bar/` 同级）。负责从口播文稿/SRT/重点词计划中识别关键视觉概念，按 `#FFF589` + `#FFFFFF` 杂志高级感风格生成 `hy-image-v3.5-preview` 生图载荷，并将生图结果无损转为 512×512 RGBA 透明 PNG 图标供剪映/文字排版叠用。

## 重要额度与合规红线（依据 2026-12-07 Muse 调研）

1. **模型锁定 `hy-image-v3.5-preview`**：旧版 `HY-Image-3.0*` 已于 2026-12-01 下线，严禁调用。
2. **成长计划 10 万张赠送额度来源限制**：CloudBase 环境 `chaoshenme-d3guyvwnmee286571` 的赠送额度**仅认小程序端 / 小程序触发云函数 / CloudBase 控制台发起**；本机脚本严禁直调按量付费 TokenHub API。
3. **12 小时过期保护**：`cloudbase_function/index.js` 默认自动下载临时 URL 并转存云存储返回永久 `fileID`。

## 统一调用入口

```bat
REM 1. 从口播正文 / SRT / beats JSON 自动识别并生成图标规划（含 hy-image-v3.5-preview 标准请求）
hunyuan-icon-gen\run.cmd plan "<本期正文或SRT或beats.json>" "<输出>\icon_plan.json" --max 4

REM 2. 将云函数/控制台生成的纯黑底图标一键抠成 512x512 RGBA 透明 PNG
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<输出>\icon_01_alpha.png" --bg black
```
