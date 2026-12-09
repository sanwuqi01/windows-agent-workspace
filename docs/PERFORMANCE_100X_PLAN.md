# `windows-agent-workspace` 100× 提速可行性评估与 Codex 执行方案

> **适用读者**：Codex / 架构评审模型 / 生产维护工程师  
> **基准提交**：`4791803` (`main`)  
> **核心约束**：**功能 100% 不变、画面/草稿/校验语义 100% 等价、严格遵守 `AGENTS.md` 五条红线**

---

## 1. 结论先行：能不能提速 100 倍？

| 范围 | 能否达到 100× | 实际可达倍率 | 原因与物理边界 |
|---|---|---|---|
| **纯本地计算 / 渲染 / 合成 / 看板模块** | **部分模块可达 20×–1000×** | 综合 **10×–50×**（单模块最高 **100×+**） | 原实现存在大量串行循环、重复全盘读盘/JSON 解析、无静帧去重、CPU 软渲染、单进程单 Worker |
| **外部云端 AI 生成（筷子 AI 空镜 + 混元 v3.5 生图）** | **不可达 100×**（受云端推理延迟物理限制） | 冷缓存 **6×–10×**；热缓存 **500×+** | 单图混元推理需 10–20s、筷子视频云端渲染需分钟级；本地只能通过并发、去掉中转跳数、跨期缓存压缩到“约等于 1 次最长请求耗时” |
| **单期端到端总耗时（不含人工听审）** | 视 AI 命中率而定 | 本地链路 **10×–30×**；整期（含冷 AI）**4×–8×** | 当本地渲染与合成从 3–6 分钟压到 10–20 秒后，瓶颈完全转移到外部云端 AI 队列 |

### 关键模块现状 vs 目标耗时一览

| 优先级 | 模块 | 当前瓶颈与耗时 | Wave 1（零风险即刻落地） | Wave 2/3（GPU / 架构跃迁） | 极限倍率 |
|---|---|---|---|---|---|
| **P0** | `kinetic-typography/render_kinetic.mjs` | 无 GPU、无静帧去重、串行逐 Beat、三重 PNG 编解码；**75–180s / 期** | 静帧复用 + 多 Beat 并发 + `-compression_level 1` → **12–25s**（6×–12×） | 原生 Skia/Pillow 渲染或 Route A 剪映原生轨 → **0.1–2s** | **50×–1000×** |
| **P0** | `scripts/batch_intake.py` | 串行 CPU `libx264` + 同文件 **3–4 次**全盘读 SHA-256；**2.5–8 min / 批** | 边拷贝边流式哈希 + 复用 `row["sha256"]` + 并发 `ffprobe`/转码 + 可选 `h264_nvenc` → **25–60s** | Win11 RTX 50 (`sm_120`) `h264_nvenc` 全开 → **15–30s** | **8×–16×** |
| **P0** | `hunyuan-icon-gen/` | 串行生成/下载/FFmpeg 去背 + 3–5× 重复 PNG 解压校验 + 服务端 3 跳中转；**100–250s / 期（冷）** | `ThreadPoolExecutor` 并发（保序写草稿）+ 缓存 `find_ffmpeg` + 消除重复 PNG 解压 → **20–30s** | `cloudbase_function` 直返 `image.url` + 异步 COS 备份 → **15–22s** | **6×–12×（冷）/ 500×+（热）** |
| **P0** | `scripts/draft_compose.py` | Step 6 串行 3× `overlay` 触发 3× 整目录 `copytree` + 13+ 次 `draft_content.json` 读写 + 串行 `pack-draft`；**10–40s / 期** | 新增 `compose` 内存一次合轨 + 过滤 `tasklist /FI` + 去重 `verify_draft` + `pack-draft` 并发拷贝 → **2–6s** | 单进程统一编排 Step 6 全部轨道（含 namebar/icon/sfx）→ **1–3s** | **5×–15×** |
| **P1** | `chapter-progress-bar/` | 3 分钟视频 5400 帧仅 ~1040 唯一帧，却每帧全量重绘 + 冗余 `.convert("RGB")` + 双重初始化 + `x264 medium`；**8–18s / 期** | `(px_0..px_4)` 原始字节缓存 + 去掉冗余 `.convert("RGB")` + 单次初始化 + `-preset veryfast` → **1–2.5s** | FFmpeg VFR `concat` 静帧段或 `h264_nvenc` → **0.3–0.6s** | **10×–40×** |
| **P1** | `cut-workbench-dashboard/index.js` | 每次请求同步阻塞重读全历史所有期 `draft_content.json` + `JSON.parse` + `SHA-256`；**1–5s+ / 次** | 跨请求 `mtimeMs + size` 内存缓存 → **< 30ms** | 异步 `fs.promises` 并发扫描 → **< 15ms** | **50×–150×** |
| **P1** | `talking-head-auot-cut/工作台环境.cmd` | `KBCG_ALIGNER_DEVICE=cpu`（torch `cu126` 缺 `sm_120` kernel）；**~12s / 88s 条** | 文档化升级方案 | Win11 升级 `asr-win` PyTorch 至 `cu128+` 启用 GPU 对齐 → **1–2s / 条** | **6×–10×** |
| **P2** | `namebar/` | 默认 PNG 压缩 + 线性试错重加载字体 + 写后全图解码；**0.15–1.2s** | `compress_level=1` + 字体缓存 → **0.08–0.3s** | — | **2×–4×** |
| **P2** | `medical-motion/`（已停用 legacy） | `--workers 1` + 串行 Shot + 每 Shot 重启浏览器 QA + 重复拷贝字体；**2–5 min** | 放开 `--workers` + 硬链字体（仅在启用 legacy 时生效） | 复用浏览器 QA + 预栅格化噪点图 | **5×–15×** |
| **跳过** | `asr_audit.py`、`verify_cut_semantics.py`、`kinetic-sfx/attach_sfx.py` | 50–250ms | 无需单独优化（仅在 Wave 2 可选并入统一草稿合轨） | — | — |

