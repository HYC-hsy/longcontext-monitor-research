# 每次呈现或保存前独立 think：实验交接

## 基线与范围

- 基线：`966223de3397d2819b3a7ce54d4e7a23c8c8c0ac`，对应最新可核实运行归档 `d70ff91a8076c709edcb54d0e8545633a2923c46` 的 execution SHA；不是仓库较旧的默认 main。
- 交付分支：`experiment/pma-think-buffer-20261205`。运行前记录拉取后的完整 commit SHA。
- 目标：在每次生成提醒或知识条目前提供独立的思考轮，不以读库后的一次 think 覆盖整次唤醒。
- 本次只实现与离线验证，不调用真实模型，不运行完整 Task、Harbor 或原生评价。工程通过不代表提醒或知识内容已经更准确。

## 提示词与行为

原角色、两个步骤（前后脱节、八轮预测）及条件选材说明软提示均保留，只新增 think 工具说明和一条行动准则：

> Before each call to send_reminder or memory_add, you must first call think on its own to consider the available material; after its receipt, organize the content and make that single call in a new response. You may also use think whenever further consideration is useful.

中文含义：每次调用 send_reminder 或 memory_add 前，必须先单独调用 think 思考现有材料；收到回执后，再组织内容，在新的一轮回复中单独调用这一次工具。其他需要推敲的地方也可以使用 think。

think 只有一个非空字符串参数 `thought`，记录普通工作笔记；不查询新信息、不验证事实、不写库、不发送给 Task。笔记通过原生工具历史留在管理者会话中，并沿用现有审计记录。这不是获取服务端隐藏推理，也没有开启服务端 thinking 参数。

工程保证如下：

- 初始即可调用 memory_read 和 think，think 不必先读库；原提示词的查库职责保持原样。
- 一个成功、独立的 think 只允许后续一次 send_reminder 或 memory_add。新读库结果、失败操作、写入或提醒尝试都会消耗或清除这次许可。
- think、send_reminder、memory_add 分别使用独立回复；包含其中任一工具的多工具批次整批拒绝，不部分写入。每个调用仍有原 ID 配对的失败回执。
- 每次唤醒重新开始；上次没有用掉的许可不会继承。无须呈现或保存时可以直接正常结束，不强迫为静默补一次 think。
- 提醒仍在唤醒正常结束后按顺序交给 Task；失败或取消时不安装本次排队的提醒。已经成功写入的知识不会因此回滚。

同一醒中的典型顺序为 `read → think → reminder → think → add → think → add → 普通结束文本`。如果再次读库，则应在新回执之后重新 think。

管理者基础 system SHA-256：`b082556ddc5b96b37c093c8eaba098074d990a834c2ad609386fa02cff2fd743`。
基础 system 加原有条件软提示后的 SHA-256：`8685bd4652c52e90c5db209185604690fb2b2ca0dd9cb945ed5c1d9f5219ea68`。
对照基线 system SHA-256：`63ad5ee4eab843be562706615a7fc582926673f62f8a27376929619edf957eb5`。

## 直接运行

拉取本分支，沿用上次完整运行入口，method 使用 `pma-predictive-read-context`（内部 candidate 为 `pma_predictive_read_context_v1`）。实际 `construct_upstream` 已显式启用 `think_buffer=True`，无需新增命令行参数。类的默认值保持 False 是为保留旧路径；直接实例化类做离线重放时必须显式传入 True。

本次未修改模型、温度、四轮唤醒、Task 提醒外装模板、知识存储格式或私有 profile。实验线程应沿用已确认的 Task `claude-opus-5`、管理者 `claude-opus-5-5`、管理者温度 1，并从实际请求核对，不能仅凭此说明认定模型配置。

每次成功写入或提醒至少增加一次模型请求，写多条时逐条增加。默认沿用原循环的总调用预算行为，没有新增 32 次上限；测试可显式传 `max_wake_rounds` 验证耗尽。原连续工具错误恢复仍保留，但 think 成功与写入失败交替会重置连续错误计数，不能把它视为整个唤醒的总预算。运行预算沿用实验配置并留存实际调用数、耗时和可取得的 token/cost。

## 验证与审计

离线测试覆盖：每次写前独立 think、许可消耗、读库与错误后的重新思考、整批拒绝、允许静默、跨唤醒重置、两个 provider 的真实适配代码与模拟响应、审计透传、真实宿主方法的延迟送达、异常与取消、旧行为兼容、实际构造入口。没有对生成文字进行关键词打分或加入语义裁判。

测试命令（使用具备本项目依赖的 Python 3.12 环境）：

```bash
PYTHONPATH=.:method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/vendor/pma_89e5c0d/src:method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013 LITELLM_LOCAL_MODEL_COST_MAP=True python -m pytest -q tests/test_think_buffer.py tests/test_think_buffer_host.py tests/test_predictive_memory_read_integration.py::test_actual_constructor_selects_independent_agent tests/test_value_aware_content_prompt.py tests/test_reminder_tool_loop.py tests/test_predictive_tool_recovery.py tests/test_observer_history_retention.py
```

实际验证结果：168 项通过，无跳过。测试使用模拟模型响应，不调用真实模型；provider 相关用例阻断网络。

后续实验保留实际 system、每次模型请求、think 参数与回执、提醒及写库原文、送达位置和后续 Task 行为。分别检查“工具顺序是否兑现”和“内容是否改善”：think 调用成功不等于思考充分，笔记中的判断不构成新增证据。特别看后续是否仍把假设当事实、是否仍过早关闭原信息的价值，不用新增 think 数量替代内容审计。

实现改动位于 reminder_tool_memory_agent.py、read_context_predictive_memory_agent.py、episode.py、worker_main.py。测试夹具另补齐审计函数所需的 ContextVar/asyncio，并将一个旧提示词断言对齐已存在的基线措辞；没有为通过测试改写基线提示词。
