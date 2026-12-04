# 广济视频生产脚本

从仓库根目录运行以下命令。脚本使用 Python 3 标准库，路径示例采用 Windows 写法。

## 定位与入库

```bat
python scripts\batch_intake.py locate --batch 第七批 --search-roots E:\广济医疗-医生IP-原素材
python scripts\batch_intake.py intake --source E:\广济医疗-医生IP-原素材\第七批 --work-dir F:\工作副本\第七批 --fix-docx --transcode-dir F:\转码\第七批
```

`--search-roots` 接受逗号分隔的目录。入库复制源目录第一层视频和 Word 文档，返回 JSON 摘要，首次创建空的交付清单。`--fix-docx` 在副本中修复短标题，保留原始文档备份。探测和转码可分别用 `--ffprobe`、`--ffmpeg` 指定程序。

## 草稿校验、回填与登记

```bat
python scripts\draft_compose.py verify-draft F:\草稿\初剪\draft_content.json --json
python scripts\draft_compose.py overlay --draft F:\草稿\初剪\draft_content.json --clips F:\分镜\clips.json --out F:\草稿\终稿
python scripts\draft_compose.py ledger --batch-dir F:\工作副本\第七批 --subject 就诊准备 --episode 01 --dst 01_打标.mp4 --set files.draft=F:\草稿\终稿\draft_content.json --add-shot F:\分镜\镜01.mp4
```

`verify-draft` 按实际时间校验视频接龙，轨道数组可以乱序。主时间线从 0 开始，轨内片段和相邻接龙轨之间都不能有空隙或重叠。视频片段的 `target_timerange.start`、`target_timerange.duration` 和顶层 `duration` 均须为 JSON 整数，单位为微秒。起点须非负，片段时长须为正，顶层时长须等于主时间线终点。

按工作台操作规范，`verify-draft` 面向**未加密的生成侧母稿**执行；脚本本身校验传入文件的内容，不检查草稿来源，也不读取 `draft_info.json`。剪映打开并保存过草稿后，`draft_content.json` 会被加密（明文 JSON 变成加密串），此时 `verify-draft` 和 `ledger --reviewer` 报 `草稿不是未加密 JSON：<路径>`（退出码 1）是按设计的行为，不代表草稿损坏；草稿箱侧只按规范核对明文 `draft_info.json` 的轨道数与总时长。需要完整明文复核或重新登记时，**先确认剪映已完全退出并备份 `root_meta_info.json`**，再按以下 4 步恢复：
1. 将已被剪映加密接管的同名旧稿目录移到备份位置，腾出原目录；
2. 打开对应剪映草稿箱索引 `root_meta_info.json`（确认已备份），在 `all_draft_store` 中核对 `draft_fold_path` 或备份草稿的 `draft_id`，只清理与本次旧稿匹配的条目（保留其他同名草稿）；
3. 按原交付方式重新生成明文新稿（单期在 Skill 目录跑 `"%PY%" 脚本_win/pipeline.py finalize "<原工作目录>" jianying`，多期在剪辑工作台目录跑 `"%PY%" 工具/合并草稿.py "<原日期文件夹>" --only "<原各期名称，按原顺序用英文逗号分隔>"`）；
4. 两个入口验收后会自动登记并写入工作台交付记录。若索引中仍有其他同名草稿导致登记冲突，可将明文新稿目录改为未占用的名称（如原名加「_恢复版」）、同步更新新稿 `draft_meta_info.json` 中的 `draft_name`、`draft_fold_path`、`draft_json_file`，再在 Skill 目录用 `"%PY%" 脚本/p4j_登记草稿箱.py "<实际生成的新草稿目录>" --root-meta "<索引路径>"` 补登。注意：改名手动补登仅恢复剪映草稿箱索引登记，不会自动更新单期验收报告路径或补写多期 `合并交付.json` 标记；如需工作台同时判为已交付，应在消除同名冲突后重跑第 3 步入口，或手动同步交付记录（单期更新验收报告的 `draft_path`；多期须在每个参与合并期的 `合并交付.json` 中同时更新 `draft_path` 和 `draft_name`，若有任一期缺少该标记则须按第 3 步重跑合并入口由脚本生成）。

口径与 `剪辑工作台\说明书\工序与闸口.md` 的「`verify-draft` 的验收对象」一节一致。

`overlay` 会在生成的视频轨上写入 `"draft_compose_source": "overlay"`，使用 `--track-name` 自定义轨名时也会写入。带此标记的轨道，以及 `name` 或 `id` 为 `空镜` 或 `overlay`（忽略大小写）的既有轨道，都按空镜校验。每个空镜片段都须被主时间线的实际片段完整覆盖，越界会报错。

其他视频轨只有在全部片段静音，且每段都被层级严格更低的视频轨完整覆盖时，才按叠加轨处理。比较层级时取高层轨的最小值和低层轨的最大值，缺省的 `render_index` 为 0。叠加轨和字幕轨不计入总时长。视频和音频轨均校验素材路径及绑定。

`verify-draft --base-dir` 可指定相对素材路径的基准。退出剪映后执行回填，输出目录须全新。`clips.json` 示例为 `[{"path":"镜01.mp4","start_sec":3.5,"duration_sec":5.0,"label":"镜01"}]`，相对路径以清单所在目录为准。实际播放验收后，将 `--reviewer 姓名` 加到登记命令，脚本核验最终草稿并登记对应文件的 SHA-256。

## 受控部署

```sh
python3 scripts/deploy_to_win11.py --dry-run
python3 scripts/deploy_to_win11.py --ssh-config ../office-agent-setup/ssh_config --host office-win11 --remote-root F:/agent
```

默认要求 Git 工作区干净。`--allow-dirty` 允许使用已跟踪文件的工作副本，未跟踪文件须先纳入版本管理才会进入发版清单。`--dry-run` 在本地列出文件和目标。正式执行通过 SSH 传输 tar，先将目标上所有待替换文件备份至 `_backup/sync-<UTC时间>-<提交号>/`，再逐文件更新。部署中断时可根据清单与备份核对已更新文件。
