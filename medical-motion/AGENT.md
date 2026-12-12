# medical-motion — 整期筷子 AI 空镜分镜规划入口

> 本模块仅负责整期口播文稿的**筷子 AI 空镜（`kuaizi_shots`）语义规划**，输出 `storyboard.json` 供 `kuaizi-empty-shot` 的 `storyboard.mjs` 编译。旧版带背景 `code_shots`（HTML/OpenMotion 卡片动效）已下架并从仓库移除；透明纯文字排版动效请使用 `kinetic-typography/`。

## 1. 标准两步串联命令（默认流程）

第一步：在 Win 11 工作区读取本期已定稿口播正文，运行 `medical-motion\plan.cmd` 生成 `storyboard.json`（默认即 `--kuaizi-only` 模式，`code_shots` 强制为 `[]`）：

```bat
medical-motion\plan.cmd "<本期完整正文.txt>" "<本期输出>\筷子分镜" --kuaizi-only
```

第二步：在生产机筷子技能目录用任务已配置的 Node 编译为 `generate.mjs batch` 可读的数组：

```bat
node storyboard.mjs plan "<本期完整正文.txt>" --shots "<本期输出>\筷子分镜\storyboard.json" --out "<本期输出>\筷子计划.json"
```

- **空数组 `[]` 是有效结果**：表示本期没有合适的筷子 AI 空镜候选，不强行凑镜。
- **整稿规划不会提交筷子付费任务**：产出 `筷子计划.json` 后须按现有筷子流程人工审阅再提交；新主题先出 1 条，抽帧检查是否出现烧字、人物以及画面能否准确说明原句，确认后再放量。
- **手写 JSON 兜底与独立粗选**：若 DSH 直接手写含 `kuaizi_shots` 数组的 JSON（各项填 `source_sentence`、`summary`、`anchor`、`style`），同样可用上述 `storyboard.mjs plan ... --shots` 编译；独立运行 `node storyboard.mjs plan "<文稿>"` 仍可按规则提取粗选候选。
- **`--resume` 拦截旧版计划**：对已保存的 `storyboard.json` 运行 `--resume` 会校验 `source_sha256` 与字段合法性；若旧计划包含非空 `code_shots`，脚本直接报错拦截。旧参数 `--mixed` 已弃用并自动按 `--kuaizi-only` 执行。

## 2. 四段式提示词规范（由 `storyboard.mjs` 编译）

DSH 将每条 AI 空镜的原句忠实压成一句，再给一个 ≤15 字、可具象画出的机制或物象锚点，`storyboard.mjs` 自动拼出：

- `medical3d`（3D 医学科普动画）：
  > `<口播原句压成一句>，<≤15字机制锚点>。生成合适的3D医学科普动画，画面里不要出现任何文字。`
- `warmReal`（写实摄影空镜）：
  > `<口播原句压成一句>，<≤15字机制锚点>。生成合适的写实摄影空镜，画面里不要出现任何文字，画面里不要出现人物。`

禁止在 `summary` 或 `anchor` 中加入摄影术语、镜头语言、打光、色调或画幅词；写实空景仅限无人物的器械、检查单或环境空景。

## 3. `storyboard.json` 跨模块契约（`plan.py` ↔ `storyboard.mjs`）

`plan.py`（LLM 语义规划）与 `kuaizi-empty-shot/.../storyboard.mjs --shots`（确定性编译器）通过 `storyboard.json` 交接，各字段约束与校验方如下：

| 字段 | 约束 | 校验方 |
|---|---|---|
| `schema_version` | 整数 `2`（`--resume` 兼容 `1`/`2`） | `plan.py` |
| `mode` | `"kuaizi_only"`（`--resume` 拦截 `"legacy_code_shots"`） | `plan.py` |
| `source_sha256` | `source.strip()` 的 UTF-8 SHA-256 十六进制摘要（手写 JSON 省略时 `storyboard.mjs` 跳过） | `plan.py` + `storyboard.mjs`（若存在） |
| `mixed` | `true`（兼容保留字段；`--resume` 校验 `mixed` 或 `mode == "kuaizi_only"`） | `plan.py` |
| `code_shots` | 必须为空数组 `[]` | `plan.py` |
| `kuaizi_shots` | 数组，可为空 `[]`；各条目原文区间 `[start, end)` 互不重叠、不重复 | 数组存在性双方校验；区间不重叠由 `plan.py` 校验 |
| `kuaizi_shots[].source_sentence` | 正文中唯一可定位的连续原文，逐字保留原字词、否定、条件、数字与标点 | `plan.py`（唯一匹配）+ `storyboard.mjs`（原文包含） |
| `kuaizi_shots[].summary` | 忠实压缩的**单句**（末尾句号/叹号/问号/分号自动剥离；句中禁止出现 `。！？；!?;` 或换行；`plan.py` 另限制 `.` 仅允许作为小数点） | `plan.py` + `storyboard.mjs` |
| `kuaizi_shots[].anchor` | **1–15 字**单一具体可视机制或物象；**禁止包含空白字符或任何 Unicode 标点** | `plan.py` + `storyboard.mjs` |
| `kuaizi_shots[].style` | 枚举：`"medical3d"` 或 `"warmReal"` | `plan.py` + `storyboard.mjs` |
| `kuaizi_shots[].start` / `end` | 基于 `source.strip()` 的 Python 字符起止偏移（左闭右开） | `plan.py` |

## 4. 环境配置与本地测试

- **规划模型**：可用 `--model deepseek-v4-pro` 覆盖，默认读取环境变量 `DSH_PLAN_MODEL`。
- **Worker 路径**：默认调用相邻 `..\tools\dsh-worker.ps1`，独立验证目录可用环境变量 `DSH_WORKER_PS1` 覆盖。
- **单元测试**：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s medical-motion/tests
```
