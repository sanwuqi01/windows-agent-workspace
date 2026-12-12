# 广济视频生产脚本

从仓库根目录运行以下命令。脚本使用 Python 3 标准库，路径示例采用 Windows 写法。

需要安排多个步骤时，先看[生产调度](../docs/PRODUCTION.md)和[模板方案](../docs/PRESETS.md)。以下单项命令可独立使用。

## 定位与入库

```bat
python scripts\batch_intake.py locate --batch 第七批 --search-roots E:\广济医疗-医生IP-原素材
python scripts\batch_intake.py intake --source E:\广济医疗-医生IP-原素材\第七批 --work-dir F:\工作副本\第七批 --fix-docx --transcode-dir F:\转码\第七批
```

`--search-roots` 接受逗号分隔的目录。入库复制源目录第一层视频和 Word 文档，返回 JSON 摘要，首次创建空的交付清单。`--fix-docx` 在副本中修复短标题，保留原始文档备份。探测和转码可分别用 `--ffprobe`、`--ffmpeg` 指定程序。

## 粗剪前审计转写

以下两项质检在 macOS 与 Win 11 使用 Python 3.10+ 标准库，直接读取已有的识别和字幕文件。macOS 可将示例中的 `python` 换成 `python3`，路径分隔符换成 `/`。

```bat
python scripts\asr_audit.py whisper.json --glossary medical_terms.json --out audit_report.json
python scripts\asr_audit.py whisper.srt --max-run-gap 5.0 --out audit_report.json
```

输入为 Whisper JSON 的 `segments: [{start, end, text}]` 或 SRT。SRT 时间行允许空白和 `X1:10 X2:20 Y1:30 Y2:40` 形式的位置坐标，坐标名忽略大小写。小时数须为 2–6 位。时间行多余的箭头或非坐标内容，以及正文中形似时码行的箭头，会触发退出码 2。「用药 --> 复查」这类正文可正常读取。Whisper JSON 可提供总时长 `duration`（秒），缺省时取最晚一段的结束时间。

报告的 `hallucinations.A/B/C` 分别列出语气字循环、首尾引流或字幕组污染、重复句循环。B 类按字幕段开始时间检查首尾各 60 秒内的明确短语和语境，包括「请订阅我的频道」「转发一下这个视频」和字幕制作署名。医疗收件人紧跟「转发……视频」且分句没有引流指令时放行，例如「就诊前请转发这个视频给医生，方便评估步态」。单独订阅复诊提醒可正常通过。A/C 类按整数微秒比较间隔，超过 `--max-run-gap` 才断开，默认 5.0 秒。A 类与单字孤儿卡都在清理标点和空白后判断。

可选专名表格式为 `{"心访颤动":"心房颤动"}`。报告的 `warnings.orphans` 记录单字卡和前后字幕，便于判断并到前卡 `merge`、并到后卡 `next` 或移除漏字 `leak`。`warnings.glossary` 按段记录错词、建议正词和命中次数。人工确认后在粗剪计划中处理。

三类幻觉全空时 `pass=true`，退出码为 0。发现幻觉时正常写出 `pass=false` 的报告，退出码为 2。`--allow-warnings` 可让该次命令退出 0，报告仍记录失败，供人工排查。

## 粗剪后核验语义和字幕

```bat
python scripts\verify_cut_semantics.py verify plan.json primary.srt --asr-secondary secondary.txt --captions-json captions_plan.json --out verify_receipt.json
python scripts\verify_cut_semantics.py check-receipt plan.json verify_receipt.json
```

`plan.json` 示例为 `{"cuts":[{"id":"ep-01","must_present":["按时复查"],"must_absent":["这一句删掉"],"asr_primary":"ep-01.srt","asr_secondary":"ep-01_secondary.txt","captions_json":"ep-01_captions.json"}]}`。每条粗剪必须提供主识别，副识别和字幕可逐期省略。计划里的相对路径以计划所在目录为基准。主识别全部在计划中绑定时，可直接执行 `verify plan.json --out verify_receipt.json`。