---

## 2. 不可违背的红线与等价性契约（Zero-Regression Contract）

所有优化 **必须** 满足以下硬性不变量，违反任意一条直接否决：

1. **红线 #1（原素材只读 & 禁硬链）**：`batch_intake.py` 绝不修改/覆盖源目录；工作副本保持独立拷贝，禁止硬链接；仍须对目标文件做落盘后回读 SHA-256 校验（允许在拷贝源文件的流中同步计算源哈希，但**不能省去目标落盘后的校验**）。
2. **红线 #2（禁误调 MCP / 强杀浏览器）**：不改动筷子 CDP 单页约定，不引入 `taskkill msedge` 或 MCP 调用。
3. **红线 #3（写草稿前必检）**：任何写入剪映草稿的入口必须校验 `JianyingPro.exe` 已退出（允许使用 `tasklist /FI "IMAGENAME eq JianyingPro.exe"` 加速，但不可跳过检测）且 `draft_content.json` 首字节为 `{`。
4. **红线 #4（不伪造验收）**：不改变 `交付清单.json` 状态机与 `verify_cut_semantics.py` 证据哈希校验逻辑。
5. **红线 #5（一次一个写入者）**：并发仅限于**无共享写入冲突的只读/独立输出文件/网络请求**；所有对 `draft_content.json`、`交付清单.json` 的写入保持**单写入者 + 原子替换 + 确定性排序**（轨道、素材、片段顺序与优化前 100% 一致）。
6. **剪映兼容性**：`draft_content.json` 与 `draft_info.json` 字节一致；26/17 个可编辑字段、`render_index`（10000 → 11000 → 11200 → 11500 → 12000）、`pack-draft` 相对路径与绝对路径转换逻辑 100% 不变。

---

## 3. 分波次详细实施规格（Codex 可直接按任务单执行）

### Wave 1：零风险、像素/字节等价的本地提速（立即实施 & 单元测试验证）

#### Task W1-1：`chapter-progress-bar` 帧状态缓存 + 编码优化（预期 **8×–15×**）
- **目标文件**：
  - `chapter-progress-bar/chapterbar/render.py`
  - `chapter-progress-bar/chapterbar/mp4.py`
  - `chapter-progress-bar/chapterbar/cli.py`
