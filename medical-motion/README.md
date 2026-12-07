# 医疗口播分镜规划与旧版代码动效（Legacy Deprecated）

> **DEPRECATED（2026-12-07）**：旧版 `code_shots`（带背景 HTML/OpenMotion 卡片动效）已**默认关闭并从 DSH 生产流程下架**。当前 `plan.cmd` 默认以 `--kuaizi-only` 模式运行，仅规划 `kuaizi_shots`（筷子 AI 空镜），绝不触发旧版代码动效渲染。如需历史回溯，须显式传入 `--allow-legacy-code-shots`。

## 整稿入口（默认仅规划筷子 AI 空镜）

在本模块目录运行。`outputs` 为 Git 忽略的工作区产物目录；真实文案放在仓库外。

```bat
plan.cmd C:\work\final-script.txt outputs\episode-02 --kuaizi-only
```

- 默认模式输出 `storyboard.json`（`mode: "kuaizi_only"`、`code_shots: []`、`kuaizi_shots: [...]`），直接交给 `kuaizi-empty-shot\...\storyboard.mjs plan ... --shots` 编译。
- 旧版命令 `plan.cmd ... --mixed` 现亦自动收口为 `--kuaizi-only` 并输出弃用提示，防止误触发旧版 HTML/MP4 渲染。
- 若需兼容旧版带背景 `code_shots`（仅限历史排障，禁止常规生产）：

```bat
plan.cmd C:\work\final-script.txt outputs\episode-01 --allow-legacy-code-shots --plan-only
plan.cmd C:\work\final-script.txt outputs\episode-01 --allow-legacy-code-shots --resume
```

可用 `--model deepseek-v4-pro` 覆盖规划模型（默认读取 `DSH_PLAN_MODEL`）。结构化镜头的 `template` 与 `fields` 由本地模板引擎校验并渲染。

`--theme` 支持 `obsidian`（默认）、`dark-teal`（曜石别名）、`porcelain`、`paper` 和 `kraft`。`--subtitle-scrim` 为浅底镜头增加底部压暗带，白瓷默认带压暗。主题与开关随计划保存，模板镜头的请求记录同时保存 fields 和渲染选项。

首次运行保存 `storyboard.json`，默认依次生成 `code-01\motion.mp4` 等镜头。`--plan-only` 仅规划，`--resume` 使用既有计划继续；逐镜跳过方案未变的已完成 MP4，重用已生成 HTML，失败的渲染可在原目录重试。每镜的 `code-XX.request.json` 记录原文、位置、视觉说明与时长；若这些字段改动，旧 HTML/MP4 不再复用，应开新输出目录。正文改动后也需重新规划。空的 `code_shots` 是有效结果，不会生成 MP4。

`storyboard.json` 新计划使用 `schema_version: 2`，并包含 `source_sha256`、`mixed`、`code_shots`、`kuaizi_shots`。代码镜头保存 `id, source_quote, start, end, seconds`。模板镜头另存 `template, fields`，自由生成镜头另存 `visual_brief`；筷子候选项为 `{source_sentence, summary, anchor, style, start, end}`。`start` 和 `end` 是从去掉整稿首尾空白后的正文计算的 Python 字符偏移，`end` 不包含在区间中。所有引文必须唯一定位，镜头区间互不重叠。`--mixed` 只让 DSH 额外规划适合 3D 医疗或温暖写实画面的 AI 空镜候选，可为零条；不会调用筷子或渲染 AI 空镜。`summary` 是忠实压缩句，末尾标点自动去除，小数点保留；`anchor` 是 1–15 字、不含标点的单一可视机制或物象，`style` 仅 `medical3d` / `warmReal`。

逐镜检查计划、屏幕文字、图形关系和原文，再按最终口播的起止点放入剪映工程。3D AI 空镜继续沿用原有筷子生产流程。

## 单镜入口

原有单镜入口仍可单独使用，每次给一个新的输出目录。

```bat
generate.cmd examples\excerpt.txt outputs\visit-01 --seconds 6
```

产物为 `outputs\visit-01\motion.mp4`，可编辑源码为同目录的 `project\index.html`。医生口播继续使用原音轨。核对屏幕文字、图形关系与原文，按最终口播的起止点把 MP4 放进口播工程。模型用词需逐镜核对。