命令行也可按 `cuts[]` 顺序为每个角色提供一整组文件，例如 `verify plan.json ep-01.srt ep-02.srt --asr-secondary ep-01_secondary.txt ep-02_secondary.txt`。同一期同一角色同时从计划和命令行提供路径时，两者须解析到同一真实路径。多期证据须在计划中逐期绑定，或由每期提供 `id` 或 `cut_id`，并让未绑定证据的传入文件名或真实目标文件名明确包含所属期标识。匹配忽略大小写，检查去掉最后一个扩展名的整个文件名或其中由非字母数字字符分隔的标识。任一文件名命中其他期，或未绑定的多期证据归属不明，均退出 2。单期可省略标识。同一期主副识别、不同期的任意角色须使用独立文件。脚本按设备号与 inode 识别硬链接、软链接和路径别名，发现复用时退出 2。两个质检命令省略 `--out` 时将 JSON 写到标准输出。

必留句在所有提供的识别中均缺失才拦截。双识别只有一套听到时，回执登记 `notes` 和 `disagreements`，请人工复听。必删句被任意识别听到即拦截。转写审计、识别证据和计划短语共用归一化规则，清理 SRT 内联样式标签、Unicode 控制字符、格式字符、变体选择符和普通标点，统一全角与组合字符写法。保留数值中的正负号、小数点、范围符、分数线和比例冒号。普通标点或空白分隔两个数值时保留一个空格，例如「请看图3。1.5毫克」归一化为「请看图3 1.5毫克」。数字或小数点开头、数字结尾的短语须满足相应的数值边界，因此 `2片` 匹配不了 `1/2片`。任一已提供的识别归一化后为空时记入 `fails`。

`max_gap_s` 默认 0.8 秒，可在计划顶层配置或由单期覆盖。SRT 中归一化后为空的 cue 跳过，其余 cue 按整数微秒计算覆盖间隔。空档超过该阈值时断开短语匹配，超过该阈值加 0.1 秒时同时提示人工复听。SRT 跨 cue 支持前导小数点（`1` + `.5`）和范围符（`1` + `-2` 或 `1–` + `2`）续接。前句末尾的 `3.` 或 `3．` 遇到下一 cue 的数字时保留边界，避免把图号和剂量误拼成一个数值。TXT 按全文核对短语。

字幕沿用对谈粗剪 `captions_plan.json` 结构。示例为 `{"segments_tl":[{"tl_in_f":0,"tl_out_f":120}],"normal":[{"si":0,"sf":0,"ef":120,"text":"按时复查"}]}`。提供字幕证据时，`segments_tl` 须非空，`normal` 中至少有一张卡的可见宽度大于 0。仅含空白、控制字符、格式字符或变体选择符的卡片宽度为 0。`si` 是从 0 开始的视频段索引，每张卡须满足 `tl_in_f <= sf < ef <= tl_out_f`。字幕组合字符按可见字形计宽，韩文字母组合、ZWJ emoji 和键帽各计 1。全角和东亚宽度不定的字形按 1 计，半角按 0.5 计。`caption_hard_limit` 默认为 13，可在计划顶层配置或由单期覆盖。

回执记录 `schema_version=2`、`pass`、`fails`、`notes`、`disagreements`、`timestamp_utc` 与计划文件原始字节的 `plan_sha256`。`cuts[]` 逐期记录从 0 开始的 `cut_index` 和 `cut_id`，以及 `primary_path`、`primary_sha256`、`secondary_path`、`secondary_sha256`、`captions_path`、`captions_sha256`。路径为绝对路径，哈希来自本次实际读取的原始字节，未提供的可选字段值为 `null`。两条子命令通过时退出 0，核验失败时退出 1，输入无效时退出 2。

