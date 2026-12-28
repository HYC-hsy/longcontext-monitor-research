# 轨迹阅读视图的来源与边界

[GenericAgent](https://github.com/lsdefine/GenericAgent/tree/8d7118da2740fe1d4946b9ec8ede392adeffe489) 采用 MIT 许可。本项目的 [GA 适配器](../../../GenericAgent-main/ga_trajectory.py)记录已接受的公开回复、实际选中的动作、结果与未执行状态。[公共协议](../../../GenericAgent-main/task_trajectory.py)检查顺序、身份和回执。[入口](episode.py)仍先校验完整事件，再为管理者选择阅读视图。原始任务、Task 请求、调度、历史预算、工具与回执协议不变。终端导出器 [`_format_tool_use`](../../../GenericAgent-main/frontends/continue_cmd.py#L496) 会改写脚本换行，本视图保留原参数。

[上游 PMA](https://github.com/yifannnwu/proactive-memory-agent/tree/89e5c0d6aadfe531a1aee42fd290d48be89973dd) 采用 [Apache-2.0](vendor/pma_89e5c0d/LICENSE)。直接沿用仓内的 [MemoryEnabledTerminus2](vendor/pma_89e5c0d/src/memory_agent/memory_enabled_agent.py)、[管理者历史和回执处理](vendor/pma_89e5c0d/src/memory_agent/memory/read_context_predictive_memory_agent.py) 及其 [提醒工具循环](vendor/pma_89e5c0d/src/memory_agent/memory/reminder_tool_memory_agent.py)。[上游首轮和后续委托](https://github.com/yifannnwu/proactive-memory-agent/blob/89e5c0d6aadfe531a1aee42fd290d48be89973dd/src/memory_agent/memory/memory_agent.py#L298-L330)放在材料后。这里使用本项目已有的先判断提醒、再预测保存顺序。完整委托和 system 引用同一份步骤文本。

[紧凑视图](observer_view.py)按 [Sentry 的 render_trajectory](https://github.com/nuglifeleoji/Sentry/blob/c7b47e035c705a4d1d90a6d32f5ef62bd671051a/Sentry/detector.py#L116-L129) 改编，保留 [MIT 许可](vendor/sentry/LICENSE)。将单个动作和观测适配为同一回复中的多对调用和回执。只展示 GA 提供的公开文本，省去轮号，沿用来源视图的参数比对和提醒末尾核验。没有引入 Sentry 的判断器。[LivePlan 的轨迹格式](https://github.com/Intelligent-CAT-Lab/Agent-Planner/blob/3c72ab7a965e3189123f7721e7cf8dfbd9a67ccb/plan_refiner/formatters.py#L17-L52) 固定使用 bash 且截短长输出，未引入。

紧凑视图适用本项目固定原题、后续由框架续接的公共协议。多条输入、未接受输出、无法匹配的动作、顺序不兼容的块会整步保留来源视图。单个混合输入中若另外包含人工补充要求，现有协议没有独立来源标记，不能直接把这种会话视为已覆盖。旧提醒正文、框架便签和重复输入可能携带有用信息，须对照来源视图观察有无遗漏。
