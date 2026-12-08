# hunyuan-icon-gen — 腾讯混元 3D 磨砂玻璃图标独立板块（形态 2 · 剪映独立轨）

本目录是独立的视频图标包装模块（与 `kinetic-typography/`、`kinetic-sfx/`、`chapter-progress-bar/` 同级）。

## 已拍板规范（2026-12-08）

1. **唯一锁定风格**：`frosted_3d`（3D 磨砂玻璃微光，纯白外壳 + `#FFF589` 奶油暖金内核，纯黑无反光底）。
2. **数据彻底隔离**：云端资产唯一存放在 CloudBase 云存储 `kinetic-icons/frosted_3d/`；Mac 与代码仓库零落盘；Win 11 仅在当期剪辑外部工作目录（如 `<本期输出>\icons_cache`）按需拉取与去背。
3. **合规触发（方案 A · 带口令 HTTP 触发器，零审核风险 & 零扣费）**：
   - 云函数 `generateImage`（环境 `chaoshenme-d3guyvwnmee286571`）开启 CloudBase HTTP 访问服务并强制校验 `X-Icon-Token`（服务端环境变量 `ICON_API_TOKEN`，恒定时间比对，缺错直接返回 401）；100% 走成长计划 10 万张赠送额度，不上架线上正式版小程序；
   - Win 11 仅在非仓库本机文件 `%USERPROFILE%\.dsh\hunyuan_icon.json`（或环境变量 `CLOUDBASE_ICON_URL` / `CLOUDBASE_ICON_TOKEN`）保存触发 URL 与口令，**无需登录腾讯云账号或存放腾讯云主密钥**；
   - 水印沿用模型默认右下角“AI生成”标识，不强行裁切。
4. **交付形态（形态 2）**：通过 `icon_track.py` 幂等铺入剪映独立视频/图片轨 **`图标叠加`**（`render_index=11500`，位于 `AI空镜` 之上、`纯文字排版` 之下，默认 `scale=0.28`），打开剪映可随时手动拖动大小与位置。

## 统一调用入口

```bat
REM 1. 识文规划（默认输出 stdout，零本地落盘）
hunyuan-icon-gen\run.cmd plan "<本期正文或SRT或beats.json>" - --max 4

REM 2. 方案 A 自动生图并去背至外部缓存（自动读取 %USERPROFILE%\.dsh\hunyuan_icon.json）
hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<本期工作目录>\icons_cache" --out-manifest "<本期工作目录>\icons_manifest.json"

REM 3. 单张纯黑底去背为 512x512 RGBA 透明 PNG
hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<输出>\icon_alpha.png" --bg black

REM 4. 形态 2 一键下载/去背并幂等铺入剪映独立「图标叠加」轨（加 --auto-generate 可直接从 prompt 生图）
hunyuan-icon-gen\run.cmd inject "<placements.json>" --cache-dir "<本期工作目录>\icons_cache" --draft "<明文draft_content.json>" --auto-generate
```