`check-receipt` 要求版本为 2、`pass` 为 JSON 布尔值 `true`、计划 SHA-256 相符，且 `cuts[]` 非空、期数一致、各期都有主识别路径和哈希。每期须显式记录整数 `cut_index`，值等于该条目从 0 开始的位置。`cut_id` 须显式记录，类型和值都与计划解析出的标识相同，未声明标识时为 `null`。它复核证据归属及计划声明的逐期绑定，再实时读取磁盘上每期的主识别、副识别和字幕证据，重算原始字节的 SHA-256。旧版回执、期号缺失或不符、证据缺失、绑定冲突或哈希变化均返回 1，须重新执行 `verify`。人工复听按工作台要求另行登记。

## Step ⑥ 统一合轨（默认入口）

完整多轨合轨默认使用 `scripts\pipeline_compose.py`，在内存中一次性按层序完成 `AI空镜(10000)` → `章节进度条(11000)` → `医生人名条(11200)` → `混元图标(11500)` → `纯文字排版(12000)` → `音效轨` → `repair-editable` → `clean-subtitles` → 可选 `--pack`，并通过暂存目录校验后原子发布新草稿。单层重跑或排障仍可使用各模块独立 CLI 及下方 `draft_compose.py` 子命令。

```bat
python scripts\pipeline_compose.py --draft F:\草稿\初剪\draft_content.json --out-dir F:\交付\医生科普01 ^
  --empty-shots F:\分镜\empty_shots.json ^
  --chapter-bar F:\分镜\chapter_bar.json ^
  --namebar-manifest F:\人名条\namebar_manifest.json --namebar-avoid-out F:\人名条\avoid_ranges.json ^
  --icon-placements F:\图标\icon_placements.json --icon-cache-dir F:\图标\cache --icon-shared-cache F:\图标\shared ^
  --kinetic-clips F:\文字排版\kinetic_manifest.json ^
  --kinetic-manifest F:\文字排版\kinetic_manifest.json ^
  --pack
```

- **可选叠加层**：`--empty-shots`、`--chapter-bar`、`--kinetic-clips` 均可选；省略或传入空数组 `[]`（`--kinetic-clips` 也支持 `clips: []` 的 `kinetic_manifest.json`）时自动跳过该层，无需占位文件。
- **直接读取 `kinetic_manifest.json`**：`--kinetic-clips` 除兼容传统 `clips.json` 数组（`start_sec`/`duration_sec`）外，可直接传入 `render_kinetic.mjs` 生成的 `kinetic_manifest.json`（自动转换 `clips[]` 中的 `start_s`/`duration_s`）；需要同步注入音效轨时再配合 `--kinetic-manifest`（可选 `--sfx-root`）。
- **人名条与图标参数**：`--namebar-manifest` 可配 `--namebar-avoid-out <路径.json>` 导出人名条避让区间供 `hunyuan-icon-gen` 规划使用；图标支持 `--icon-placements`、`--icon-cache-dir`、`--icon-shared-cache`、`--icon-auto-generate`、`--icon-endpoint`、`--icon-token`、`--icon-config`、`--icon-workers`（默认 `4`）与调试项 `--allow-draft-track-overlap`。
- **字幕样式（与 `pack-draft` 默认一致）**：默认清理字幕逗号并统一思源宋体 Bold 字体与标准投影；可用 `--subtitle-font <路径>`（传空串跳过字体）和 `--no-subtitle-style` 调整或关闭。
- **打包与进程控制**：`--pack` 将全部引用媒体分类复制到新目录 `Resources/` 并同步 `draft_meta_info.json` 与 `draft_info.json`；可用 `--copy-workers`（默认 `4`，机械硬盘可设为 `1`）控制复制并发，`--skip-process-check` 在外部暂存目录场景跳过剪映进程检查。

## 草稿校验、回填与登记

