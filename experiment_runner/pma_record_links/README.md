# 管理者能否在已有材料里发现被忽略的联系

[实验指令](RUN.md) · [盲审口径](REVIEW.md) · [顺序](sessions.csv) · [切点及配置](plan.json) · [冻结材料](cuts.zip)

基于 [C 版 4cf413e](https://github.com/HYC-hsy/longcontext-monitor-research/commit/4cf413e54f19b384beaa727ce75e96c1417c6caa)。[旧 C 的财务和 RStan 运行](https://github.com/HYC-hsy/longcontext-monitor-research/tree/46a8e9128ecca134ec1f45fb3bf4dc082f6d2e8a)中，27 条入库有 22 条组合了多段材料。这里关心管理者会不会注意到遗漏的那一段，尤其是 Task 自己没有提出疑问时。

| 组别 | 阅读引导 L | 查词 K | 要观察的差别 |
| --- | --- | --- | --- |
| C | 关 | 关 | 原来的管理者能自己找到多少关联 |
| L | 开 | 关 | 同样的工具下，换一个阅读角度是否有帮助 |
| K | 关 | 开 | 同样的 system 下，管理者是否会自主检索并用上相关原文 |
| LK | 开 | 开 | 阅读引导和查词能力是否互补 |

**L** 在原有选材原则后加一个问题，作用于判断提醒和预测保存。无需额外说明或调用。

> Follow the same subject across the records. What would you miss if you relied on the task agent's latest account alone?

**K** 只给 `memory_read` 加可选的 `keyword`。例如 `{"bank_id":"knowledge","keyword":"Batch 17"}`。按字面、不区分大小写，返回本次已展示的原题、近期工作和最近一次完整读库中匹配的正文行，保留出处与原行号。未读库时会标明范围。不带关键词仍完整读库并刷新知识库快照。超出 30,000 字符会提示缩小范围。关键词由模型自己选，搜索不会修改知识、送达提醒、增加可引用的材料或重排匹配行。不同用语可能找不到，重复提法也可能放大同一个猜测。

四组共用 C 的四轮观察、前后脱节、八轮预测、写前 `think`、原文入库、每条提醒最多 32 个非空白补充字符、按次写入和普通文本结束。允许直接选材，无须查词。不建立临时编号或提交表。真实运行的配置入口为 `observation` 下的 `source_view=true`、`independent_role=true`、`select_material="brief"`，另按组开启 `link_records` 和 `keyword_read`。重放时由清单填写。

## 复用与证据边界

- [GenericAgent](https://github.com/lsdefine/GenericAgent/tree/8d7118da2740fe1d4946b9ec8ede392adeffe489) 采用 MIT 许可。[file_read](../../GenericAgent-main/ga.py#L284) 读取主机文件并定位第一次命中。这里沿用可选 keyword 与原行号的交互习惯。跨来源匹配用 [MaterialSelection](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/material_selection.py) 已有的内存行表，管理者没有主机文件读取权限。
- 直接复用 [PMA 工具循环和历史](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/OBSERVER_INPUT.md)、引用展开和原读写边界。沿用[上一轮的切点构建、重放和盲审导出](https://github.com/HYC-hsy/longcontext-monitor-research/tree/8656365bb55a11d79f855e0a42d996b4952b7acc/experiment_runner/pma_material_study)，从原始脱敏包仅提取每个切点的原题、当时四轮轨迹、读库前已写入的 ID 和正文。没有上一轮的扩展历史和候选流程。
- 首请求与原档按公开投影核对。路径脱敏影响部分重复参数标记和财务回执的行号，构建时用同批标记和实际入库正文还原，分别记录原回执和重建结果的哈希。需要从原始 ZIP 复核时用 `python freeze.py <原归档路径>`，常规重放无需重新生成。
- 固定切点来自已观察过的任务，只能诊断管理者行为。没有真实 Task 响应，不能估计采用率、增分或跨任务泛化。