- **改动点**：
  1. 在 `BarRenderer` 中抽离 `_fill_widths(time_us) -> tuple[int, ...]`，并在 `render_rgb_bytes(time_us) -> bytes` 中对连续或重复的 `widths` 元组做 LRU/单槽缓存（3 分钟视频 5400 帧中约 80% 相邻帧像素完全一致，直接复用已编码的 `rgb24` bytes，零 Pillow 分配与合成）。
  2. `mp4.py:encode()` 优先调用 `renderer.render_rgb_bytes(time_us)`（保留对返回 `PIL.Image` 的兼容，仅在 `frame.mode != "RGB"` 时调用 `.convert("RGB")`）。
  3. `mp4.py:encode()` 将默认 `x264` 预设从 `-preset medium` 改为 `-preset veryfast`（并支持通过环境变量 `CHAPTERBAR_X264_PRESET` 或参数覆盖；视觉与 CRF 18 等价，体积差异 <5%，编码提速 2.5×–3×）。
  4. `cli.py:cmd_render()` 与 `_render_once()` 复用同一个 `BarRenderer` 实例，消除双重字体字形检查与图层预渲染。
- **验收标准**：`cd chapter-progress-bar && python3 -m unittest discover -s tests` 全部通过（含新增缓存一致性测试：缓存输出与非缓存逐帧 `tobytes()` 100% 字节相等）。

#### Task W1-2：`cut-workbench-dashboard` 跨请求 `mtimeMs+size` 缓存（预期 **50×–150×**）
- **目标文件**：`cut-workbench-dashboard/index.js`、`cut-workbench-dashboard/dashboard.test.js`
- **改动点**：
  1. 将 `draftDigest()` 的缓存提升为模块级 `Map<string, { mtimeMs: number, size: number, value: object }>`（带上限如 2000 条防止无限增长）。
  2. 每次请求先对目标 `draft_content.json` 执行 `fs.statSync(file)`，若 `mtimeMs` 与 `size` 均未变化则直接命中缓存，跳过 `readFileSync` + `JSON.parse` + `SHA-256`。
  3. 任意文件内容或修改时间变化时自动重读并更新缓存，100% 保持 SHA-256 准确性。
- **验收标准**：`node --test cut-workbench-dashboard/dashboard.test.js` 全部通过（含新增缓存命中与文件变更失效测试）。

#### Task W1-3：`scripts/batch_intake.py` 流式哈希 + 去重重读 + 可选并发/硬件编码（预期 **3×–10×**）
- **目标文件**：`scripts/batch_intake.py`、`scripts/tests/test_batch_intake.py`
- **改动点**：
  1. `copy_verified(source, target)`：改为单次读取 `source`，在 1MB 分块拷贝循环中**同步 `hashlib.sha256().update(chunk)`** 计算源哈希，拷贝完成后再读取 `target` 计算目标哈希校验一致。源盘读取次数从 2 次降为 1 次（保留目标落盘回读验证，100% 满足红线 #1）。
  2. `transcode(path, ..., known_sha256=None)`：接收 `intake()` 已算好的 `row["sha256"]`，跳过重复 `digest(path)`（消除第 4 次整文件读取）。
  3. `intake()`：通过 `--workers`（默认 `1`）并行探测尺寸和转码。默认用 `libx264` 自带预设，可显式指定 `--preset`；`h264_nvenc` 使用 `-rc vbr -cq 21 -b:v 0`，显式传入 `veryfast` 时映射为 `p3`。`auto` 先试 NVENC，失败回退到 `libx264`。每次新转码成功后记录实际编码器，SHA-256 回执保留原有字段。
- **验收标准**：`cd scripts && python3 -m unittest tests/test_batch_intake.py` 全部通过（含流式哈希等价性测试）。

