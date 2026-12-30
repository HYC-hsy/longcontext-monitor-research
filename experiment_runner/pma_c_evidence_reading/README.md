# 从旧 C 分开检验找对照与自主阅读

[启动指令](RUN.md) · [评分口径](REVIEW.md) · [切点和开关](plan.json) · [顺序](sessions.csv) · [冻结材料](cuts.zip)

基线是 [旧 C 的实际运行代码](https://github.com/HYC-hsy/longcontext-monitor-research/commit/4cf413e54f19b384beaa727ce75e96c1417c6caa)。实验要区分两个问题。给管理者一个回查的理由，能否让它发现 Task 漏掉的事实？允许它自己缩小阅读范围，能否进一步改善最终选材？

| 组别 | 第一步如何判断 | `memory_read` |
| --- | --- | --- |
| C | 旧 C，较早的信息是否已被考虑 | 原样读全库 |
| C1 | 找原始记录对照 Task 正在依据的判断 | 原样读全库 |
| C2 | 旧 C | 自选整库、查词、按行阅读，可连续调用 |
| C3 | 同 C1 | 同 C2 |

### 两项改动

`seek_comparison` 只替换第一步里的判断问题。提示中的原文为

> Look back over the newly observed work. What earlier information matters now?
> Find an original record to check the judgment the task agent is acting on. Given its current understanding, does what actually happened earlier make sense?

`explore_records` 替换原有读全库指令和 `memory_read` 参数。改为让管理者自行选择查阅内容，查询次数和关键词均不预设。工具、提示共用同一个开关，评估时二者一并计入阅读方式的变化。

- `{"source":"knowledge.md"}` 返回旧 C 的完整读库视图。
- `{"keyword":"Batch 17"}` 跨原题、本次四轮材料和当下知识库按字面查找，忽略大小写。保留命中前后三行、来源和原行号。
- `{"source":"knowledge.md","start":18,"count":5}` 读第 18 到 22 行，也可指定 `task` 或本次轨迹中已有的来源编号。部分读取超出 30,000 字符时，回执会要求缩小范围。

提醒可组合本次唤醒多次读到的库行。未读的行需要先查阅，工具拒绝时会给相应范围。原题和本次工作沿用原引用权限。没有开放任意路径或历史轨迹查询。历史中没有进入知识库的原文，无法靠这个工具找回。

四组均沿用四轮唤醒、八轮预测、写前 `think`、纯引用保存、每条提醒最多补充 32 个非空白字符、条件软提示与回执续接。复用同一个循环和四个工具。生产入口配置为 `observation` 下的 `source_view=true`、`independent_role=true`、`select_material="brief"`，按组加上述开关。重放自动从清单取值。

### 复用边界

- [GenericAgent 的 file_read](https://github.com/lsdefine/GenericAgent/blob/8d7118da2740fe1d4946b9ec8ede392adeffe489/ga.py#L244-L281)（MIT）对主机路径执行打开、搜索和缺失路径建议。[仓内对应函数](../../GenericAgent-main/ga.py#L284)也有此行为。管理者只读内存中的授权材料，沿用其起始行和行数约定，直接复用旧 C 的 [MaterialSelection 行表、范围引用和来源恢复](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/material_selection.py)，不加载 GA 的文件系统和执行环境。
- [Pi 的 grep](https://github.com/earendil-works/pi/blob/d5c6ac060b2949b62a0ff274da7e27fb10ed0cbb/packages/coding-agent/src/core/tools/grep.ts#L198-L221) 与 [read](https://github.com/earendil-works/pi/blob/d5c6ac060b2949b62a0ff274da7e27fb10ed0cbb/packages/coding-agent/src/core/tools/read.ts#L320-L350)（MIT）。搜索直接调用同一引擎 ripgrep，以标准输入传可见材料，按返回行号还原来源。范围回执沿用下一行续读方式。运行时无需 Pi 或 Node。
- [原重放框架](../pma_observation_study_20261228/replay.py)负责隔离执行与记录，沿用[既有冻结、顺序和盲审脚本](https://github.com/HYC-hsy/longcontext-monitor-research/tree/c08bb07d2e3e4920dbf20fba5ee75f4d4b81bd7e/experiment_runner/pma_record_links)。没有合入其他候选的实现。

### 证据和验证范围

[旧 C 公开归档](https://github.com/HYC-hsy/longcontext-monitor-research/blob/46a8e9128ecca134ec1f45fb3bf4dc082f6d2e8a/PMA_FOUR_SELECTION_COMPLETE.zip)中财务 W32、W40 和 RStan W12、W20、W28、W36 各自独立。只取当次首请求之前的原题、本批工作和此前成功写入的条目。重建时用原公开请求核对重复参数标记，用入库正文核对财务回执中受路径脱敏影响的行号。`plan.json` 分列公开和重建读库哈希。复核来源可在独立目录中用 `freeze.py` 传入原 ZIP 路径，常规实验直接使用随附切点。

本地离线回归通过 544 项测试和 50 个子测试。用六个库的首、中、末段核对 GA 读行结果，18 处一致。用模拟响应走完 72 个位置，510 次请求经适配器序列化并通过出站核对，含 36 次故意传错来源后的恢复。模型调用为零。该检查只验证流程可执行，实际是否查到并正确使用材料要等盲审。
