# 帧序剪辑工作台

[打开演示](../studio/index.html)可在浏览器离线查看多轨时间轴、项目任务、素材、模板、版本和节点。示例项目、波形和操作记录只在当前页面内存中生效。连接真实服务需要在服务地址打开页面。

## 只读查看已有生产项目

在 Windows 上把配置放在仓库外，例如 `F:/剪辑运行/readonly.json`。只添加需要查看的批次和工程包，使用本机绝对路径。

```json
{
  "batches": [
    {
      "ledger": "F:/输入/批次/交付清单.json",
      "workspace": "F:/工作区/剪辑任务",
      "draft": "D:/草稿/合并终稿/draft_content.json"
    }
  ],
  "drafts": [
    {"name": "已导出工程包", "path": "F:/交付/标准工程包/draft_content.json"}
  ]
}
```

```powershell
python -B -X utf8 scripts/studio_readonly.py --config F:/剪辑运行/readonly.json --open
```

看板独立运行，只监听本机随机端口。打开页面和点击「刷新数据」时重新读取文件。更换配置后重新启动。窗口关闭后，服务在 10 分钟无请求时退出。桌面快捷方式可以用同一环境的 `pythonw.exe` 和上述参数打开，起始位置设为仓库根目录。

- 「分期计划」按清单期号进入工作区，核对输入视频与 `config.json` 的 `original_path`。字幕来自 `captions_plan.json`。动效需匹配分期与合并清单，按章节进度条起点换算本期时码。音效显示触发点。可选的 `draft` 仅用于核对清单指定的交付草稿及其可读性。
- 「工程包实轨」只解析 `drafts` 中指定的明文草稿和包内引用的 `Resources` 文件。非明文终稿不会用分期计划代替。两个列表可只配置其中一个。
- 点字幕或轨道可定位，播放键仅移动游标。下方可筛选产物、查看文件是否存在和复制路径。看板不传输视频，不启动队列，不改写草稿、清单或验收状态。

## 先制作，再手动导入剪映

Win DSH 上使用「帧序剪辑工作台（制作与导入）」。制作看板只运行本机配置好的任务，和「生产只读」分别启动。先在工作目录生成或核对工程包，确认时间轴和文件后，再点「导入剪映草稿」。导入会先显示项目和目标名称，取消不写入。已有同名草稿时保留按钮并禁用重复导入。

- 新的 `recipe` 使用[生产任务配置](PRODUCTION.md)，执行启用的制作模块和打包，沿用语义回执核验、缓存与剪映进程检查。`register` 不在执行队列中，任务不会自动登记交付。需要在线补图时先单独完成。若合成提示剪映在运行，完全退出后点「继续制作」复用已完成的结果。
- 已有 `source` 使用生成侧明文工程包，核对双份草稿、时间轴和引用素材摘要。此入口不重跑历史渲染。旧工作台的分期记录可沿用上文 `batches` 字段，用 `job` 绑定整批任务的 `id`。整批只导入一份。
- DSH 也可用 `--prepare` 运行第一阶段。看板从同一进度目录更新，显示运行中的步骤、复用情况和错误。关闭页面后执行仍会继续。其他独立运行的旧脚本不会自动上报进度。
- 「待导入」后，完全退出剪映。确认时复核准备版本、素材与目标冲突，备份 `root_meta_info.json`，复制工程和素材到新的草稿目录并登记。不会打开或停止剪映，也不替代人工验收。

仓库外配置示例中 `recipe` 和 `source` 每项二选一。`registrar` 指向本机 kbcg 已部署的草稿登记脚本，其 SHA-256 用 `Get-FileHash` 核对。切换部署版本后需同步更新路径和摘要。

```json
{
  "root": "F:/剪辑运行/制作进度",
  "draft_root": "D:/JY/JianyingPro Drafts",
  "root_meta": "C:/用户目录/AppData/Local/JianyingPro/User Data/Projects/com.lveditor.draft/root_meta_info.json",
  "registrar": "F:/模块目录/脚本/p4j_登记草稿箱.py",
  "registrar_sha256": "填入本机脚本的 SHA-256 小写十六进制摘要",
  "jobs": [
    {"id": "episode01", "title": "第一期", "recipe": "F:/任务/01/task.json", "target": "第一期终稿"},
    {"id": "batch02", "title": "合并项目", "source": "F:/交付/工程包/draft_content.json", "target": "合并终稿"}
  ]
}
```

```powershell
python -B -X utf8 scripts/studio_staging.py --config F:/剪辑运行/staging.json --open
python -B -X utf8 scripts/studio_staging.py --config F:/剪辑运行/staging.json --prepare episode01
```

## 单机启动

准备好仓库外的[单期任务文件](PRODUCTION.md)，使用项目的 Python 3.12 环境。在仓库根目录运行以下 PowerShell 命令。安装依赖只需做一次。渲染所需的字体、Chrome、FFmpeg、Node 和音效库由节点提供。

```powershell
$env:PYTHONUTF8 = "1"
python -m pip install -r scripts/backend-requirements.txt Pillow
python scripts/studio_local.py --root F:/剪辑运行 F:/剪辑任务/01/task.json
```

