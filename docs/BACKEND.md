# 剪辑后台运行与交接

已有命令行可以照常运行。需要排队、多机分配或给其他工具调用时，启动一个协调服务，每台生产机启动一个 Worker。协调端同时提供[浏览器工作台](STUDIO.md)，单机也可用 `scripts/studio_local.py` 一条命令启动。

| 位置 | 保存内容 |
|---|---|
| 协调端的 `--state` | `dispatch.sqlite3` 保存项目目录、任务、队列、进度事件和结果索引 |
| 节点上的项目 `root` | 原有 `production.sqlite3`、各次产物、渲染缓存、执行日志 |
| 节点上的 `recipes` | 操作者明确列出的[单期任务文件](PRODUCTION.md)，路径相对于节点配置 |
| 交付批次 | [交付清单](DELIVERY.md) 和真实验收证据。generated 只表示所选步骤执行完成 |

同一项目固定在一个节点，每个节点同时处理一个任务。不同节点可以并行。添加机器时在协调端给它分配独立项目，并在新机器配置相应任务和本地输入。视频、草稿、日志不通过 HTTP 传输，接口返回节点上的路径、状态、耗时、错误摘要、版本、素材索引和轨道时码及标签。不要把 SQLite 放在多机共享盘上。

## 单机启动

在源码根目录、Python 3.12 环境执行。协调端和节点安装 `python -m pip install -r scripts/backend-requirements.txt`，节点还要有原生产工具和渲染依赖。全部配置和运行目录放在源码库外。示例使用 PowerShell，文件保存为 UTF-8。

协调端的 `D:\剪辑配置\nodes.json` 定义项目归属。每个节点指定独立的环境变量名。

```json
{"win11":{"token_env":"NODE_WIN11_KEY","projects":["guangji"]}}
```

执行端的 `D:\剪辑配置\worker.json` 只列出允许远程调度的任务。已有 CLI 任务沿用原来的 root 和 task 即可复用结果。

```json
{"node":"win11","projects":{"guangji":{"root":"F:/剪辑运行","recipes":["F:/剪辑任务/01/task.json"]}}}
```

分别生成两条独立随机值，可使用 `python -c "import secrets; print(secrets.token_hex(32))"`。协调端环境设置 WORKBENCH_TOKEN 和 NODE_WIN11_KEY，调用端只需 WORKBENCH_TOKEN，Worker 环境的 WORKBENCH_NODE_TOKEN 取 NODE_WIN11_KEY 的值。不要把凭据写进任务或源码。各终端分别启动以下进程。

```powershell
python scripts/backend.py --state D:/剪辑调度 --nodes D:/剪辑配置/nodes.json
```

```powershell
python scripts/production_worker.py --config D:/剪辑配置/worker.json
```

默认使用本机 127.0.0.1:8765。不同机器可在调用端或执行端用已有 SSH 访问建立本地转发 `ssh -N -L 8765:127.0.0.1:8765 <协调端主机别名>`。两个入口均支持 `--port`。节点首次及每 30 秒重新读取已列出的任务文件，增删清单条目时重启 Worker。协调端 routes 变化时重启协调端。改分配前让原节点任务结束，取消不再需要的排队项。现场素材和缓存不会自动迁移。

## 首次使用

协调端 `GET /health` 检查存活，`GET /openapi.json` 是可直接使用的接口描述。业务接口使用 Bearer 凭据。以下示例从节点已发布的项目中精确选择任务名称。

```powershell
$base = "http://127.0.0.1:8765/api"
$headers = @{ Authorization = "Bearer $env:WORKBENCH_TOKEN" }
Invoke-RestMethod "$base/projects" -Headers $headers
$body = @{project="guangji"; name="第七批/医生甲/01"} | ConvertTo-Json
$task = Invoke-RestMethod "$base/tasks" -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
$job = Invoke-RestMethod "$base/tasks/$($task.id)/run" -Method Post -Headers $headers
Invoke-RestMethod "$base/jobs/$($job.id)" -Headers $headers
Invoke-RestMethod "$base/tasks/$($task.id)/artifacts" -Headers $headers
```

| 端点，前缀 /api | 行为 |
|---|---|
| GET /projects、/modules、/schema、/templates | 节点在线状态、可调度任务、模块关系、解析后参数规范、内置模板 |
| POST /tasks、GET /tasks、GET /tasks/{id} | 按项目和名称登记任务、列出、查看最近状态。重复登记返回相同 ID |
| POST /tasks/{id}/run、/resume、/rerun/{module} | 入队、续跑、指定重做。返回 202 及 job ID。相同请求重试可沿用唯一 Idempotency-Key，重复活动任务返回 409 |
| GET /tasks/{id}/jobs、/artifacts、/metrics | 历史、最近一次已完成步骤的产物、分模块耗时与复用次数。历史和统计可用 limit=1–200，默认 20 |
| GET /jobs/{id}、POST /jobs/{id}/cancel | 查看执行、取消尚未领取的任务。运行中不强制终止 |
| GET /jobs/{id}/events | SSE 事件 progress，按 id 递增，可带 Last-Event-ID 断线续读，终态关闭。浏览器使用支持 Authorization 的流式请求 |

同一期执行前核对排队时的计划摘要、外部样式文件和节点工作区。节点根目录或主机变化时，不会在新工作区把原任务标为中断。升级前先处理旧版本的运行中任务，旧记录缺少工作区绑定时不能自动恢复。计划或模块版本变更时任务失败，确认新配置已发布后再提交。实际媒体在执行时核对。系统不会替代人工签验，也不接受任意 shell 命令或任意读取节点文件的请求。

## 停机和恢复

- `--publish` 仅发布目录，`--once` 最多执行一项，适合首次核对。常规停机先等当前任务结束，再依次停止节点和协调端。
- 协调端重启会沿用原队列。Worker 每 10 秒发送执行心跳。节点超过 45 秒未联系会标记离线。断线期间以节点本地日志为准。
- 协调端保留未结任务，不按超时自动重派。确认原 Worker 及其子进程已停止后，在原节点、原配置执行 `python scripts/production_worker.py --config D:/剪辑配置/worker.json --recover`。能取到本地写锁时优先补发已落盘的结果，否则标为 interrupted。随后启动 Worker，再调用 resume。涉及外部生成时先核对服务端结果。
- 后端测试用 `python -B -m unittest scripts.tests.test_backend`，只连接临时本机端口。部署预演见 [受控部署](../scripts/README.md)，缓存说明见 [渲染复用](RENDER_CACHE.md)。
