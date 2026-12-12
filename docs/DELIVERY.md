# 单期交付登记

在仓库根目录运行。`--dst` 是批次目录内实际文件名；`--cut-id` 是本期在语义计划中的 `id` 或 `cut_id`，多期计划必须显式指定本期。路径可用批次目录相对路径或绝对路径。默认要求 cut_id 与清单期号一致。若计划使用 ep-01 而清单使用 01，先在对应 cut 中写入 `"episode": "01"`，再生成回执。

未完成时可保存进度，不传 `--reviewer`：

```powershell
python scripts\draft_compose.py ledger --batch-dir "F:\agent\广济医疗-医生IP-打标素材\批次A" --subject "医生" --episode "01" --dst "标题_打标.MP4" --set "edit=成果\01\口播\draft_content.json" "draft=成果\01\最终版\draft_content.json"
```

完成剪映实机播放、人工听审并复核回执后，登记当前验收：

```powershell
python scripts\verify_cut_semantics.py check-receipt "F:\计划\plan.json" "F:\计划\verify_receipt.json"
python scripts\draft_compose.py ledger --batch-dir "F:\agent\广济医疗-医生IP-打标素材\批次A" --subject "医生" --episode "01" --dst "标题_打标.MP4" --reviewer "验收人" --plan "F:\计划\plan.json" --receipt "F:\计划\verify_receipt.json" --cut-id "01"
```

`--reviewer` 必须同时提供 `--plan`、`--receipt`、`--cut-id`，且清单已有 `files.draft`。命令会重新核验当前计划、回执和逐期证据，确认 `cut_id` 唯一匹配，校验草稿结构与媒体存在，并记录草稿、媒体、语义文件的 SHA-256。失败时不写新验收；此前保存的进度仍在。

看板显示当前状态，也保留历史 `review`。旧格式签验显示“历史签验·待核验”；新签验后，素材或证据缺失、同名替换、草稿内容变化会使“已验收”降级，并列出失效路径。重新完成复核后再次运行登记命令。更换草稿路径或重新签验会把旧记录移入 `review_history`。看板首次读取素材或检测到文件元数据变化时计算摘要，后续刷新使用缓存；它不是代替剪映播放或听审的工具。