打开 [本机工作台](http://127.0.0.1:8765/studio/)，点「连接后台」，粘贴终端本次显示的操作端令牌。若已设置环境变量 `WORKBENCH_TOKEN`，沿用该值。页面刷新后需重新连接。第一次使用时从已发布的任务中选一期。命令行末尾可连续列出多个任务文件，每个任务名须唯一。使用 `--project` 设置项目名，`--port` 改端口。

启动程序只监听本机，把调度库放在运行目录的 `.studio` 中。CLI 与工作台共用同一套生产记录与缓存。等本轮结束后按 Ctrl+C 停止服务。意外退出后先确认上个执行进程和子进程都已结束，再用同一条命令加 `--recover` 补报结果，随后正常启动。已有多机服务可直接打开协调端的 `/studio/`，部署与故障恢复见[后台交接](BACKEND.md)。

## 日常操作

| 要做的事 | 操作与影响 |
|---|---|
| 制作前检查 | 运行预检，检查输入、语义证据、启动环境、可用空间、模板依赖与缓存有效性。显示预计重做和复用的模块、图标生成次数上限。预检不会提交生成或改写工作版本 |
| 看进度 | 右侧查看每个步骤的状态、耗时与复用情况。点步骤查看错误与文件。下方运行记录可查历史，产物文件可复制节点路径。排队任务可以取消，正在执行的任务不会被强杀 |
| 定位问题 | 点击时间尺定位，空格移动或暂停游标，点片段看起止秒数。时间轴来自母稿预检或当前工作版本的合成报告，显示已知轨道和冲突。浏览器不串流原片，播放和听审在剪映完成 |
| 局部修改 | 修改任务中的素材、样式或拍点后点「继续制作」，让校验与缓存决定范围。步骤旁的重新运行按钮会强制重做整个模块。只改一个动效拍点时应使用继续制作。详见[素材返工](ITEM_EDITS.md) |
| 保护版本 | 版本记录中可以改名、对比、切换、锁定，或从某个成功版本继续制作。切换会重新核对目标产物，只更改当前工作指向。锁定后不能制作或切换，需手动解锁。继续制作使用当前任务文件和输入，会按所选配置执行登记 |
| 处理手工变更 | 清单被手动修改后，自动登记会停止，后续失败和阻塞不会抹掉冲突。核对内容后显式返工 register 才会重写目标期的生成记录。验收须单独按[交付登记](DELIVERY.md)办理 |
| 扩展模板 | 在任务文件中选包装方案和[视觉主题](VISUAL.md)，用项目默认、单期覆盖或冻结文件控制样式。工作台只读取已发布任务，不能上传任意脚本。节点每 30 秒重新发布配置 |
| 统计成本 | 素材库展示当前工作版本的文件、类型、大小及复用情况。按任务汇总已登记的不同币种费用，费用和允许跨期复用的审核由[素材库命令](ASSETS.md)维护 |

## 命令行与接口

```powershell
python scripts/production.py preflight --root F:/剪辑运行 F:/剪辑任务/01/task.json
python scripts/production.py preflight --root F:/剪辑运行 F:/剪辑任务/01/task.json --module namebar
python scripts/production.py versions --root F:/剪辑运行 --task "第七批/医生甲/01"
python scripts/production.py compare --root F:/剪辑运行 --task "第七批/医生甲/01" 1 3
python scripts/production.py label --root F:/剪辑运行 --task "第七批/医生甲/01" 3 "精修版"
python scripts/production.py restore --root F:/剪辑运行 --task "第七批/医生甲/01" 1
python scripts/production.py lock --root F:/剪辑运行 --task "第七批/医生甲/01" 1
python scripts/production.py unlock --root F:/剪辑运行 --task "第七批/医生甲/01" 1
python scripts/production.py resume --root F:/剪辑运行 F:/剪辑任务/01/task.json --from-version 1
```

版本号使用本地生产库的运行编号。同次产物的重复成功记录会合并展示，命名记录保留。当前工作版本、最近成功和有实时证据的人工验收分别显示。浏览器展示最近一次由节点回传的数据，在 CLI 修改或验收后重新运行预检同步。

`POST /api/tasks/{id}/actions` 接收 `action`、节点目录中的 `revision`，以及可选的 `priority`（0–9，较大者先领取）、`ttl`（排队有效秒数）、`module`、`version_id` 和 `label`。可用动作包括 run、resume、rerun、preflight、lock、unlock、label 和 restore。同节点已运行的任务不会被抢占。外部步骤超时由 `WORKBENCH_STEP_TIMEOUT_SECONDS` 指定，默认 7200 秒。超时不会自动重试。

`GET /api/tasks/{id}/workspace` 返回工作版本、步骤、时间轴、素材和最近的预检快照。`/artifacts` 保留最近一次成功制作的产物，另列最近任务状态。`/jobs?compact=true` 略去历史详情，按需从 `/api/jobs/{job_id}` 获取。令牌只用于同源接口，节点的素材文件保留在本机。

## 验证边界

在本机 Chrome 连接临时 HTTP 协调端和执行节点，用 FFmpeg 生成的 16 秒测试素材完成预检、主轨与空镜及人名条合轨、打包、登记、复跑、指定人名条返工、切换历史版本和锁定。检查主稿与副本字节一致、清单路径指向实际产物、历史草稿仍在、无自动签验。一次测量中节点领取到完成上报耗时分别为首次 0.835 秒、同输入复跑 0.175 秒、仅人名条返工 0.611 秒。样本为小尺寸测试视频，不包含浏览器轮询、外部生成和人工确认等待。逐拍画质与哈希对照见[动效实测](ITEM_EDITS.md)。

Windows 剪映仍需实机检查字体呈现、透明边缘、字幕遮挡、音效对时与导出播放。项目专用口播核心、筷子在线生成及其登录环境仍由生产机提供。