#### Task W1-4：`hunyuan-icon-gen` 并发生成/下载/去背 + 消除重复 PNG 校验（预期 **6×–10×**）
- **目标文件**：`hunyuan-icon-gen/icon_track.py`、`hunyuan-icon-gen/remove_bg.py`、`hunyuan-icon-gen/cli.py`、`hunyuan-icon-gen/tests/test_hunyuan_icon.py`
- **改动点**：
  1. `remove_bg.py`：使用 `functools.lru_cache` 缓存 `find_ffmpeg()`。
  2. `icon_track.py`：回填草稿与独立生图公用图标并发处理。首个失败出现后取消未开始任务，并等待已开始任务收尾。CloudBase HTTP 429 或 5xx 最多重试两次，间隔为 0.5 秒和 1.5 秒。
  3. 严格按原始 `assets` 索引顺序收集结果并串行写入 `draft_content.json` 与 `shared_cache`，确保草稿轨道/素材顺序 100% 确定性（红线 #5）。
  4. 消除刚由 `key_icon_to_transparent_png()` 校验过的 PNG 在 `_materialize_alpha_icon()` / `generate_icons_via_http()` 中的重复全量 `zlib.decompress` 校验（单次校验即可，缓存命中路径仍保留校验）。
- **验收标准**：`cd hunyuan-icon-gen && python3 -m unittest discover -s tests` 全部通过（含并发保序与异常传播测试）。

#### Task W1-5：`scripts/draft_compose.py` 内存一次合轨 + 去重校验 + 并发 `pack-draft`（预期 **4×–8×**）
- **目标文件**：`scripts/draft_compose.py`、`scripts/tests/test_draft_compose.py`
- **改动点**：
  1. `assert_jianying_closed()`：Windows 下改用 `tasklist /FI "IMAGENAME eq JianyingPro.exe" /FO CSV /NH` 替代全量进程枚举（同时保留原有测试 mock 兼容性）。
  2. 重构内部校验函数 `_verify_draft_data(draft, raw_bytes, base_dir)`：让 `overlay()`、`_write_verified_draft()`、`pack_draft()` 共享已读入的内存 `dict` 与 `raw_bytes`，避免单次命令内 3–4 次重复 `read_bytes + json.loads + is_file`；并在 `verify_draft()` 中按 `kind` 预建 ID 集合 + 缓存已检查文件路径的 `is_file()` 结果。
  3. `pack_draft()`：先串行确定素材文件名，再按 `--copy-workers` 并行复制（默认 4，机械硬盘可设为 1）。内存校验暂存草稿，落盘后执行一次完整 `verify_draft`。
  4. `compose` 按 `render_index` 从底到顶合并本次连续回填的轨道，支持多次传入 `--layer clips.json:render_index[:track_name]`。若后续还要回填 `namebar`（11200）或 `hunyuan-icon-gen`（11500），切勿提前混入纯文字排版（12000）。完整多轨合轨使用 `scripts/pipeline_compose.py`。
- **验收标准**：`cd scripts && python3 -m unittest tests/test_draft_compose.py` 全部通过（含 `compose` 多层合轨与串行 `overlay` 结果等价性测试）。

#### Task W1-6：`kinetic-typography/render_kinetic.mjs` 静帧去重 + 快速无损 PNG + 多 Beat 并发（预期 **6×–15×**）
- **目标文件**：`kinetic-typography/render_kinetic.mjs`
- **改动点**：
  1. **静态保持帧去重**：在注入的页面脚本中暴露 `window.__getFrameStateKey(t)`（精确反映当前帧的所有动画相位/缓动值，当处于完全静止的 hold 区间且无连续动画时返回同一 key）。`renderClip` 检测到 `stateKey === prevStateKey` 时跳过 `Page.captureScreenshot`，直接复用上一帧 `Buffer`（或硬链/复用帧文件），减少 **50%–75%** 的 Chromium 截屏与 PNG 编码开销，画面 **100% 像素零差异**。
  2. **快速无损 PNG 编码**：CDP 截屏启用 `optimizeForSpeed: true`，QuickTime PNG MOV 使用 `-compression_level 1`。
  3. **多 Beat 并发**：`--per-beat` 默认 `Math.min(2, os.cpus().length)` 个 worker，可用 `--workers N` 覆盖。启动前检查输出路径唯一，每个浏览器从独立 profile 的 `DevToolsActivePort` 读取系统分配端口。失败时取消整批并等待全部 worker 清理浏览器和临时文件，成功后按原始 Beat 顺序写入 `kinetic_manifest.json`。
