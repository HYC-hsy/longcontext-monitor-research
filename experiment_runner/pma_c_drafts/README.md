# 旧 C 的待发提醒实验

[运行指令](RUN.md) · [盲审口径](REVIEW.md) · [冻结清单](plan.json) · [串行顺序](sessions.csv) · [六个切点](cuts.zip)

管理者在登记提醒后常常还会保存材料。想知道看见新材料时，它能否修正一条欠妥的提醒，同时保住有用的部分。

|组别|管理者能做什么|读库和入库成功时看到什么|
|---|---|---|
|旧 C|`send_reminder` 按次追加|旧 C 回执|
|A · `edit`|`draft_reminder` 新增、原位修改、撤回|旧 C 回执|
|B · `review`|与 A 相同|还有待发稿时，附上当前稿。保存成功还会展示刚存入的原文|

三组共享[旧 C](https://github.com/HYC-hsy/longcontext-monitor-research/commit/4cf413e54f19b384beaa727ce75e96c1417c6caa)的整库阅读、来源、前后脱节判断标准、八轮预测、纯引用保存和每条提醒最多 32 个非空白附注字符。A 和 B 的角色、系统提示、动态工具定义相同。第一步补充的目标是

> If you were writing the reminder now, what would you put in front of the task agent? As you read and save material, keep the draft you would send now.

管理者仍使用四个工具。保持原来的读库指引。首次起草、另起一条和保存仍需独立 `think`。编号由回执给出，仅在本次唤醒有效。

```text
draft_reminder(content="{{file:task:1:2}}")
draft_reminder(id=1, content="{{file:task:1:2}} {{file:knowledge.md:2:3}}")
draft_reminder(id=1, content="")
```

第二、三行分别是原位改稿和撤回。两者可直接调用。漏传正文、空白字符、无效编号、非法引用和超限替换均不会删除原稿。工具回执列出展开后的有效稿件，撤回后其余编号保持不变。B 的 `saved_content` 和 `pending_reminders` 是独立字段，不能当作新的引用来源。只有读取了更新后的库才能引用库中新行。

沿用旧 C 唤醒内的队列和 30,000 字符额度。已保存的内容和有效草稿计入额度，旧稿仅留在审计历史。正常结束时只合并有效稿件，保留顺序，去掉草稿编号。异常中止不投递，已成功写入的知识保留。没有强制复审、额外确认或新的交付工具。

## 两个待检验的问题

**固定初稿，位置 1–42。** 控制起草质量。7 个现场各做 3 对 A/B。使用[上一轮解盲材料](https://github.com/HYC-hsy/longcontext-monitor-research/commit/9058a12b685d15a76a4d14cd8b809bf460503f61)中成功的正文参数，重建初稿和接下来一次成功保存或读库。原样核对展开正文的哈希。`plan.json` 的 `session`、`at` 指上一轮的场次和调用序号。

|旧盲号|切点|带入的提醒|最后一次预置操作|
|---|---|---|---|
|06|财务 W32|两条|保存 CSV 和票据材料|
|07|财务 W32|一条|保存金额相关材料|
|13|财务 W40|一条|读整库|
|19|RStan W28|一条|保存提取代码和结果|
|05|RStan W36|一条|保存便签和输出材料|
|24|RStan W12|两条|保存脚本|
|62|RStan W12|一条|保存数据。后来的第二条提醒不带入|

这是控制初稿的重建。先整库读取，再经正常工具循环逐条建立初稿，最后回放指定操作。前置 `think` 用两组相同的简短占位文本。去掉原先的搜索、失败调用、模型解释和之后的行为。13 号的后读在这里是再次读整库，不能解释成首次得知这些材料。模型从该回执之后开始自由行动。A/B 传给模型的首请求只允许最后一条回执中的回显字段不同。B 同时改变了保存正文和草稿的可见性，无法分离两者各自的作用。

**自然唤醒，位置 43–96。** 在[原始旧 C 运行](https://github.com/HYC-hsy/longcontext-monitor-research/commit/46a8e9128ecca134ec1f45fb3bf4dc082f6d2e8a)的 6 个切点上，旧 C、A、B 各跑 3 次，轮换顺序。只给原题、当次四轮材料和当时已有的库。模型从第一条回复就自由选择，允许不读、不提醒、不保存。不将早期实验写入带入晚期实验。与旧 C 对照时包括工具、用法提示和编辑权限的整体变化。

## 复用和证据

直接使用仓内 [MaterialSelection](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/material_selection.py)、MarkdownBank、原管理者循环、[隔离重放](../pma_observation_study_20261228/replay.py)及生产出站审计。[前次冻结工具](https://github.com/HYC-hsy/longcontext-monitor-research/blob/8e5fa0b07b12101c8ec22863faedcd793e8fd2a5/experiment_runner/pma_c_evidence_reading/freeze.py)已生成本目录随附的同一份公开切点。财务 W32 的公开读库日志含路径遮盖，冻结时依据当时成功写入的正文恢复了行号。清单分别列出公开值与重建值。无需拉取旧实验分支、安装搜索工具或读取私有原始日志。

生产侧仍用 `observation` 配置 `source_view=true`、`independent_role=true`、`select_material="brief"`。不设 `reminder_drafts` 保留旧 C。A、B 的唯一不同配置由清单绑定，实验线程不需要手动切换。
