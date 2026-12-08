# kinetic-sfx — 高级感文字动效音效库 v3.0（52 条 / 7 大类 + 剪映自动上轨）

本目录是专为 `kinetic-typography`、`hunyuan-icon-gen` 与 `chapter-progress-bar` 打造的**高级感通用文字动效音效库与剪映自动上轨工具**。

- **素材来源**：Win 11 原库声学精选 20 条 + 2026-12-08 Muse 收集 Mixkit 免版权无损 WAV 经声学复筛保留 32 条，共 **52 条 / 7 大类**，统一落盘于 `F:\agent\音效库\高级感文字动效精选库\`。
- **统一预处理**：全部切除前导静音、峰值校准至 `-13 ~ -17 dB`（与对标视频 `-11 ~ -12 dB` 人声自然融合）、加 `8ms` 淡入 + `35ms` 淡出。

## 7 大高定听觉分类（`catalog.json`）

| 分类 | 条数 | 默认音量 | 适配画面与动效 |
|---|---:|---:|---|
| `paper_reveal`（`01_纸感蒙版翻页`） | 6 | `0.85` | 线性蒙版擦除（`center_out` / `bottom_rise` / `left_wipe`） |
| `whoosh_soft`（`02_轻柔空气划过`） | 11 | `0.80` | 电影字距收拢 / 斜切滑入 / 侧边推入 |
| `low_thud`（`03_沉稳低频重击`） | 9 | `0.80` | 巨字缩放沉压 / 斜角重击 / 大数字落点 |
| `subtle_click`（`04_极轻机械点按`） | 10 | `0.78` | 光标逐字揭示 / 竖排下拉 / 要点切入 |
| `shimmer_accent`（`05_微光氛围点缀`） | 6 | `0.75` | 失焦拉焦入场 / `#FFF589` 重点亮词 / 柔和反吸 |
| `stroke_check`（`06_笔触线条与勾选确认`） | 5 | `0.82` | 轮廓划线 / 下划线展开 / 清单打钩 |
| `chapter_focus`（`07_章节切换与镜头聚焦`） | 5 | `0.78` | 顶部章节标签切换 / 蒙版聚光灯拉焦 / 3D 图标落位 |

## 一键自动上轨入口

```bat
kinetic-sfx\run.cmd "<输出目录>\kinetic_manifest.json" --plan-out "<输出目录>\sfx_plan.json" --draft "<明文draft_content.json>" --check-files
```