- **验收标准**：`cd kinetic-typography && python3 -m unittest discover -s tests` 全部通过，`node --check render_kinetic.mjs` 通过。Win11 实机对照启用快速截屏前后的 PNG 解码像素，以及 `--workers 1` 与默认并发的帧像素，要求差值为 0。

#### Task W1-7：`namebar/namebar.py` 快速无损 PNG + 字体缓存（预期 **2×–4×**）
- **目标文件**：`namebar/namebar.py`
- **改动点**：
  1. `write_render()` 中 `image.save(..., compress_level=1)`（无损提速 2×–3×）。
  2. `_fit_text()` 缓存 `(font_path, size) -> ImageFont.FreeTypeFont`，避免线性试错重复从磁盘加载字体。
- **验收标准**：`cd namebar && python3 -m unittest discover -s tests` 全部通过（32/32）。

---

### Wave 2：Win11 GPU 硬件加速 & 云端链路去中转（需在 Win11 生产机实测）

1. **`talking-head-auot-cut/工作台环境.cmd`（6×–10× 对齐提速）**：
   - 将 `asr-win` 虚拟环境的 PyTorch 升级至支持 Blackwell `sm_120` 的 `cu128+` 版本，移除 `set "KBCG_ALIGNER_DEVICE=cpu"`，实测对齐从 ~12s/条降至 ~1–2s/条。
2. **`hunyuan-icon-gen/cloudbase_function/index.js`（减少 2 次云端网络跳数）**：
   - `handleGenerate()` 生成后优先直接返回 `image.url` 给客户端下载，COS 归档上传改为异步/可选（或与客户端并行），单图减少 1–3s 中转延迟。
3. **`scripts/batch_intake.py` & `chapter-progress-bar` 启用 `h264_nvenc`**：
   - 在 Win11 RTX 50 显卡上探测 `ffmpeg -encoders` 是否包含 `h264_nvenc`，支持 `--video-encoder auto` 自动优先 NVENC、失败自动回退 `libx264`。
4. **Win11 本机 `kuaizi-empty-shot/generate.mjs`（需在 Win11 检视源码）**：
   - 确认 `generate.mjs batch` 是否“先全量提交所有空镜任务 → 统一轮询状态 → 并发下载成品”；若当前为逐条提交等待，改为 batch-submit + unified-poll 可提速 3×–6×。

---

### Wave 3：架构级 50×–1000× 跃迁（Codex 长期目标）

1. **`kinetic-typography` 原生矢量渲染器 / Route A 优先**：
   - 方案 A（**1000×+**）：凡不需要特殊 CSS blur 滤镜的常规重点词，优先走已有的 `kinetic-typography/jianying_tracks.py`（剪映原生文字轨 + 关键帧，耗时 <50ms，零视频编码）。
   - 方案 B（**50×–150×**）：用 Python Pillow/Skia（`skia-python`）或 Node `@napi-rs/canvas` 直接在内存光栅化 4 种固定版式并 `rawvideo rgba` 管道直喂 FFmpeg，彻底摆脱 Headless Chrome + 磁盘 PNG（120s → **0.8–2s**）。
2. **`chapter-progress-bar` VFR 静帧段拼接（30×–50×）**：
   - 直接用 Pillow 只渲染 ~1040 个唯一状态帧并配合 FFmpeg `concat` demuxer 精确指定每帧 `duration`，彻底跳过 ~4360 帧的 `rawvideo` 管道传输与编码，3 分钟进度条压到 **<0.5s**。
3. **Step 6 单进程统一编排器 (`scripts/pipeline_compose.py`)**：
   - 把 `overlay(10000)` + `overlay(11000)` + `namebar inject(11200)` + `hunyuan-icon-gen inject(11500)` + `overlay(12000)` + `kinetic-sfx` + `repair-editable` + `clean-subtitles` + `pack-draft` 合并为单次进程启动、单次 JSON 读写，整个 Step 6 压到 **<2s**。

#### Wave 3.3 内容哈希跨次渲染缓存（最高优先级的复跑提速目标）

