# DSH 整期科普分镜入口（筷子 AI 空镜独立规划）

> **重要变更（2026-12-07）**：旧版 `code_shots`（`medical-motion` 带背景 HTML 卡片/图形动画渲染）已**下架停用（deprecated / 默认关闭）**，严禁在 DSH 生产流程中继续生成或铺轨。全新的「无背景纯文字排版动效（Pure Kinetic Typography）」板块正在重构验收中。

## 1. 筷子 AI 空镜独立规划与编译（默认推荐）

用户在 Win 11 项目里为整期口播规划筷子 AI 空镜时，读取当前期已定稿的口播正文，运行 `medical-motion\plan.cmd`（默认即 `--kuaizi-only` 模式，仅输出 `kuaizi_shots`，`code_shots` 强制为空数组，绝不触发旧版 HTML/MP4 动画渲染）：

```bat
medical-motion\plan.cmd "<本期完整正文.txt>" "<本期输出>\筷子分镜" --kuaizi-only
```

随后在生产机现有筷子技能目录运行下列命令，从同一份计划生成 `generate.mjs batch` 可读的数组（用任务已配置的 Node 执行；空数组表示本期没有合适的筷子候选）：

```bat
node storyboard.mjs plan "<本期完整正文.txt>" --shots "<本期输出>\筷子分镜\storyboard.json" --out "<本期输出>\筷子计划.json"
```

DSH 将每条 AI 空镜的原句忠实压成一句，再写一个不超过 15 字、能画出来的机制或物象锚点。生成器拼出以下提示词：

> <口播原句压成一句>，<≤15字机制锚点>。生成合适的3D医学科普动画，画面里不要出现任何文字。

写实空景改用“写实摄影空镜”，同时写明“画面里不要出现人物”。不要加入摄影术语、色调或画幅。按现有筷子流程审阅后再提交，新主题先出一条，抽帧检查烧字、人物和画面能否说明原句。整稿规划不会提交筷子付费任务。

若 DSH 直接手写含 `kuaizi_shots` 数组的 JSON（各项填写 `source_sentence`、`summary`、`anchor` 和 `style`，仅 `medical3d` 或 `warmReal`），仍可用上述 `storyboard.mjs plan ... --shots` 命令编译。独立运行原有的 `storyboard.mjs plan 文稿` 仍可从全文提取粗选候选。

## 2. 已停用的旧版 `code_shots`（Deprecated）

- 原 `plan.cmd ... --mixed` 与 `plan.cmd ... --resume` 现已默认收口为 `--kuaizi-only`（不规划、不渲染 `code_shots`）；若对旧计划含非空 `code_shots` 执行 `--resume`，脚本会直接报错拦截。
- 仅在历史排障或明确回滚时，才可通过显式参数 `--allow-legacy-code-shots` 启用旧版 HTML 代码动效渲染（详见 [medical-motion/README.md](../medical-motion/README.md)）。DSH 常规生产禁止传入该参数。
