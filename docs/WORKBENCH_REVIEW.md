# 剪辑工作台功能与迭代建议

2026-12-12 · 本地 `perf/wave1-speedup`，基于 `e4a0ee6` 和审阅时未提交的工作区。生产机部署状态另行核对。

> 以下是初次审查时的记录。后续交付保护、局部缓存、预检、版本与看板的实际使用方式见[工作台说明](STUDIO.md)。

## 一期视频怎么走

| 环节 | 入口与产物 | 交接要点 |
|---|---|---|
| 批次入库 | [batch_intake.py](../scripts/batch_intake.py) 定位原片、校验复制、按需竖屏转码、修复文稿标题、初始化清单 | 原片只读。后续以批次、主体、期号和实际视频文件名定位，不能靠标题猜 |
| 打标与口播 | [workbench.py](../talking-head-auot-cut/workbench.py) 调用生产机部署的核心，负责打标、转写、口播剪辑、重点词和口播音效 | 转写后先跑 [asr_audit.py](../scripts/asr_audit.py)。粗剪后用 [verify_cut_semantics.py](../scripts/verify_cut_semantics.py) 核对必留、必删和字幕，分歧片段人工复听 |
| 定稿与包装 | 定标题后，按本期定稿和最终字幕生成下表各层，封面单独登记 | 章节条逐期对时。图标规划先收集空镜、人名条和重拍的避让时段。改剪后重新确认时间轴 |
| 合轨与打包 | [pipeline_compose.py](../scripts/pipeline_compose.py) 写独立目录，修复编辑字段、清理字幕、校验，可用 `--pack` 收集媒体 | 以明文粗剪母稿为输入。当前重做章节条时从母稿重新合成，避免把上次终稿再当输入 |
| 交付与验收 | [draft_compose.py](../scripts/draft_compose.py) 校验并登记， [看板](../cut-workbench-dashboard/README.md) 读取批次清单 | 交付前独立执行 `check-receipt`。生成侧保留明文母稿，剪映实机播放、听审通过后才登记人工验收 |

## 包装层与依赖

| 层序 | 功能 | 生成或回填入口 |
|---|---|---|
| 10000 | 筷子 AI 空镜 | [整稿规划](../medical-motion/plan.py) → [分镜编译](../kuaizi-empty-shot/00_项目_筷子平台接入/03_skill_通用生成技能/storyboard.mjs) → 生产机试一条、抽帧确认、批量生成下载 → `--empty-shots`。当前工作区停用旧版带背景代码动效 |
| 11000 | 五段章节条 | [章节条](../chapter-progress-bar/README.md) 按最终字幕生成窄条 MP4，按本期片段清单传入 `--chapter-bar` |
| 11200 | 医生人名条 | [人名条](../namebar/AGENT.md) 生成透明 PNG 和位置清单，传入 `--namebar-manifest` |
| 11500 | 口播图标 | [混元图标](../hunyuan-icon-gen/AGENT.md) 由完整字幕提炼实体，检查密度、避让、缓存，传入 `--icon-placements` 和缓存目录 |
| 12000 | 透明文字排版 | [文字动效](../kinetic-typography/AGENT.md) 生成透明 MOV，清单传给 `--kinetic-clips`。需要[动效音效](../kinetic-sfx/AGENT.md)时另传 `--kinetic-manifest`，声音写独立音轨 |

## 建议按此顺序迭代

1. **让交付状态反映当前可用性。** 临时样例中，删除草稿引用的 MOV 后，`verify-draft` 报素材缺失，[看板](../cut-workbench-dashboard/index.js#L129)仍显示已验收。现有指纹只覆盖草稿 JSON。建议保留历史签验，单列当前素材状态，缺失时显示具体路径。同名替换用打包时生成的媒体摘要在交付前复核，避免每次刷新都读全部视频。
2. **将语义回执接入最终登记。** [登记逻辑](../scripts/draft_compose.py#L1041)检查草稿结构，未调用已有的 `check-receipt`。给终验入口增加计划、回执与本期 cut_id 映射。验收标准为证据变化、串期或缺失时允许保存进度，阻止新增通过记录，旧清单显示待核验。
3. **防止重跑叠轨。** 临时样例把第一次输出作为第二次输入，同一章节清单两次均返回成功，章节轨从一条变两条。[合轨入口](../scripts/pipeline_compose.py#L111)调用[追加轨道](../scripts/draft_compose.py#L455)。先识别工具来源、轨名和层序，冲突时提示从母稿重建。后续再支持显式替换，保留人工轨道。空镜和排版共用该入口，一起覆盖回归。
4. **发布前列出遗漏和残留。** 本次部署预演列出 95 个文件，未跟踪的 medical-motion/AGENT.md 未进入包。[部署脚本](../scripts/deploy_to_win11.py#L138)按 Git 索引选文件，远端只覆盖或新增。建议预演对照上次受管清单列出遗漏和退役候选，核对后备份归档，保留生产机独有适配器。
5. **按返工成本决定提速方向。** 在 Win 11 选同一期，记录首次制作、只改文字、调整剪点三种情况的分步耗时、缓存命中、外部调用和复制量。先处理实测最慢的步骤。只改文字时复用未变化的媒体，剪点变化时重算依赖字幕的时间信息。

## 验证范围

macOS 本地通过 328 项测试，含 scripts 134、章节条 75、图标 63、动效音效 3、文字排版 9、人名条 32、分镜规划 6、看板 6。scripts 在仓库根目录运行 `python3 -B -m unittest discover -s scripts/tests`，其他 Python 套件在各自目录运行。看板使用 `node --test cut-workbench-dashboard/dashboard.test.js`。

上述两个复现使用临时结构样例，未使用真实媒体或真实验收记录。未连接生产机、提交生成任务、部署或进行剪映播放听审。