Opus 5.5 建议为 `kinetic-typography`、`chapter-progress-bar` 和 `namebar` 建立跨次缓存。按 `sha(参数 + tokens + 字体 + 渲染器版本)` 计算 SHA-256，参数含时码、尺寸、帧率和编码配置，字体按实际文件字节计入。匹配且校验通过时复用上次生成的媒体与清单，任一输入变化或缓存文件损坏时重渲染。验收覆盖三模块的命中与失效、冷渲染和复用结果的一致性及复跑耗时。

---

## 4. 对抗评审结论、避坑红线与执行状态追踪

> **评审说明**：已由独立高阶架构评审模型逐行核对 `AGENTS.md` 五条红线、全量单元测试与 Windows 生产约束。以下为最终结论与已落地状态（分支 `perf/wave1-speedup`，备份分支 `backup/pre-perf-opt-20261209`）。

### 4.1 Wave 1 实施状态

| 任务 | 评审结论 | 实施状态 | 验证与实测结果 |
|---|---|---|---|
| **W1-1** `chapter-progress-bar` | ✅ 通过（加护栏） | **已完成** | `72/72` 单元测试通过；3 分钟（5400 帧）光栅化实测 `0.835s → 0.162s`（**5.15×**，100% 字节相等）+ `-preset veryfast` + 单次 `BarRenderer` 初始化 |
| **W1-2** `cut-workbench-dashboard` | ✅ 通过（加护栏） | **已完成** | `3/3` 测试通过；`statSync(..., { bigint: true })` 校验 `mtimeNs/ctimeNs/ino/size`，拒绝跨请求缓存 `null`；25×200KB 草稿实测 `7.6ms → 0.36ms`（**20.9×**，生产多 MB 草稿可达 **50×–150×**） |
| **W1-3** `scripts/batch_intake.py`（NVENC） | 已修复 Opus 5.5 指出的问题 | **已生成·待验收** | 单元测试通过，覆盖 NVENC 码率参数、预设映射及默认行为、`auto` 回退、编码器日志和两字段 SHA-256 回执。Win11 NVENC 实机画质和速度待验收。 |
| **W1-4** `hunyuan-icon-gen` | ✅ 通过（加护栏） | **已完成** | 单元测试通过，覆盖并发去重与保序、并发失败后的排队任务取消，以及 HTTP 429/5xx 重试和超限报错。 |
| **W1-5** `scripts/draft_compose.py` | ✅ 通过（加护栏） | **已完成** | 单元测试通过；`pack-draft --copy-workers` 支持串行及并行复制，`compose --help` 提示回填层序，连续轨道合轨继续通过分步对照。 |
| **W1-6** `kinetic-typography/render_kinetic.mjs` | 已修复 Opus 5.5 指出的问题 | **已生成·待验收** | 单元测试和 `node --check` 通过，覆盖输出冲突、独立 CDP 端口、快速 PNG 和并发失败清理。Win11 实机像素对照待验收。 |
| **W1-7** `namebar/namebar.py` | ✅ 通过（加护栏） | **已完成** | `32/32` 测试通过；无损 PNG `compress_level=1` |

### 4.2 评审否决 / 延后项（Codex 禁止踩坑清单）

以下方案经源码核验存在硬伤，**已从执行目标中移除或设前置条件**：

1. **❌ 否决 `chapter-progress-bar` 启用 `h264_nvenc`**：`1080×112` 高度低于多数 NVIDIA 显卡 NVENC 最小高度限制（128/145px），且 `-crf` 参数不兼容；W1-1 `libx264 veryfast` 已压到 <1s，无需上 NVENC。
2. **❌ 否决 `chapter-progress-bar` VFR `concat` 拼接**：会破坏 `mp4.verify()` 的 `30fps` 校验并在剪映时间线引入 VFR 漂移风险。
3. **❌ 否决 `kinetic-typography` 走 `jianying_tracks.py`（Route A）替代 v3 动效**：`jianying_tracks.py` 仅支持旧版 v2 `shots[]`，不支持 `vertical-rl`、遮罩、模糊、光标闪烁，且不输出 `kinetic_manifest.json` 给 `kinetic-sfx`。
4. **⏸ 延后 `kuaizi-empty-shot/generate.mjs` 并发改造**：该文件仅存在于 Win11 生产机、未入本仓库；须先在 Win11 审计源码确认单页 CDP 状态机与平台限流后再动。
5. **⚠️ 修正 `hunyuan-icon-gen/cloudbase_function/index.js`**：CloudBase SCF 返回后立即冻结容器，**禁止**写“返回后异步上传 COS”；应改为显式参数 `archive: false` 跳过 COS 中转直返 `image.url`（默认保持 `archive: true` 兼容小程序）。

