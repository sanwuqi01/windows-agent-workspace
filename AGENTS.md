# F:\agent — Win 11 视频生产路由入口

本目录是广济医疗科普视频生产的 **Win 11 执行工作区**（代码正本为 GitHub `sanwuqi01/windows-agent-workspace` 单一 `main` 分支；业务硬规则与复盘正本维护在云端第二大脑 `至上云端/01_Hemming/3项目/广济医疗科普工作台/`）。

**分工原则**：复杂规划与审核由 Mac 主管或 `--model deepseek-v4-pro` 完成；Win 11 DSH 优先调用下表确定性脚本，不再临时手写一次性 `_*.py` 胶水脚本。

## 1. 任务选型路由

| 任务 | 模块 / 入口 | 先读 |
|---|---|---|
| 批次原素材定位、`_打标` 复制、1080×1920 转码、`.docx` 标题修复、初始化清单 | `python scripts\batch_intake.py` | `scripts\README.md` |
| 转写完成后、粗剪前检查 Whisper 幻觉、单字卡和医学专名 | `python scripts\asr_audit.py <转写.json或.srt> --out <audit_report.json>`，A/C 类默认按 `--max-run-gap 5.0` 秒断开 | `scripts\README.md` |
| 视频打标、口播剪辑、重点词（`--density 3-4s --min-gap 2`）、中性音效 | `talking-head-auot-cut\工作台环境.cmd` + `workbench.py` | `talking-head-auot-cut\AGENTS.md` |
| 粗剪后核验独立转写和字幕切点，交付前复验计划及逐期证据 | `python scripts\verify_cut_semantics.py verify <plan.json> <主识别> --out <verify_receipt.json>`，交付前用 `check-receipt <plan.json> <verify_receipt.json>` | `scripts\README.md` |
| 整期筷子 AI 空镜规划（旧版 `code_shots` 代码动效已下架停用） | `medical-motion\plan.cmd ... --kuaizi-only` | `docs\dsh-storyboard.md` · `medical-motion\README.md` |
| 筷子 AI 空镜与封面（仅走已登录 Edge CDP，先 `probe`） | `kuaizi-empty-shot\...\storyboard.mjs` & `generate.mjs` | `kuaizi-empty-shot\WORKSPACE.md` |
| 透明背景多方向重点词纯文字排版（`#FFF589` + 10种逐段差异动效 + 从容慢节奏 + 防裁切自适应） | `kinetic-typography\run.cmd` | `kinetic-typography\AGENT.md` · `kinetic-typography\tokens.json` |
| 高级感通用文字动效音效库与剪映自动上轨（联动 `kinetic_manifest.json`，零手动贴音效） | `kinetic-sfx\run.cmd` | `kinetic-sfx\AGENT.md` · `kinetic-sfx\catalog.json` |
| 腾讯混元 v3 口播图标（动态密度、空镜与重拍避让、跨期缓存、512px RGBA） | `hunyuan-icon-gen\run.cmd compile` → `inject --auto-generate --shared-cache` | `hunyuan-icon-gen\AGENT.md` · `hunyuan-icon-gen\tokens.json` |
| 五段章节进度条窄条 MP4（**严禁多期合并成一条**，每期独立对齐本期字幕生成 1 条分段铺轨） | `chapter-progress-bar\run.cmd` | `chapter-progress-bar\AGENT.md` |
| 医生人名条，输出透明 RGBA PNG，铺独立轨 `render_index=11200`，用 `avoid_ranges` 联动图标避让 | `namebar\run.cmd` | `namebar\AGENT.md` |
| 空镜回填剪映、草稿结构校验、更新 `交付清单.json` | `python scripts\draft_compose.py overlay --render-index 10000 ...` / `verify-draft` / `ledger` | `scripts\README.md` |
| 交付看板核验（读取 `交付清单.json` + SHA-256） | `cut-workbench-dashboard`（`/api/cut-workbench/dashboard-v3`） | `cut-workbench-dashboard\README.md` |

