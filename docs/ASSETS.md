# 素材索引与制作成本

一次生产运行全部生成后，素材索引读取该次运行的清单和合轨结果。每个文件的 SHA-256 对应一个素材 ID，同一文件可有多条跨期使用记录。数据库沿用工作区的 `production.sqlite3`，媒体留在对应的业务目录。旧工作区可在下一次成功运行后建立索引。

| 类别 | 登记依据 |
| --- | --- |
| `shot`、`chapter` | 空镜和章节条 clips 清单 |
| `namebar`、`motion`、`sfx` | 人名条、重点词动效和文字动效音效的生产清单 |
| `icon` | 合轨草稿实际挂载的混元图标轨，补充落点标签和可查的打包前路径 |
| `cover` | 登记步骤采用的封面文件 |

素材记录保留本期时码、标签、风格、生成或提供来源、引用路径和可取得的原始路径。检索和看板查询只读 SQLite。索引复用生产步骤已计算的文件哈希，并在文件元数据变化时重新计算。一个任务内多次使用同一 SHA 的素材，各次使用仍可在历史里查询。

若要重新登记已有的成功运行，执行 `python scripts\asset_library.py --root "F:\项目状态" index --task "2026-12-12-01"`。默认重建最近一次成功运行，加 `--run-id` 可指定历史运行。媒体和清单需要与该次运行的证据一致。

## 检索、审核和带入下一期

以下命令使用与 `production.py` 相同的工作区根目录。

```bat
python scripts\asset_library.py --root "F:\项目状态" list --category shot --query "心脏"
python scripts\asset_library.py --root "F:\项目状态" history 12
python scripts\asset_library.py --root "F:\项目状态" annotate 12 --tag "心脏" --tag "器官机制" --style medical3d
python scripts\asset_library.py --root "F:\项目状态" review 12 --status reusable --reviewer "审核人" --note "可用于通用心脏机制"
python scripts\asset_library.py --root "F:\项目状态" select 12
python scripts\asset_library.py --root "F:\项目状态" export 12 17 > "F:\本期\素材选用.json"
```

素材初始为 `pending`。人工核对后可登记 `reusable`，也可用 `blocked` 撤回复用。复用审核独立于每期草稿的播放与听审。标记可复用和按 ID 选用时都会重新读取素材并比对 SHA-256。优先校验原始路径，失败时尝试该 ID 已登记的其他副本。导出任一 ID 校验失败时，命令返回错误。

把 `select` 或 `export` 输出的 `path` 填入新一期对应模块的配置，并按本期文稿和时码重新安排落点。例如空镜填入 `clips.json` 的 `path`，同时填写本期的 `start_sec`、`duration_sec`，按现有 `shots` 流程合轨。导出里的 `timing` 是素材以往的使用时码。

## 成本与统计

根据实际账单逐笔记录，同一任务的账单标识可以原样重试。可用 `--run-id` 或 `--asset-id` 关联运行或素材。失败运行已产生的费用也可按账单登记。

```bat
python scripts\asset_library.py --root "F:\项目状态" cost --task "2026-12-12-01" --reference "cloud-invoice-123" --source "混元" --amount 1.25 --currency CNY
python scripts\asset_library.py --root "F:\项目状态" costs --task "2026-12-12-01"
python scripts\asset_library.py --root "F:\项目状态" stats --task "2026-12-12-01"
python scripts\asset_library.py --root "F:\项目状态" stats
```

单期统计显示最近一次完成索引的素材和该任务累计的账单费用。全库统计包含历史使用记录。逻辑字节数按索引路径和 SHA 去重，唯一字节数按 SHA 去重，反映索引中媒体的体积。复用次数涵盖生产步骤缓存命中以及再次引用已登记的同路径、同内容素材。独立生成的同内容副本共享 ID。账单金额按币种分别累加，以十进制字符串展示。