修改 HTML 后可直接重渲染，也可让桌面 DSH 按示例自己写 HTML 后执行此入口：

```bat
render.cmd outputs\visit-01\project\index.html outputs\visit-02
render.cmd examples\shot-design-system.html outputs\sample 7 --layout-qa
```

镜头使用单文件 HTML，图形和样式内联，动画脚本引用 `assets/gsap.min.js`，渲染时从插件复制；根节点声明画幅、时长及帧率，暂停的 GSAP 时间线注册到同名 `window.__timelines` 键。渲染过程中会执行 HyperFrames 严格检查。若因 HTML 报错中止，已写入的 project 可修改后渲染到另一目录。

## 可调用风格包

`styles\` 下是可复用、可调用的视频包装风格，每个风格自带令牌、主题 CSS、模板、一条命令的生成入口和已渲示例。注册表：`styles\index.json`。

| id | 名称 | 变体 | 入口 |
|---|---|---|---|
| `pack-vertical-paper` | 视频包装效果-竖屏-纸感 | `paper` 米黄纸 / `kraft` 牛皮纸 | `python styles\视频包装效果-竖屏-纸感\new_shot.py` |

```powershell
cd F:\agent\medical-motion
& python "styles\视频包装效果-竖屏-纸感\new_shot.py" 'F:\agent\out\shot-01' `
    --title '就诊前' --item '项目名称' --item '报销条件' --item '结算方式' `
    --foot '问清楚再安排好' --seconds 7 --variant paper
& cmd /c "render.cmd `"F:\agent\out\shot-01\index.html`" `"F:\agent\out\shot-01-render`" 7"
```

风格包不依赖 `plan.py` 的自由生成：版式由令牌固定，调用方只填原文文字。细节见各包内 `README.md`。
## 视觉规范

规划时，`visual_brief` 只记录信息出现顺序、逐字取自原文的屏显文字和语义断行。新计划只选至少 3 秒、适合图解的原文。生成器统一应用安全区、六档字号、色板与动效节奏，唯一参考样例为 [就诊前清单](examples/shot-design-system.html)。[设计令牌、组件与逐镜验收清单](docs/visual-system.md)

新镜头在严格渲染前检查三帧，采样点为全片时长的 35%、65% 和结束前 0.4 秒。截图与报告保存在镜头目录的 `layout-qa/` 下。自由生成遇到版式错误时，DSH 根据具体原因重新生成一次。再次失败会保留项目 HTML，可编辑后续跑。旧版 `schema_version: 1` 计划仍可续跑；已存的旧 HTML 沿用原渲染检查。直接渲染手写 HTML 时可像上例一样显式开启版式检查。逐镜复核屏幕文字、限定词、断行及节奏，确认后再放入剪映。

## 与生产机的连接

2026-11-25 在 Win 11 的 DSH desktop profile 查到 `dsh-plugin-openmotion-local@0.2.1`，其 Cordis 配置通过 stdio 启动 `openmotion` MCP 并加载配套技能。安装记录指向上游提交 `34df9b1`，内置 HyperFrames 0.9.7。这里调用该版本的本地渲染接口。生成阶段使用仓库的 DSH headless worker 及其主机模型配置，两阶段通过 HTML 交接。无需安装 Opus 或配置图像、视频生成服务。[上游源码](https://github.com/nexu-io/openmotion/tree/34df9b1aeae201c127ce2f7a1db3f42deed486aa)

代码生成需要 Python 3、相邻的 `tools\dsh-worker.ps1` 及已配置的 DSH worker。独立验证目录可用 `DSH_WORKER_PS1` 指向主机现有脚本。渲染入口使用 DSH 的 Node 和 `%LOCALAPPDATA%\openmotion\install.json` 所指安装。浏览器及 FFmpeg/FFprobe 优先取插件运行环境，缺失时查本机 Edge 和 `%USERPROFILE%\ffmpeg-dl\bin`。其他布局可显式设置 `HYPERFRAMES_BROWSER_PATH`、`HYPERFRAMES_FFMPEG_PATH` 和 `HYPERFRAMES_FFPROBE_PATH`。