```bat
python scripts\draft_compose.py verify-draft F:\草稿\初剪\draft_content.json --json
python scripts\draft_compose.py overlay --draft F:\草稿\初剪\draft_content.json --clips F:\分镜\clips.json --render-index 10000 --out F:\草稿\终稿
python scripts\draft_compose.py repair-editable F:\草稿\终稿\draft_content.json
python scripts\draft_compose.py clean-subtitles F:\草稿\终稿\draft_content.json
python scripts\draft_compose.py pack-draft F:\草稿\终稿\draft_content.json --out-dir F:\交付\医生科普01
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

`verify-draft --base-dir` 可指定相对素材路径的基准。退出剪映后执行回填，输出目录须全新。`clips.json` 示例为 `[{"path":"镜01.mp4","start_sec":3.5,"duration_sec":5.0,"label":"镜01"}]`，相对路径以清单所在目录为准。实际播放与听审后，按[交付登记](../docs/DELIVERY.md)同时提供 `--reviewer`、`--plan`、`--receipt` 和 `--cut-id`。单项回填时如检测到同名同层的工具轨，请从口播母稿重建。

`overlay` 为新素材和片段写入原生编辑字段。`repair-editable` 补齐已有草稿的缺项，包括本地素材默认 `check_flag=63487`、裁剪、缩放、关键帧和颜色设置。已有自定义值保留，每个视频片段绑定独立的变速素材。`fixed_material_flags` 和 `fixed_segment_fields` 按有补项的素材和片段计数，重复修复时各项修复计数归零。

`clean-subtitles` 逐行移除首尾逗号、顿号、句号和空格，把行中逗号替换为空格并压缩连续空格。剪映字幕 JSON 中的 `styles[].range` 按字符重算，越界端点收回到文本范围内，空区间剔除。返回改动的字幕条数、移除或替换的逗号数和草稿 SHA-256。`repair-editable` 和 `clean-subtitles` 均支持 `--out <路径>`，省略时原子更新原文件。

`pack-draft` 要求源明文草稿通过 `verify-draft`，目标为源目录外尚未创建的目录。它复制轨道引用的视频和音频到 `Resources` 下的口播、AI 空镜、纯文字排版、混元图标、章节进度条、人名条、音效和其他素材目录。多处引用同一源文件时复用一份副本，跨类别引用按目录编号优先。同类同名文件用序号区分。草稿中的素材路径指向目标目录内的绝对路径，因此打包时请指定最终使用位置。已有的 `draft_meta_info.json` 会同步打包后的资源信息。

打包默认修复编辑字段、清理字幕并同步与 `draft_content.json` 字节一致的 `draft_info.json`。可用 `--no-repair-editable`、`--no-clean-subtitles` 或 `--no-sync-draft-info` 分别关闭。工程校验通过后返回分类文件数 `files_by_category`、素材总字节数 `total_bytes`、字幕和修复统计，以及草稿 SHA-256。

## 受控部署

```sh
python3 scripts/deploy_to_win11.py --dry-run
python3 scripts/deploy_to_win11.py --ssh-config ../office-agent-setup/ssh_config --host office-win11 --remote-root F:/agent
```

默认要求 Git 工作区干净。`--allow-dirty` 允许使用已跟踪文件的工作副本，未跟踪文件须先纳入版本管理才会进入发版清单。`--dry-run` 在本地列出文件和目标。正式执行通过 SSH 传输 tar，先将目标上所有待替换文件备份至 `_backup/sync-<UTC时间>-<提交号>/`，再逐文件更新。部署中断时可根据清单与备份核对已更新文件。


发布预演中的 `omitted` 列出未跟踪的受管源码，非空时正式发布会停止。`retired_candidates` 只提示可能退役的受管文件，不自动删除生产机文件。首次默认与本地 HEAD 比对。正式发布可用 `--save-manifest <仓库外新文件.json>` 在成功后记录实际文件清单，下次用 `--previous-manifest <上次清单.json>` 比对同主机同目录。