## 2. 广济医生 IP 固定串联顺序

`① batch_intake 入库 → ② tagging 打标 → ③ talking-head 单期口播（重点词+音效） → ④ 定标题改名（2–12字） → ⑤ 并行生成素材 → ⑥ 按层序串行回填草稿并校验 → ⑦ 合并并登记单一终稿 + 更新交付清单.json`

- 第 ⑤ 步可并行生成封面、筷子 AI 空镜（`--kuaizi-only`）、章节条和医生人名条等素材。第 ⑥ 步严格按底到顶串行回填，依次执行 `draft_compose.py overlay --render-index 10000`（AI 空镜）→ `chapter-progress-bar` 章节条成品（`overlay --render-index 11000 --track-name 章节进度条`）→ `namebar inject`（11200）→ `hunyuan-icon-gen inject`（11500）→ `kinetic-typography` 视频成品（`overlay --render-index 12000 --track-name 纯文字排版`）。每次从最新草稿副本继续回填，完成后运行 `draft_compose.py verify-draft`。
- 生产入口统一在 `F:\agent\`；`E:\广济工作台` 为只读历史备份，禁止写入。
- 粗剪前用 `asr_audit.py` 检查转写，发现幻觉时先核对对应时段。粗剪后用 `verify_cut_semantics.py` 核对必留句、必删句和字幕护栏。多期证据须在计划中逐期绑定，或按计划顺序传入文件并为每期声明 `id` / `cut_id`。未绑定的证据须由传入文件名或真实目标文件名明确标明所属期，任一文件名命中其他期即拦截。同一期主副识别及不同期的所有角色须使用独立文件。
- 按回执的 `notes` 人工复听识别有分歧或有空档的片段。交付前用 `check-receipt` 核验通过的 `schema_version=2` 回执，复核各期 `cut_index`、`cut_id` 与证据绑定，并实时读取当前计划及各期磁盘证据、重算 SHA-256。旧版回执、期号缺失或不符、证据丢失或哈希变化时重新执行 `verify`。
- 目录名 `talking-head-auot-cut` 为既有拼写，保留不改名。
- 筷子空镜**唯一四段式**：`<口播原句压成一句>，<≤15字机制锚点>。生成合适的3D医学科普动画，画面里不要出现任何文字。`（写实空景改为 `写实摄影空镜`，并加 `画面里不要出现人物`；禁写镜头/打光/色调/画幅词；空镜零真人；新主题先试 1 条抽帧再放量）。
- 需要口播图标时，Agent 通读本期完整 SRT，提炼具象实体并写 `icon_brief.json`。用 `run.cmd compile` 结合空镜、重拍时段校验动态密度和落点，由 `inject --auto-generate --shared-cache` 复用缓存或生图、去背，再铺入独立的「图标叠加」轨。
- 旧版带背景 `code_shots` 代码动效已下架停用（默认关闭）；禁止在 DSH 生产中传入 `--allow-legacy-code-shots`。

## 3. 五条不可绕过红线

1. **原素材只读**：`E:\广济医疗-医生IP-原素材\` 绝不改名/覆盖；工作副本禁止硬链接；不把业务素材、字体、凭据、`_edge_live` 提交 Git。
2. **禁止误调 MCP 与强杀浏览器**：筷子只用 Edge CDP（`generate.mjs probe`），不调用 `kuaizi-atom` MCP；`taskkill msedge`、删除 `_edge_live`、`workbench.py update` 必须先获用户明确同意。
3. **写草稿前必检**：确认剪映已完全退出且 `draft_content.json` 首字节为 `{`（非 `{` 表示已加密，禁止直接修改）；剪映草稿箱最终只留 1 个最终草稿，操作前备份 `root_meta_info.json`。
4. **不伪造验收**：返回码 0、结构自检通过只记 `已生成·待验收`；无真实听音不得写 `acoustic_review: heard`，无实机播放不得写 `review`。
5. **一次一个写入者**：同一任务与同一工作区禁止并发改写；临时诊断脚本不遗留在根目录。