### 4.3 Codex 下一阶段可执行目标清单（Wave 2 & Wave 3）

- **Codex-W2-1（Win11 实机）**：备份 `asr-win` `pip freeze` 后升级 PyTorch 至 `cu128+`，实测 `faster-whisper` + GPU 对齐无 DLL/精度回归后再移除 `talking-head-auot-cut/工作台环境.cmd` 中的 `KBCG_ALIGNER_DEVICE=cpu`。
- **Codex-W2-2（CloudBase）**：为 `hunyuan-icon-gen/cloudbase_function/index.js` 增加 `archive: false` 选项，在 Win11 实测直连 `image.url` 可达性与 TTL 后在 `icon_track.py` 启用。
- **Codex-W3-1（第二步）**：评估 `skia-python`（配 `skparagraph`/HarfBuzz + 与 Chromium 逐帧像素 diff 门禁）替代 Headless Chrome。

### 4.4 Aster 接力验收（2026-12-09）

| 任务 | 状态 | 验证结果 |
|---|---|---|
| **Wave 1 专项回归** | 已补齐 | 逐帧 RGB 字节一致、MP4 字节帧长度拦截、看板缓存与失效、流式哈希与落盘回读、并发转码和图标保序去重、Windows 盘符解析及多层合轨等价。 |
| **Codex-W3-1 第一步** | **已生成·待验收** | 单元测试通过。FFmpeg 从 stdin 接收 PNG，静帧复用 Buffer，保留预览 PNG。上轮 macOS 用固定截图输入对照旧实现，PNG MOV、ProRes MOV、H.264 MP4 各 18 帧的解码哈希与时间戳一致，预览 PNG 字节一致。Win11 实机渲染待验收。 |
| **Codex-W3-2** | **已生成·待验收** | 单元测试通过。单进程按 `10000→11000→11200→11500→12000→sfx→repair→clean→pack` 执行。打包和非打包草稿均通过分步 CLI 对照，核对轨序、素材引用、编辑字段、字幕和 `verify-draft`，并测试视觉避让、单次进程检查、单次源草稿读取、模块隔离和原子发布。Win11 剪映播放与听审待验收。 |

上一轮交接记录为 7 套共 304 项测试通过。渲染对照在 macOS 使用固定截图和真实 FFmpeg。

Opus 5.5 修订后，指定的 7 套测试共 317 项通过，0 失败。各套为 `scripts` 128、`chapter-progress-bar` 75、`hunyuan-icon-gen` 63、`kinetic-sfx` 3、`kinetic-typography` 10、`namebar` 32、看板 6。`node --check` 与 `git diff --check` 通过。

Windows Step 6 示例。三份 clips 清单沿用 `overlay --clips` 的数组格式，包含 `path`、`start_sec`、`duration_sec`，相对素材路径以各自清单目录为准。

```bat
python scripts\pipeline_compose.py --draft "F:\本期\粗剪\draft_content.json" --out-dir "F:\本期\终稿" ^
  --empty-shots "F:\本期\空镜\clips.json" --chapter-bar "F:\本期\章节条\clips.json" ^
  --kinetic-clips "F:\本期\排版\clips.json" --namebar-manifest "F:\本期\namebar.json" ^
  --icon-placements "F:\本期\icon_placements.json" --icon-cache-dir "F:\本期\icons_cache" ^
  --kinetic-manifest "F:\本期\排版\kinetic_manifest.json" --pack
```

按本期素材选择人名条、图标和动效音效参数。图标需调用 CloudBase 时显式加 `--icon-auto-generate`，可用 `--icon-shared-cache` 复用跨期缓存。省略 `--pack` 时复制草稿目录并沿用分步回填的素材路径规则。两种模式都写入字节一致的 `draft_content.json` 和 `draft_info.json`，校验通过后发布到新的独立目录。
