# kinetic-sfx — 高级感文字动效音效库与自动上轨模块

本目录是专为 `kinetic-typography` 打造的**高级感通用文字动效音效库与剪映自动上轨工具**。基于 Win 11 `F:\agent\音效库`（含 `翻书翻页_截图收藏_20261207`）并结合小红书高级感对标视频听觉风格，剔除全部综艺/卡通/气泡/微信提示音，仅保留 5 大克制高定分类（共 17 条本地零缺失音效），实现渲染完文字动效后**免手动贴音效、一键自动上轨**。

## 5 大高定听觉分类（`catalog.json`）

| 分类 | 听感调性 | 默认音量 | 对应文字动效 |
|---|---|---|---|
| `paper_reveal` | 杂志薄纸/精装书轻柔翻页 | `0.34` | `mask_center_out` / `mask_bottom_rise` / `mask_left_wipe` |
| `whoosh_soft` | 轻柔空气划过/线条滑声 | `0.28` | `tracking_collapse` / `diagonal_skew_glide` / `mask_right_wipe` |
| `low_thud` | 沉稳厚书合上/低频闷击 | `0.32` | `scale_stamp_slow` / 巨字定格 |
| `subtle_click` | 极轻机械按键/PPT切换微点 | `0.26` | `typewriter_cursor` / `mask_top_drop` |
| `shimmer_accent` | 细腻光感/微闪点缀 | `0.22` | `blur_focus_in` / `#FFF589` 重点高光 |

## 一键自动上轨入口

```bat
kinetic-sfx\run.cmd "<输出目录>\kinetic_manifest.json" --plan-out "<输出目录>\sfx_plan.json" --draft "<明文draft_content.json>" --check-files
```

- 自动防重（同类轮换）、防吵杂（相邻间隔 `>= 0.55s`、单拍上限 `<= 3` 个音效）、防轨内重叠、加密稿拦截、幂等替换 `纯文字动效音效` 音轨。
